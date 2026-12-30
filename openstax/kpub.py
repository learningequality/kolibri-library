#!/usr/bin/env python
"""One OpenStax chapter, or single page, as a KPUB.

Usage: python kpub.py [book-slug] [chapter-or-page-slug]
"""
import hashlib
import os
import re
import sys
import zipfile
from urllib.parse import unquote, urljoin

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

SITE = "https://openstax.org"
SESSION = requests.Session()
# a full channel is about 19,000 pages: one hiccup shouldn't end the run
SESSION.mount("https://", HTTPAdapter(max_retries=Retry(total=5, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504])))
SESSION.headers["User-Agent"] = "Mozilla/5.0 (compatible; kolibri-library openstax chef)"
IMAGE_EXTENSIONS = {
    "image/jpeg": "jpg", "image/jpg": "jpg", "image/png": "png", "image/gif": "gif", "image/svg+xml": "svg",
}
KEPT_IMAGE_ATTRS = {"src", "alt", "width", "height"}
# answer key slug: its page slug prefix
ANSWER_KEYS = {"answer-key": "chapter-", "rozwiazania-zadan": "rozdzial-"}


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
    archive = get("{}/contents/{}@{}.json".format(release["archiveUrl"], book_id, version)).json()
    # the CMS has the wrong language and license for the Polish book
    return dict(archive["tree"], language=archive["language"], license=archive["license"])


def walk(node):
    """Node and its descendants, in reading order."""
    yield node
    for child in node.get("contents", []):
        yield from walk(child)


def chapters(tree):
    """Chapter nodes, at the top level or inside units."""
    return (node for node in walk(tree) if node.get("toc_type") == "chapter")


def page_slugs(node):
    """Page slugs, in reading order."""
    return [page["slug"] for page in walk(node) if not page.get("contents")]


def find_chapter(tree, slug):
    """Chapter or single page, and the chapter's answer key page."""
    # chapters first: one can share its slug with a page
    chapter = next(node for node in [*chapters(tree), *walk(tree)] if node.get("slug") == slug)
    number = re.search(r"\d+", plain(chapter["title"]))
    # slug check: "World War 2" isn't chapter 2
    if chapter.get("toc_type") != "chapter" or not number or not slug.startswith(number.group() + "-"):
        return chapter, None
    answer_slug = next(
        (page for node in tree["contents"] if node.get("slug") in ANSWER_KEYS
         for page in page_slugs(node) if page == ANSWER_KEYS[node["slug"]] + number.group()),
        None,
    )
    return chapter, answer_slug


def localize_images(page, images):
    for img in page.find_all("img"):
        url = img.get("data-original-src") or img["src"]
        stem = "images/" + hashlib.sha1(url.encode()).hexdigest()[:16]
        name = next((name for name in images if name.startswith(stem)), None)
        if not name:
            response = get(url)
            media_type = img.get("data-media-type")
            if media_type not in IMAGE_EXTENSIONS:      # some are missing, or just "image/"
                media_type = response.headers["Content-Type"].split(";")[0]
            name = "{}.{}".format(stem, IMAGE_EXTENSIONS[media_type])
            images[name] = response.content
        img.attrs = {key: value for key, value in img.attrs.items() if key in KEPT_IMAGE_ATTRS}
        img["src"] = name


def rewrite_links(page, page_slug, book_slug, chapter_slugs, book_slugs):
    prefix = "{}/books/{}/pages/".format(SITE, book_slug)
    # pages reuse each other's ids
    for element in page.find_all(id=True):
        element["id"] = "{}_{}".format(page_slug, element["id"])
    for link in page.find_all("a", href=True):
        # "#id", "slug", "./slug" or "../../percent-encoded-book/pages/slug"
        url = urljoin(prefix + page_slug, link["href"]).replace("http://openstax.org/", SITE + "/")
        slug, _, fragment = unquote(url).replace(prefix, "").partition("#")
        # target id lives here
        fragment = fragment or link.get("data-page-fragment")
        if slug in chapter_slugs:
            link["href"] = "#{}_{}".format(slug, fragment) if fragment else "#" + slug
        elif slug in book_slugs:
            link.unwrap()  # other chapter, unreachable
        else:
            link["href"] = url  # other book or site


def chapter_kpub(book_slug, chapter_slug, out_dir, tree=None):
    """KPUB of a chapter, or of a single page such as a preface or appendix."""
    if tree is None:
        tree = book_toc(book_slug)
    chapter, answer_slug = find_chapter(tree, chapter_slug)
    slugs = page_slugs(chapter) + ([answer_slug] if answer_slug else [])
    book_slugs = set(page_slugs(tree))
    title = plain(chapter["title"])

    images, sections, equations = {}, [], 0
    for slug in slugs:
        # bytes: no charset header
        html = get("/books/{}/pages/{}".format(book_slug, slug)).content
        # page or composite-page
        page = BeautifulSoup(html, "html5lib").find(attrs={"data-book-content": "true"})
        # footnotes sit beside the page, not in it
        for footnotes in page.find_next_siblings(attrs={"data-type": "footnote-refs"}):
            page.append(footnotes)
        equations += len(page.find_all("math"))
        for element in page.find_all(["script", "style", "link"]):
            element.decompose()
        for element in page.find_all(style=True):
            del element["style"]
        # "Click to enlarge" needs JS, and Kolibri adds its own
        for button in page.select("button.image-button-wrapper"):
            button.unwrap()
        # label was CSS-only
        for summary in page.find_all("summary", attrs={"data-content": True}):
            if not summary.get_text(strip=True):
                summary.string = summary["data-content"]
        # "Checkpoint3.1" for screen readers
        for label in page.select("span.os-title-label"):
            if label.string and not label.string.endswith(" "):
                label.string += " "
        localize_images(page, images)
        rewrite_links(page, slug, book_slug, set(slugs), book_slugs)
        sections.append('<section id="{}">{}</section>'.format(slug, page))

    index_html = (
        '<!DOCTYPE html>\n<html lang="{}"><head><meta charset="utf-8"><title>{}</title></head>'
        "<body>\n{}\n</body></html>\n".format(tree.get("language", "en"), title, "\n".join(sections))
    )
    assert index_html.count("<math") == equations, "lost MathML"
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
    assert all(s.get_text(strip=True) for s in document.find_all("summary")), "unlabelled toggle"
    assert all(s.string.endswith(" ") for s in document.select("span.os-title-label") if s.string), "label glued to number"
    assert not document.find("button"), "dead button"
    for img in document.find_all("img"):
        assert img["src"] in names, "missing image " + img["src"]
        assert img["src"].rsplit(".", 1)[-1] in IMAGE_EXTENSIONS.values(), "unknown image type " + img["src"]
    hrefs = [link["href"] for link in document.find_all("a", href=True)]
    assert all(re.match(r"#|[a-z]+:", href) for href in hrefs), "relative link"
    # other books reuse page slugs; out_path starts with this book's
    pages = [re.search(r"/books/(.+)/pages/([^#]+)", unquote(href)) for href in hrefs]
    assert not [
        page for page in pages
        if page and page[2] in slugs and os.path.basename(out_path).startswith(page[1] + "-")
    ], "unrewritten chapter link"
    ids = [element["id"] for element in document.find_all(id=True)]
    assert len(ids) == len(set(ids)), "links to a repeated id go to the wrong place"
    ids = set(ids)
    anchors = [href[1:] for href in hrefs if href.startswith("#")]
    resolved = sum(anchor in ids for anchor in anchors)
    assert resolved >= 0.95 * len(anchors), "{}/{} anchors resolve".format(resolved, len(anchors))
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
