"""Tests for source_ids.py. Run from the openstax folder:

python -m unittest test_source_ids
OPENSTAX_V10_DB=<v10 channel db> python -m unittest test_source_ids
"""

import os
import sqlite3
import unittest
from collections import Counter

import source_ids

V10_DB = os.environ.get("OPENSTAX_V10_DB")
CALC_1 = "8b89d172-2927-466f-8661-01abc7ccdba4"


class SourceIdsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = source_ids.load_map()
        cls.books = cls.data["books"]

    def test_rules(self):
        h = source_ids.content_id_for
        self.assertEqual(
            source_ids.slug("Appendix A. Table of Integrals*"),
            "appendix-a.-table-of-integrals*",
        )
        self.assertEqual(h("open-stax"), "fc47aee82e0153e2a30197d3fdee1128")
        self.assertEqual(source_ids.chapters_folder_source_id(CALC_1), CALC_1 + "-main")
        self.assertEqual(
            source_ids.resource_source_id(CALC_1, "student", "Student Solution Manual"),
            CALC_1 + "-student-resources-student-solution-manual",
        )
        self.assertEqual(
            source_ids.synthetic_chapter_source_id(CALC_1, 10, "Solutions"),
            CALC_1 + "-main-10-solutions",
        )
        with self.assertRaises(ValueError):
            source_ids.resource_folder_source_id(CALC_1, "teacher")
        self.assertIn("student-handbook-student-handbook", source_ids.RESERVED_SOURCE_IDS)

    def test_staying_books_and_chapters(self):
        self.assertEqual(len(self.books), 14)
        self.assertEqual(Counter(b["status"] for b in self.books), {"keep": 10, "keep_retired": 4})
        chapters = [c for b in self.books for c in b["chapters"]]
        self.assertEqual(len(chapters), 360)
        self.assertEqual(sum("source_id" in c for c in chapters), 50)
        self.assertEqual(sum("source_id" not in c for c in chapters), 310)

    def test_known_source_ids_hash_to_content_id(self):
        h = source_ids.content_id_for
        for subject in self.data["subjects"]:
            self.assertEqual(h(subject["title"]), subject["content_id"])
        for book in self.books:
            cnx = book["cnx_id"]
            self.assertEqual(h(cnx), book["content_id"])
            self.assertEqual(h(cnx + "-main"), book["chapters_folder"]["content_id"])
            for c in book["chapters"]:
                synthetic = source_ids.synthetic_chapter_source_id(cnx, c["index"], c["title"])
                if "source_id" in c:
                    self.assertEqual(c["source_id"], synthetic)
                    self.assertEqual(h(synthetic), c["content_id"])
                else:
                    self.assertNotEqual(h(synthetic), c["content_id"])
            for folder in book["resource_folders"]:
                self.assertEqual(
                    h(source_ids.resource_folder_source_id(cnx, folder["kind"])),
                    folder["content_id"],
                )
                for r in folder["resources"]:
                    self.assertEqual(
                        h(source_ids.resource_source_id(cnx, folder["kind"], r["title"])),
                        r["content_id"],
                    )

    def test_chapter_ids(self):
        legacy = {"source_id": None, "content_id": "5443ab9991f957b99f8ef8dc97f9ffdb"}
        self.assertEqual(source_ids.chapter_ids(CALC_1, title="Chapter 3. Derivatives"), legacy)
        self.assertEqual(source_ids.chapter_ids(CALC_1, index=3), legacy)
        self.assertEqual(
            source_ids.chapter_ids(CALC_1, index=10),
            {
                "source_id": CALC_1 + "-main-10-solutions",
                "content_id": "2b0ee9e0333b5b14a2b97d1b7b0bbdf9",
            },
        )
        self.assertIsNone(source_ids.chapter_ids(CALC_1, index=3, title="Preface"))
        self.assertIsNone(source_ids.chapter_ids("not-a-book", index=0))
        with self.assertRaises(ValueError):
            source_ids.chapter_ids(CALC_1)

    def test_edge_cases(self):
        # College Algebra, the only v10 book without a -main folder, is replaced
        self.assertTrue(all(b["chapters_folder"] for b in self.books))
        # the two 1st edition AP economics books have no Student Resources folder
        no_student = [
            b["title"]
            for b in self.books
            if not any(f["kind"] == "student" for f in b["resource_folders"])
        ]
        self.assertEqual(
            no_student,
            [
                "Principles of Macroeconomics for AP® Courses",
                "Principles of Microeconomics for AP® Courses",
            ],
        )
        # instructor resources are coach-only
        for book in self.books:
            for folder in book["resource_folders"]:
                for r in folder["resources"]:
                    self.assertEqual(r["coach_content"], folder["kind"] == "instructor")
        # content_ids shared between staying books: Calculus appendices,
        # University Physics prefaces, AP economics appendices
        ids = Counter(c["content_id"] for b in self.books for c in b["chapters"])
        self.assertEqual(sum(n > 1 for n in ids.values()), 9)

    @unittest.skipUnless(V10_DB, "set OPENSTAX_V10_DB to check against the v10 channel database")
    def test_map_matches_v10(self):
        with sqlite3.connect(V10_DB) as db:
            rows = db.execute(
                "select id, parent_id, title, content_id, coach_content from content_contentnode"
            ).fetchall()
        kids = {}
        for row in rows:
            kids.setdefault(row[1], []).append(row)

        def by_id(node_id, keep):
            return {
                c[3]: (c[2], bool(c[4])) if keep == "coach" else c[2] for c in kids.get(node_id, [])
            }

        subjects = kids[next(r[0] for r in rows if r[1] is None)]
        v10_books = {book[3]: book for subject in subjects for book in kids[subject[0]]}

        checked = 5  # channel + 4 subjects
        for book in self.books:
            node = v10_books[book["content_id"]]
            self.assertEqual(node[2], book["title"])
            children = {c[3]: c for c in kids[node[0]]}
            self.assertEqual(len(children), 1 + len(book["resource_folders"]))
            folder = children[book["chapters_folder"]["content_id"]]
            self.assertEqual(
                by_id(folder[0], "title"),
                {c["content_id"]: c["title"] for c in book["chapters"]},
            )
            checked += 2 + len(book["chapters"])
            for rf in book["resource_folders"]:
                expected = {
                    r["content_id"]: (r["title"], r["coach_content"]) for r in rf["resources"]
                }
                self.assertEqual(by_id(children[rf["content_id"]][0], "coach"), expected)
                checked += 1 + len(rf["resources"])
        self.assertEqual(checked, 450)


if __name__ == "__main__":
    unittest.main()
