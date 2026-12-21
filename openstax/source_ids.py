"""source_ids for the Open Stax channel (v10).

Kolibri follows content_id, and ricecooker derives it from the source_id:

    content_id = uuid5(uuid5(NAMESPACE_DNS, source_domain), source_id)

so a node keeps its progress, bookmarks and lessons only if the new chef
gives it the same source_id it had in v10 (or sets the v10 content_id
directly). v10_source_id_map.json, next to this file, lists every node of
the published v10 channel with the ids it had.

Most ids follow a fixed rule and can be rebuilt:

    channel                 "open-stax"
    subject folder          the subject name ("Math", "Science", ...)
    book                    cnx_id
    chapters folder         "<cnx_id>-main"
    resource folder         "<cnx_id>-instructor-resources" / "<cnx_id>-student-resources"
    resource PDF            "<resource folder source_id>-<title slug>"
    chapter, synthetic      "<cnx_id>-main-<index>-<title slug>"

The other chapters took their id from the book's table of contents as it
was in 2020. That field is gone from the CMS and the id is not stored in
the public channel database, so those chapters can't be rebuilt. For them
the map only has the v10 content_id, and chapter_ids() returns that with
source_id set to None. Setting content_id on the node keeps the same id,
since ricecooker only derives content_id when it isn't already set.

Only the standard library is used.
"""

import json
import os
import uuid

SOURCE_DOMAIN = "openstax.org"
CHANNEL_SOURCE_ID = "open-stax"
MAP_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "v10_source_id_map.json"
)

# The old chef gave every Student Handbook this source_id, so they would all
# share one content_id. There are no handbooks in v10; don't reuse it.
RESERVED_SOURCE_IDS = frozenset(["student-handbook-student-handbook"])

INSTRUCTOR = "instructor"
STUDENT = "student"

STAYING = ("keep", "keep_retired")

_MAP = None


def slug(title):
    """Title part of a document source_id, as the old chef built it."""
    return title.replace(" ", "-").lower()


def content_id_for(source_id, source_domain=SOURCE_DOMAIN):
    """content_id ricecooker derives from a source_id."""
    namespace = uuid.uuid5(uuid.NAMESPACE_DNS, source_domain)
    return uuid.uuid5(namespace, source_id).hex


def load_map(path=MAP_PATH):
    global _MAP
    if path == MAP_PATH and _MAP is not None:
        return _MAP
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if path == MAP_PATH:
        _MAP = data
    return data


def channel_source_id():
    return CHANNEL_SOURCE_ID


def subject_source_id(subject):
    """Existing subjects keep their name as source_id. Use the same for new ones."""
    return subject


def book_source_id(cnx_id):
    return str(cnx_id)


def chapters_folder_source_id(cnx_id):
    return "{}-main".format(cnx_id)


def resource_folder_source_id(cnx_id, kind):
    if kind not in (INSTRUCTOR, STUDENT):
        raise ValueError(
            "kind must be 'instructor' or 'student', got {!r}".format(kind)
        )
    return "{}-{}-resources".format(cnx_id, kind)


def resource_source_id(cnx_id, kind, title):
    """source_id of a resource PDF. Use the v10 title when a heading was renamed."""
    return "{}-{}".format(resource_folder_source_id(cnx_id, kind), slug(title))


def synthetic_chapter_source_id(cnx_id, index, title):
    return "{}-main-{}-{}".format(cnx_id, index, slug(title))


def get_book(cnx_id, data=None):
    data = data or load_map()
    for book in data["books"]:
        if book["cnx_id"] == str(cnx_id):
            return book
    return None


def books_with_status(*statuses, data=None):
    data = data or load_map()
    return [book for book in data["books"] if book["status"] in statuses]


def staying_books(data=None):
    """Books kept as they are: the unchanged ones and the 4 retired AP economics books."""
    return books_with_status(*STAYING, data=data)


def is_staying(cnx_id, data=None):
    book = get_book(cnx_id, data)
    return bool(book) and book["status"] in STAYING


def find_chapter(cnx_id, index=None, title=None, data=None):
    """v10 chapter of a book by its v10 index, or by its v10 title."""
    if index is None and title is None:
        raise ValueError("pass index or title")
    book = get_book(cnx_id, data)
    if not book:
        return None
    for chapter in book["chapters"]:
        if index is not None and chapter["index"] != index:
            continue
        if title is not None and chapter["title"] != title:
            continue
        return chapter
    return None


def chapter_ids(cnx_id, index=None, title=None, data=None):
    """Ids to give a v10 chapter, or None if the book has no such chapter.

    Returns {"source_id": ..., "content_id": ...}. source_id is None for
    chapters whose id came from the 2020 table of contents; set content_id
    on the node in that case.
    """
    chapter = find_chapter(cnx_id, index=index, title=title, data=data)
    if chapter is None:
        return None
    return {"source_id": chapter["source_id"], "content_id": chapter["content_id"]}


def v10_resource_titles(cnx_id, kind, data=None):
    book = get_book(cnx_id, data)
    if not book:
        return []
    for folder in book["resource_folders"]:
        if folder["kind"] == kind:
            return [resource["title"] for resource in folder["resources"]]
    return []


def map_tree(data=None, staying_only=False):
    """The v10 tree rebuilt from the map, in the JSON format check_source_ids.py reads.

    Nodes with a known source_id carry it; the 2020 TOC chapters carry their
    v10 content_id instead.
    """
    data = data or load_map()

    def leaf(entry):
        node = {"title": entry["title"], "children": []}
        if entry.get("source_id"):
            node["source_id"] = entry["source_id"]
        else:
            node["content_id"] = entry["content_id"]
        return node

    root = {
        "title": data["channel"]["title"],
        "source_id": data["channel"]["source_id"],
        "children": [],
    }
    subjects = {}
    for subject in data["subjects"]:
        node = {
            "title": subject["title"],
            "source_id": subject["source_id"],
            "children": [],
        }
        subjects[subject["title"]] = node
        root["children"].append(node)

    for book in data["books"]:
        if staying_only and book["status"] not in STAYING:
            continue
        book_node = {
            "title": book["title"],
            "source_id": book["cnx_id"],
            "children": [],
        }
        if book["chapters_folder"]:
            folder = {
                "title": book["chapters_folder"]["title"],
                "source_id": book["chapters_folder"]["source_id"],
                "children": [leaf(chapter) for chapter in book["chapters"]],
            }
            book_node["children"].append(folder)
        for folder in book["resource_folders"]:
            book_node["children"].append(
                {
                    "title": folder["title"],
                    "source_id": folder["source_id"],
                    "children": [leaf(resource) for resource in folder["resources"]],
                }
            )
        subjects[book["subject"]]["children"].append(book_node)

    if staying_only:
        root["children"] = [node for node in root["children"] if node["children"]]
    return root
