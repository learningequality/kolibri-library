#!/usr/bin/env python3
"""Compare a new Open Stax tree with the published v10 channel.

The v10 content database doesn't store source_id. Ricecooker hashed it into
content_id, which is what Kolibri keeps:

    content_id = uuid5(uuid5(NAMESPACE_DNS, source_domain), source_id)

Usage:

    python check_source_ids.py --db v10.sqlite3 --tree new_tree.json
    python check_source_ids.py --db v10.sqlite3 --channel-db new_channel.sqlite3
    python check_source_ids.py --db v10.sqlite3 --from-map

--tree takes nested JSON. Each node needs "title" and may have "children".
Give "source_id" (hashed with --domain, default openstax.org) or
"content_id" (used as is, for nodes that set it directly). A
"source_domain" on a node overrides --domain for that node. A ricecooker
JSON tree works as is.

--channel-db takes a content database. If content_contentnode has a
source_id column with values in it, those are hashed; otherwise the
content_id column is used.

--from-map rebuilds the v10 tree from v10_source_id_map.json (through
source_ids.py) and checks it against --db, which confirms the map itself.

--scope staying only compares the books that stay after the update (the
unchanged books and the 4 retired AP economics books), so books that are
replaced or removed don't show up as missing.

The report has these groups:

    missing   v10 title path that the new tree doesn't have
    changed   same title path, different content_id
    new       title path the new tree has that v10 doesn't
    moved     content_id kept, but under a different path (not counted as missing)

Exit status is 1 when anything is missing or changed, or a node has
neither source_id nor content_id.
"""

import argparse
import json
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import source_ids  # noqa: E402


def _table_columns(connection, table):
    rows = connection.execute("PRAGMA table_info({})".format(table)).fetchall()
    return [row[1] for row in rows]


def load_sqlite_tree(path, domain):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        columns = _table_columns(connection, "content_contentnode")
        if not columns:
            raise SystemExit("{} has no content_contentnode table".format(path))
        wanted = ["id", "parent_id", "title", "content_id", "sort_order"]
        for extra in ("source_id", "source_domain"):
            if extra in columns:
                wanted.append(extra)
        sql = "SELECT {} FROM content_contentnode".format(", ".join(wanted))
        nodes = {row["id"]: dict(row) for row in connection.execute(sql)}
    finally:
        connection.close()

    children = {}
    roots = []
    for node in nodes.values():
        parent = node.get("parent_id")
        if parent and parent in nodes:
            children.setdefault(parent, []).append(node)
        else:
            roots.append(node)

    def order(items):
        items.sort(
            key=lambda node: ((node.get("sort_order") or 0), node["title"] or "")
        )

    def convert(node):
        item = {
            "title": node.get("title") or "",
            "children": [convert(child) for child in children.get(node["id"], [])],
        }
        if node.get("source_id"):
            item["source_id"] = node["source_id"]
            item["source_domain"] = node.get("source_domain") or domain
        elif node.get("content_id"):
            item["content_id"] = node["content_id"]
        return item

    for kids in children.values():
        order(kids)
    order(roots)
    return [convert(root) for root in roots]


def load_json_tree(path):
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict) and "children" not in data and "tree" in data:
        data = data["tree"]
    if isinstance(data, dict):
        return [data]
    if isinstance(data, list):
        return data
    raise SystemExit("tree JSON must be an object or a list")


def _path_key(parts, existing):
    base = " / ".join(parts)
    if base not in existing:
        return base
    index = 2
    while "{} [{}]".format(base, index) in existing:
        index += 1
    return "{} [{}]".format(base, index)


def flatten(roots, domain):
    """Return (path -> record, content_id -> paths, errors)."""
    by_path = {}
    paths_for_id = {}
    errors = []

    def walk(node, ancestors):
        if not isinstance(node, dict):
            errors.append(
                "node is not an object under {}".format(" / ".join(ancestors))
            )
            return
        title = node.get("title") or ""
        path = ancestors + [title]
        key = _path_key(path, by_path)
        source_id = node.get("source_id")
        source_domain = node.get("source_domain") or domain
        if source_id:
            record = {
                "path": key,
                "content_id": source_ids.content_id_for(str(source_id), source_domain),
                "source_id": str(source_id),
            }
        elif node.get("content_id"):
            record = {
                "path": key,
                "content_id": str(node["content_id"]).replace("-", "").lower(),
                "source_id": None,
            }
        else:
            errors.append("no source_id or content_id: {}".format(key))
            record = None
        if record:
            by_path[key] = record
            paths_for_id.setdefault(record["content_id"], []).append(key)
        for child in node.get("children") or []:
            walk(child, path)

    for root in roots:
        walk(root, [])
    return by_path, paths_for_id, errors


def keep_staying_books(roots, data=None):
    """Drop books that are replaced or removed, and subjects left empty."""
    data = data or source_ids.load_map()
    staying = {book["content_id"] for book in source_ids.staying_books(data)}
    known = {book["content_id"] for book in data["books"]}

    def book_content_id(node):
        if node.get("source_id"):
            return source_ids.content_id_for(
                str(node["source_id"]),
                node.get("source_domain") or source_ids.SOURCE_DOMAIN,
            )
        return str(node.get("content_id") or "").replace("-", "").lower()

    kept_roots = []
    for root in roots:
        root = dict(root)
        subjects = []
        for subject in root.get("children") or []:
            subject = dict(subject)
            books = []
            for book in subject.get("children") or []:
                content_id = book_content_id(book)
                if content_id in known and content_id not in staying:
                    continue
                books.append(book)
            subject["children"] = books
            if books:
                subjects.append(subject)
        root["children"] = subjects
        kept_roots.append(root)
    return kept_roots


def compare(old, new):
    old_paths, old_ids, old_errors = old
    new_paths, new_ids, new_errors = new
    changed = []
    missing_paths = []
    added_paths = []
    moved = []

    for path, old_rec in old_paths.items():
        new_rec = new_paths.get(path)
        if new_rec is None:
            missing_paths.append(old_rec)
        elif new_rec["content_id"] != old_rec["content_id"]:
            changed.append((old_rec, new_rec))

    for path, new_rec in new_paths.items():
        if path not in old_paths:
            added_paths.append(new_rec)

    old_id_set = set(old_ids)
    new_id_set = set(new_ids)

    for content_id in sorted(old_id_set & new_id_set):
        old_set = set(old_ids[content_id])
        new_set = set(new_ids[content_id])
        if old_set != new_set:
            moved.append(
                {
                    "content_id": content_id,
                    "v10_paths": sorted(old_set),
                    "new_paths": sorted(new_set),
                }
            )

    # A v10 node whose path is gone but whose content_id is still somewhere
    # in the new tree moved rather than disappeared.
    lost_ids = sorted(old_id_set - new_id_set)
    moved_only = [rec for rec in missing_paths if rec["content_id"] in new_id_set]
    missing_paths = [
        rec for rec in missing_paths if rec["content_id"] not in new_id_set
    ]

    return {
        "changed": changed,
        "missing_paths": missing_paths,
        "moved_only": moved_only,
        "new_paths": added_paths,
        "lost_ids": lost_ids,
        "added_ids": sorted(new_id_set - old_id_set),
        "moved": moved,
        "errors": old_errors + new_errors,
        "v10_nodes": len(old_paths),
        "new_nodes": len(new_paths),
    }


def _print_records(records, limit):
    shown = records if limit is None else records[:limit]
    for record in shown:
        extra = (
            " source_id={}".format(record["source_id"])
            if record.get("source_id")
            else ""
        )
        print("  {}".format(record["path"]))
        print("    content_id={}{}".format(record["content_id"], extra))
    if limit is not None and len(records) > limit:
        print("  ... {} more".format(len(records) - limit))


def render(result, limit):
    print("v10 nodes: {}".format(result["v10_nodes"]))
    print("new nodes: {}".format(result["new_nodes"]))
    print("missing: {}".format(len(result["missing_paths"])))
    print("changed: {}".format(len(result["changed"])))
    print("new: {}".format(len(result["new_paths"])))
    print("lost content_ids: {}".format(len(result["lost_ids"])))
    print("added content_ids: {}".format(len(result["added_ids"])))
    if result["moved"]:
        print(
            "moved (same content_id, different path): {}".format(len(result["moved"]))
        )
    if result["errors"]:
        print("errors: {}".format(len(result["errors"])))

    print("\nMissing (in v10, title path not in the new tree)")
    if result["missing_paths"]:
        _print_records(result["missing_paths"], limit)
    else:
        print("  none")

    print("\nChanged (same title path, different content_id)")
    if not result["changed"]:
        print("  none")
    else:
        pairs = result["changed"] if limit is None else result["changed"][:limit]
        for old_rec, new_rec in pairs:
            print("  {}".format(old_rec["path"]))
            print("    v10 content_id={}".format(old_rec["content_id"]))
            print("    new content_id={}".format(new_rec["content_id"]))
            if new_rec.get("source_id"):
                print("    new source_id={}".format(new_rec["source_id"]))
        if limit is not None and len(result["changed"]) > limit:
            print("  ... {} more".format(len(result["changed"]) - limit))

    print("\nNew (title path not in v10)")
    if result["new_paths"]:
        _print_records(result["new_paths"], limit)
    else:
        print("  none")

    if result["moved"]:
        print("\nMoved (content_id still produced, path differs)")
        shown = result["moved"] if limit is None else result["moved"][:limit]
        for item in shown:
            print("  content_id={}".format(item["content_id"]))
            print("    v10: {}".format(" | ".join(item["v10_paths"])))
            print("    new: {}".format(" | ".join(item["new_paths"])))
        if limit is not None and len(result["moved"]) > limit:
            print("  ... {} more".format(len(result["moved"]) - limit))

    if result["errors"]:
        print("\nErrors")
        for message in result["errors"][:50]:
            print("  {}".format(message))

    failed = (
        result["errors"]
        or result["missing_paths"]
        or result["changed"]
        or result["lost_ids"]
    )
    print("\n{}".format("FAIL" if failed else "OK"))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--db", required=True, help="v10 channel sqlite (content_contentnode)"
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--tree", help="new chef tree JSON")
    source.add_argument("--channel-db", help="new channel sqlite")
    source.add_argument(
        "--from-map",
        action="store_true",
        help="rebuild the tree from v10_source_id_map.json",
    )
    parser.add_argument(
        "--scope",
        choices=("all", "staying"),
        default="all",
        help="compare every v10 book (default) or only the books that stay",
    )
    parser.add_argument(
        "--domain",
        default=source_ids.SOURCE_DOMAIN,
        help="source domain used to hash source_id",
    )
    parser.add_argument(
        "--limit", type=int, default=None, help="max rows to print in each section"
    )
    args = parser.parse_args(argv)

    old_roots = load_sqlite_tree(args.db, args.domain)
    if args.tree:
        new_roots = load_json_tree(args.tree)
    elif args.channel_db:
        new_roots = load_sqlite_tree(args.channel_db, args.domain)
    else:
        new_roots = [source_ids.map_tree()]

    if args.scope == "staying":
        old_roots = keep_staying_books(old_roots)
        new_roots = keep_staying_books(new_roots)
        print("scope: staying books only")

    result = compare(flatten(old_roots, args.domain), flatten(new_roots, args.domain))
    render(result, args.limit)
    if (
        result["errors"]
        or result["missing_paths"]
        or result["changed"]
        or result["lost_ids"]
    ):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
