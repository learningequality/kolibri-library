"""source_ids for the books that stay in the Open Stax channel (v10).

Kolibri follows content_id, and ricecooker derives it from the source_id:

    content_id = uuid5(uuid5(NAMESPACE_DNS, "openstax.org"), source_id)

so a node keeps its progress, bookmarks and lessons only if the new chef
gives it the same source_id it had in v10, or sets the v10 content_id.

Most ids follow a fixed rule and can be rebuilt:

    channel             "open-stax"
    subject folder      the subject name ("Math", "Science", ...)
    book                cnx_id
    chapters folder     "<cnx_id>-main"
    resource folder     "<cnx_id>-instructor-resources" / "-student-resources"
    resource PDF        "<resource folder source_id>-<title slug>"
    chapter, synthetic  "<cnx_id>-main-<index>-<title slug>"

The other chapters took their id from the book's 2020 table of contents,
which is no longer available, so they can't be rebuilt. For those,
chapter_ids() returns the v10 content_id with source_id set to None.

v10_source_id_map.json lists the nodes of the 14 books that stay: the 10
unchanged books and the 4 retired AP economics books.
"""

import json
import os
import uuid

SOURCE_DOMAIN = "openstax.org"
CHANNEL_SOURCE_ID = "open-stax"
MAP_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "v10_source_id_map.json")

# The old chef gave every Student Handbook this source_id, so they would all
# share one content_id. There are no handbooks in v10; don't reuse it.
RESERVED_SOURCE_IDS = frozenset(["student-handbook-student-handbook"])

_MAP = None


def slug(title):
    """Title part of a document source_id, as the old chef built it."""
    return title.replace(" ", "-").lower()


def content_id_for(source_id, source_domain=SOURCE_DOMAIN):
    """content_id ricecooker derives from a source_id."""
    namespace = uuid.uuid5(uuid.NAMESPACE_DNS, source_domain)
    return uuid.uuid5(namespace, source_id).hex


def load_map():
    global _MAP
    if _MAP is None:
        with open(MAP_PATH, "r", encoding="utf-8") as handle:
            _MAP = json.load(handle)
    return _MAP


def subject_source_id(subject):
    return subject


def book_source_id(cnx_id):
    return str(cnx_id)


def chapters_folder_source_id(cnx_id):
    return "{}-main".format(cnx_id)


def resource_folder_source_id(cnx_id, kind):
    if kind not in ("instructor", "student"):
        raise ValueError("kind must be 'instructor' or 'student', got {!r}".format(kind))
    return "{}-{}-resources".format(cnx_id, kind)


def resource_source_id(cnx_id, kind, title):
    """source_id of a resource PDF. Use the v10 title if a heading was renamed."""
    return "{}-{}".format(resource_folder_source_id(cnx_id, kind), slug(title))


def synthetic_chapter_source_id(cnx_id, index, title):
    return "{}-main-{}-{}".format(cnx_id, index, slug(title))


def get_book(cnx_id):
    """Book entry from the map, or None if the book isn't one of the staying books."""
    for book in load_map()["books"]:
        if book["cnx_id"] == str(cnx_id):
            return book
    return None


def chapter_ids(cnx_id, index=None, title=None):
    """Ids for a v10 chapter, by its v10 index or its v10 title.

    Returns {"source_id": ..., "content_id": ...}, or None if there is no
    such chapter. source_id is None when it came from the 2020 table of
    contents; set content_id on the node in that case.
    """
    if index is None and title is None:
        raise ValueError("pass index or title")
    book = get_book(cnx_id)
    if book is None:
        return None
    for chapter in book["chapters"]:
        if index is not None and chapter["index"] != index:
            continue
        if title is not None and chapter["title"] != title:
            continue
        return {
            "source_id": chapter.get("source_id"),
            "content_id": chapter["content_id"],
        }
    return None
