"""Tests for source_ids.py and check_source_ids.py.

Run from the openstax folder:

    python -m unittest test_source_ids

Set OPENSTAX_V10_DB to the v10 channel database to also check the map
and the checker against it:

    OPENSTAX_V10_DB=openstax_channel_v10.sqlite3 python -m unittest test_source_ids
"""

import copy
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout

import check_source_ids
import source_ids

V10_DB = os.environ.get("OPENSTAX_V10_DB")

CALCULUS_1 = "8b89d172-2927-466f-8661-01abc7ccdba4"
PREALGEBRA = "caa57dab-41c7-455e-bd6f-f443cda5519c"
COLLEGE_ALGEBRA = "9b08c294-057f-4201-9f48-5d6ad992740d"
AP_PHYSICS = "8d04a686-d5e8-4798-a27d-c608e4d0e187"
AP_MACRO = "33076054-ec1d-4417-8824-ce354efe42d0"
AP_MICRO = "ca344e2d-6731-43cd-b851-a7b3aa0b37aa"
FIZYKA = "4eaa8f03-88a8-485a-a777-dd3602f6c13e"


def run_checker(args):
    out = io.StringIO()
    with redirect_stdout(out):
        code = check_source_ids.main(args)
    return code, out.getvalue()


class RuleTests(unittest.TestCase):
    def test_slug_only_replaces_spaces(self):
        self.assertEqual(
            source_ids.slug("Chapter 1. Whole Numbers"), "chapter-1.-whole-numbers"
        )
        self.assertEqual(
            source_ids.slug("Appendix H. Appendix H: Tables*"),
            "appendix-h.-appendix-h:-tables*",
        )
        self.assertEqual(
            source_ids.slug("Biology For AP® Courses"), "biology-for-ap®-courses"
        )

    def test_content_id_matches_v10_channel(self):
        self.assertEqual(
            source_ids.content_id_for("open-stax"), "fc47aee82e0153e2a30197d3fdee1128"
        )
        self.assertEqual(
            source_ids.content_id_for("Math"), "3a0e2787abf05483a8ad680776ad8b32"
        )
        self.assertEqual(
            source_ids.content_id_for(PREALGEBRA), "e2994e9dd7d856bca496b376928ca084"
        )
        self.assertEqual(
            source_ids.content_id_for(PREALGEBRA + "-main-15-solutions"),
            "67d49190a9325575a97ee924fd935002",
        )

    def test_folder_and_resource_rules(self):
        self.assertEqual(source_ids.channel_source_id(), "open-stax")
        self.assertEqual(
            source_ids.subject_source_id("Social Sciences"), "Social Sciences"
        )
        self.assertEqual(source_ids.book_source_id(PREALGEBRA), PREALGEBRA)
        self.assertEqual(
            source_ids.chapters_folder_source_id(PREALGEBRA), PREALGEBRA + "-main"
        )
        self.assertEqual(
            source_ids.resource_folder_source_id(PREALGEBRA, "instructor"),
            PREALGEBRA + "-instructor-resources",
        )
        self.assertEqual(
            source_ids.resource_source_id(
                PREALGEBRA, "student", "Student Solution Guide"
            ),
            PREALGEBRA + "-student-resources-student-solution-guide",
        )
        with self.assertRaises(ValueError):
            source_ids.resource_folder_source_id(PREALGEBRA, "teacher")

    def test_handbook_id_is_reserved(self):
        self.assertIn(
            "student-handbook-student-handbook", source_ids.RESERVED_SOURCE_IDS
        )
        data = source_ids.load_map()
        used = set()
        for book in data["books"]:
            for chapter in book["chapters"]:
                used.add(chapter["source_id"])
            for folder in book["resource_folders"]:
                used.update(resource["source_id"] for resource in folder["resources"])
        self.assertFalse(used & source_ids.RESERVED_SOURCE_IDS)


class MapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = source_ids.load_map()

    def test_channel_and_subjects(self):
        self.assertEqual(self.data["channel"]["source_id"], "open-stax")
        self.assertEqual(
            [s["source_id"] for s in self.data["subjects"]],
            ["Math", "Science", "Social Sciences", "Humanities"],
        )

    def test_every_known_source_id_hashes_to_its_content_id(self):
        bad = []

        def check(entry):
            if (
                entry.get("source_id")
                and source_ids.content_id_for(entry["source_id"]) != entry["content_id"]
            ):
                bad.append(entry)

        check(self.data["channel"])
        for subject in self.data["subjects"]:
            check(subject)
        for book in self.data["books"]:
            self.assertEqual(
                source_ids.content_id_for(book["cnx_id"]),
                book["content_id"],
                book["title"],
            )
            if book["chapters_folder"]:
                self.assertEqual(
                    book["chapters_folder"]["source_id"], book["cnx_id"] + "-main"
                )
                check(book["chapters_folder"])
            for chapter in book["chapters"]:
                check(chapter)
            for folder in book["resource_folders"]:
                self.assertEqual(
                    folder["source_id"],
                    source_ids.resource_folder_source_id(
                        book["cnx_id"], folder["kind"]
                    ),
                )
                check(folder)
                for resource in folder["resources"]:
                    self.assertEqual(
                        resource["source_id"],
                        source_ids.resource_source_id(
                            book["cnx_id"], folder["kind"], resource["title"]
                        ),
                    )
                    check(resource)
        self.assertEqual(bad, [])

    def test_chapter_counts(self):
        chapters = [c for b in self.data["books"] for c in b["chapters"]]
        self.assertEqual(len(self.data["books"]), 40)
        self.assertEqual(len(chapters), 1083)
        self.assertEqual(sum(c["id_type"] == "synthetic" for c in chapters), 206)
        self.assertEqual(sum(c["id_type"] == "toc_2020" for c in chapters), 877)

    def test_synthetic_chapters_use_their_v10_index(self):
        for book in self.data["books"]:
            for chapter in book["chapters"]:
                if chapter["id_type"] == "synthetic":
                    self.assertEqual(
                        chapter["source_id"],
                        source_ids.synthetic_chapter_source_id(
                            book["cnx_id"], chapter["index"], chapter["title"]
                        ),
                    )
                else:
                    self.assertIsNone(chapter["source_id"])

    def test_staying_chapters(self):
        keep = source_ids.books_with_status("keep")
        keep_retired = source_ids.books_with_status("keep_retired")
        self.assertEqual(len(keep), 10)
        self.assertEqual(len(keep_retired), 4)
        self.assertEqual(sum(len(b["chapters"]) for b in keep), 258)
        self.assertEqual(sum(len(b["chapters"]) for b in keep_retired), 102)
        staying = [c for b in source_ids.staying_books() for c in b["chapters"]]
        self.assertEqual(len(staying), 360)
        self.assertEqual(sum(c["id_type"] == "synthetic" for c in staying), 50)
        self.assertEqual(sum(c["id_type"] == "toc_2020" for c in staying), 310)
        self.assertTrue(source_ids.is_staying(AP_MACRO))
        self.assertFalse(source_ids.is_staying(PREALGEBRA))

    def test_chapter_ids_lookup(self):
        pre = source_ids.find_chapter(PREALGEBRA, title="Solutions")
        self.assertEqual(
            source_ids.chapter_ids(PREALGEBRA, index=pre["index"]),
            {
                "source_id": PREALGEBRA + "-main-15-solutions",
                "content_id": "67d49190a9325575a97ee924fd935002",
            },
        )
        toc = source_ids.chapter_ids(CALCULUS_1, title="Chapter 3. Derivatives")
        self.assertIsNone(toc["source_id"])
        self.assertEqual(toc["content_id"], "5443ab9991f957b99f8ef8dc97f9ffdb")
        self.assertEqual(source_ids.chapter_ids(CALCULUS_1, index=3), toc)
        self.assertIsNone(source_ids.chapter_ids(CALCULUS_1, title="Chapter 99"))
        self.assertIsNone(source_ids.chapter_ids("not-a-book", index=0))
        with self.assertRaises(ValueError):
            source_ids.chapter_ids(CALCULUS_1)

    def test_edge_cases(self):
        college_algebra = source_ids.get_book(COLLEGE_ALGEBRA)
        self.assertIsNone(college_algebra["chapters_folder"])
        self.assertEqual(college_algebra["chapters"], [])

        for cnx in (AP_PHYSICS, AP_MACRO, AP_MICRO):
            kinds = [f["kind"] for f in source_ids.get_book(cnx)["resource_folders"]]
            self.assertEqual(kinds, ["instructor"], cnx)
        self.assertEqual(source_ids.get_book(FIZYKA)["resource_folders"], [])

        nodes = 1 + len(self.data["subjects"])
        ids = {}
        for book in self.data["books"]:
            nodes += 1
            entries = list(book["chapters"])
            if book["chapters_folder"]:
                nodes += 1
            for folder in book["resource_folders"]:
                nodes += 1
                entries += folder["resources"]
            nodes += len(entries)
            for entry in entries:
                ids.setdefault(entry["content_id"], []).append(book["title"])
        self.assertEqual(nodes, 1361)
        shared = [k for k, v in ids.items() if len(v) > 1]
        self.assertEqual(len(shared), 35)

    def test_instructor_resources_are_coach_only(self):
        for book in self.data["books"]:
            for folder in book["resource_folders"]:
                for resource in folder["resources"]:
                    self.assertEqual(
                        resource["coach_content"],
                        folder["kind"] == "instructor",
                        resource["title"],
                    )

    def test_map_tree_matches_itself(self):
        tree = source_ids.map_tree()
        flat = check_source_ids.flatten([tree], source_ids.SOURCE_DOMAIN)
        self.assertEqual(flat[2], [])
        self.assertEqual(len(flat[0]), 1361)


class CheckerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.tree = source_ids.map_tree()
        self.db = os.path.join(self.dir, "v10.sqlite3")
        self._write_db(self.db, self.tree)

    def _write_db(self, path, tree):
        db = sqlite3.connect(path)
        db.execute(
            "create table content_contentnode (id text, parent_id text, title text, content_id text, sort_order real)"
        )
        counter = [0]

        def walk(node, parent):
            counter[0] += 1
            node_id = str(counter[0])
            if node.get("source_id"):
                content_id = source_ids.content_id_for(
                    node["source_id"], node.get("source_domain") or "openstax.org"
                )
            else:
                content_id = node["content_id"]
            db.execute(
                "insert into content_contentnode values (?, ?, ?, ?, ?)",
                (node_id, parent, node["title"], content_id, counter[0]),
            )
            for child in node.get("children") or []:
                walk(child, node_id)

        walk(tree, None)
        db.commit()
        db.close()

    def _write_tree(self, name, tree):
        path = os.path.join(self.dir, name)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(tree, handle, ensure_ascii=False)
        return path

    @staticmethod
    def _book(tree, title):
        return next(
            b for s in tree["children"] for b in s["children"] if b["title"] == title
        )

    def test_same_tree_passes(self):
        path = self._write_tree("same.json", self.tree)
        code, out = run_checker(["--db", self.db, "--tree", path])
        self.assertEqual(code, 0, out)
        self.assertIn("missing: 0", out)
        self.assertTrue(out.rstrip().endswith("OK"))

    def test_from_map_passes(self):
        code, out = run_checker(["--db", self.db, "--from-map"])
        self.assertEqual(code, 0, out)

    def test_changed_chapter_fails(self):
        tree = copy.deepcopy(self.tree)
        chapter = self._book(tree, "Calculus Volume 1")["children"][0]["children"][3]
        chapter.pop("content_id")
        chapter["source_id"] = "new-archive-id-chapter-3"
        code, out = run_checker(
            ["--db", self.db, "--tree", self._write_tree("changed.json", tree)]
        )
        self.assertEqual(code, 1)
        self.assertIn("changed: 1", out)
        self.assertIn("Chapter 3. Derivatives", out)

    def test_missing_chapter_fails(self):
        tree = copy.deepcopy(self.tree)
        del self._book(tree, "U.S. History")["children"][0]["children"][5]
        code, out = run_checker(
            ["--db", self.db, "--tree", self._write_tree("missing.json", tree)]
        )
        self.assertEqual(code, 1)
        self.assertIn("missing: 1", out)

    def test_split_shared_id_fails(self):
        tree = copy.deepcopy(self.tree)
        book = self._book(tree, "University Physics Volume 2")
        preface = book["children"][0]["children"][0]
        preface.pop("content_id")
        preface["source_id"] = book["source_id"] + "-preface"
        code, out = run_checker(
            ["--db", self.db, "--tree", self._write_tree("shared.json", tree)]
        )
        self.assertEqual(code, 1)
        self.assertIn("changed: 1", out)

    def test_channel_db_input(self):
        code, out = run_checker(["--db", self.db, "--channel-db", self.db])
        self.assertEqual(code, 0, out)

    def test_staying_scope(self):
        path = self._write_tree("staying.json", source_ids.map_tree(staying_only=True))
        code, out = run_checker(["--db", self.db, "--tree", path])
        self.assertEqual(code, 1)
        code, out = run_checker(["--db", self.db, "--tree", path, "--scope", "staying"])
        self.assertEqual(code, 0, out)
        self.assertIn("v10 nodes: 450", out)

    def test_node_without_ids_fails(self):
        tree = copy.deepcopy(self.tree)
        tree["children"][0]["children"].append({"title": "No ids", "children": []})
        code, out = run_checker(
            ["--db", self.db, "--tree", self._write_tree("noids.json", tree)]
        )
        self.assertEqual(code, 1)
        self.assertIn("no source_id or content_id", out)


@unittest.skipUnless(
    V10_DB, "set OPENSTAX_V10_DB to check against the v10 channel database"
)
class V10DatabaseTests(unittest.TestCase):
    def test_map_matches_v10(self):
        code, out = run_checker(["--db", V10_DB, "--from-map"])
        self.assertEqual(code, 0, out)
        self.assertIn("v10 nodes: 1361", out)

    def test_v10_against_itself(self):
        code, out = run_checker(["--db", V10_DB, "--channel-db", V10_DB])
        self.assertEqual(code, 0, out)

    def test_staying_scope_against_v10(self):
        code, out = run_checker(["--db", V10_DB, "--from-map", "--scope", "staying"])
        self.assertEqual(code, 0, out)
        self.assertIn("v10 nodes: 450", out)


if __name__ == "__main__":
    unittest.main()
