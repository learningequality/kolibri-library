#!/usr/bin/env python
"""One OpenStax chapter as a KPUB.

Usage: python kpub.py [book-slug] [chapter-slug]
"""
import hashlib
import os
import re
import sys
import zipfile

import requests
from bs4 import BeautifulSoup

SITE = "https://openstax.org"
SESSION = requests.Session()
SESSION.headers["User-Agent"] = "Mozilla/5.0 (compatible; kolibri-library openstax chef)"
IMAGE_EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "image/svg+xml": "svg"}
KEPT_IMAGE_ATTRS = {"src", "alt", "width", "height"}


def get(url):
    response = SESSION.get(url if url.startswith("http") else SITE + url, timeout=60)
    response.raise_for_status()
    return response


def plain(title_html):
    return " ".join(BeautifulSoup(title_html, "html5lib").get_text(" ").split())


def book_toc(book_slug):
    """Book TOC tree."""
    book = get("/apps/cms/api/v2/pages/?type=books.Book&slug={}&fields=cnx_id".format(book_slug)).json()
    book_id = book["items"][0]["cnx_id"]
    release = get("/rex/release.json").json()
    version = release["books"][book_id]["defaultVersion"]
    return get("{}/contents/{}@{}.json".format(release["archiveUrl"], book_id, version)).json()["tree"]


def page_slugs(node):
    """Page slugs, in reading order."""
    if not node.get("contents"):
        return [node["slug"]]
    return [slug for child in node["contents"] for slug in page_slugs(child)]


def find_chapter(tree, chapter_slug):
    chapter = next(node for node in tree["contents"] if node.get("slug") == chapter_slug)
    number = re.match(r"\d+", plain(chapter["title"]).replace("Chapter", "").strip())
    answer_key = next((node for node in tree["contents"] if node.get("slug") == "answer-key"), None)
    answer_slug = None
    if answer_key and number:
        answer_slug = next(
            (node["slug"] for node in answer_key["contents"] if node["slug"] == "chapter-" + number.group()),
            None,
        )
    return chapter, answer_slug


def localize_images(page, images):
    for img in page.find_all("img"):
        url = img.get("data-original-src") or img["src"]
        extension = IMAGE_EXTENSIONS.get(img.get("data-media-type"), url.rsplit(".", 1)[-1][:4])
        name = "images/{}.{}".format(hashlib.sha1(url.encode()).hexdigest()[:16], extension)
        if name not in images:
            images[name] = get(url).content
        img.attrs = {key: value for key, value in img.attrs.items() if key in KEPT_IMAGE_ATTRS}
        img["src"] = name


def rewrite_links(page, book_slug, chapter_slugs, book_slugs):
    prefix = "{}/books/{}/pages/".format(SITE, book_slug)
    for link in page.find_all("a", href=True):
        href = link["href"]
        if href.startswith("#"):
            continue
        target = href[len(prefix):] if href.startswith(prefix) else href[2:] if href.startswith("./") else href
        slug, _, fragment = target.partition("#")
        # target id lives here
        fragment = fragment or link.get("data-page-fragment")
        if slug in chapter_slugs:
            link["href"] = "#" + (fragment or slug)
        elif slug in book_slugs:
            link.unwrap()  # other chapter, unreachable


def chapter_kpub(book_slug, chapter_slug, out_dir):
    tree = book_toc(book_slug)
    chapter, answer_slug = find_chapter(tree, chapter_slug)
    slugs = page_slugs(chapter) + ([answer_slug] if answer_slug else [])
    book_slugs = set(page_slugs(tree))
    title = plain(chapter["title"])

    images, sections = {}, []
    for slug in slugs:
        # bytes: no charset header
        html = get("/books/{}/pages/{}".format(book_slug, slug)).content
        # page or composite-page
        page = BeautifulSoup(html, "html5lib").find(attrs={"data-book-content": "true"})
        for element in page.find_all(["script", "style", "link"]):
            element.decompose()
        for element in page.find_all(style=True):
            del element["style"]
        # label was CSS-only
        for summary in page.find_all("summary", attrs={"data-content": True}):
            if not summary.get_text(strip=True):
                summary.string = summary["data-content"]
        # "Checkpoint3.1" for screen readers
        for label in page.select("span.os-title-label"):
            if label.string and not label.string.endswith(" "):
                label.string += " "
        localize_images(page, images)
        rewrite_links(page, book_slug, set(slugs), book_slugs)
        sections.append('<section id="{}">{}</section>'.format(slug, page))

    index_html = (
        '<!DOCTYPE html>\n<html lang="{}"><head><meta charset="utf-8"><title>{}</title></head>'
        "<body>\n{}\n</body></html>\n".format(tree.get("language", "en"), title, "\n".join(sections))
    )
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, "{}-{}.kpub".format(book_slug, chapter_slug))
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as kpub:
        kpub.writestr("index.html", index_html)
        for name, data in images.items():
            kpub.writestr(name, data)
    return out_path, slugs


def check(out_path, slugs):
    """Self-check."""
    from ricecooker.utils.pipeline.convert import _kpub_disqualifier

    with zipfile.ZipFile(out_path) as kpub:
        names = kpub.namelist()
        index_html = kpub.read("index.html").decode()
    assert _kpub_disqualifier(names, index_html, "index.html") is None, _kpub_disqualifier(
        names, index_html, "index.html"
    )
    assert "â€" not in index_html, "UTF-8 text was decoded as Latin-1"
    document = BeautifulSoup(index_html, "html5lib")
    equations = len(document.find_all("math"))
    assert equations > 0, "no MathML left"
    assert all(s.get_text(strip=True) for s in document.find_all("summary")), "unlabelled toggle"
    assert all(s.string.endswith(" ") for s in document.select("span.os-title-label") if s.string), "label glued to number"
    for img in document.find_all("img"):
        assert img["src"] in names, "missing image " + img["src"]
    hrefs = [link["href"] for link in document.find_all("a", href=True)]
    assert not [href for href in hrefs if href.split("#")[0] in slugs], "unrewritten chapter link"
    ids = {element["id"] for element in document.find_all(id=True)}
    anchors = [href[1:] for href in hrefs if href.startswith("#")]
    resolved = sum(anchor in ids for anchor in anchors)
    assert anchors and resolved / len(anchors) >= 0.95, "{}/{} anchors resolve".format(resolved, len(anchors))
    print(
        "{}: {} pages, {} equations, {} images, {}/{} in-chapter links resolve, {:.1f} MB".format(
            out_path, len(slugs), equations, len(names) - 1, resolved, len(anchors),
            os.path.getsize(out_path) / 1e6,
        )
    )


if __name__ == "__main__":
    book, chapter = (sys.argv[1:3] if len(sys.argv) > 2 else ("calculus-volume-1", "3-derivatives"))
    path, chapter_slugs = chapter_kpub(book, chapter, os.path.join(os.path.dirname(__file__), "build"))
    check(path, chapter_slugs)
