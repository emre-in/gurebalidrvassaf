#!/usr/bin/env python3
"""Rebuild the Blogger mirror as a static site for GitHub Pages.

Reads the untouched copy in original/ and writes HTML next to this script.
Safe to run again. Does not modify original/.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import ssl
import subprocess
import tempfile
import zipfile
import urllib.request
import xml.etree.ElementTree as ET
from html import escape, unescape
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ORIGINAL = ROOT / "original"
SITE_TITLE = "Gurebalı Dr. Vassaf"
SITE_KICKER = "İnanlı Ailesi"
PORTRAIT_URL = (
    "https://blogger.googleusercontent.com/img/b/R29vZ2xl/"
    "AVvXsEgyeA9fDwb0NsrLq32seUjz3i6Hi7PbAEsyfR3HuiyQMWjjWLa8cBdScqcq6cOsTEpwCtCUUOo9eCMzdErINyy7LcbAVUlEXcCzvmPEmEVv3dHaCHl9NRWrBlTJQqZzEw/"
    "s113/Doktor+Abdullah+Vassaf+%C4%B0nanl%C4%B1.png"
)

SKIP_COPY_DIRS = {".git", "original", "css", "media", "__pycache__"}
SKIP_COPY_FILES = {"build.py", "README.md", ".nojekyll", "footer.html"}

MONTHS_TR = {
    1: "Ocak",
    2: "Şubat",
    3: "Mart",
    4: "Nisan",
    5: "Mayıs",
    6: "Haziran",
    7: "Temmuz",
    8: "Ağustos",
    9: "Eylül",
    10: "Ekim",
    11: "Kasım",
    12: "Aralık",
}


def safe_filename(name: str) -> str:
    return name.replace("?", "_")


def archive_mirror() -> None:
    """Keep a full copy of the Blogger save, with names GitHub can store."""
    if (ORIGINAL / "index.html").exists():
        return
    ORIGINAL.mkdir(parents=True)
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_COPY_DIRS]
        rel_dir = Path(dirpath).relative_to(ROOT)
        if rel_dir.parts and rel_dir.parts[0] in SKIP_COPY_DIRS:
            continue
        target_dir = ORIGINAL / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in filenames:
            if rel_dir == Path(".") and name in SKIP_COPY_FILES:
                continue
            src = Path(dirpath) / name
            dest = target_dir / safe_filename(name)
            shutil.copy2(src, dest)
    # Drop live files whose names GitHub rejects. The bytes live in original/.
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_COPY_DIRS]
        for name in filenames:
            if "?" in name:
                (Path(dirpath) / name).unlink()


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def inner_xml(el: ET.Element) -> str:
    parts = [el.text or ""]
    for child in list(el):
        parts.append(ET.tostring(child, encoding="unicode"))
        parts.append(child.tail or "")
    return "".join(parts)


def tag_is(html: str, i: int, literal: str) -> bool:
    # Lowercase only the slice. Lowercasing the whole page shifts indexes,
    # because Turkish İ becomes two characters.
    return html[i : i + len(literal)].lower() == literal


def find_tag_end(html: str, start: int) -> int:
    depth = 1
    i = start
    n = len(html)
    while i < n and depth:
        if html.startswith("<!--", i):
            j = html.find("-->", i + 4)
            i = n if j < 0 else j + 3
            continue
        if tag_is(html, i, "<div") and (i + 4 >= n or html[i + 4] in " \t\r\n>/"):
            depth += 1
            i += 4
            continue
        if tag_is(html, i, "</div>"):
            depth -= 1
            if depth == 0:
                return i
            i += 6
            continue
        i += 1
    return n


def extract_div(html: str, class_name: str) -> str | None:
    pattern = re.compile(
        rf"<div\b[^>]*class=(['\"])[^'\"]*\b{class_name}\b[^'\"]*\1[^>]*>",
        re.I,
    )
    match = pattern.search(html)
    if not match:
        return None
    end = find_tag_end(html, match.end())
    return html[match.end() : end]


def remove_div(html: str, class_name: str) -> str:
    pattern = re.compile(
        rf"<div\b[^>]*class=(['\"])[^'\"]*\b{class_name}\b[^'\"]*\1[^>]*>",
        re.I,
    )
    while True:
        match = pattern.search(html)
        if not match:
            return html
        end = find_tag_end(html, match.end())
        html = html[: match.start()] + html[end + 6 :]


def infer_title(raw: str, fallback: str) -> str:
    """Posts saved without a Blogger title still name themselves in the first line."""
    for chunk in re.findall(r">([^<]{4,90})<", raw):
        text = text_only(chunk).strip(" -–—")
        if len(text) < 8 or len(text) > 80:
            continue
        if text.lower() in {"genel bilgiler", "sayfalar", "hakkımda", "blog arşivi"}:
            continue
        return text
    return fallback


def text_only(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    text = unescape(text).replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def loosen_images(html: str) -> str:
    def repl(match: re.Match) -> str:
        tag = re.sub(
            r"\s(?:width|height|border)=(\"[^\"]*\"|'[^']*'|\S+)",
            "",
            match.group(0),
            flags=re.I,
        )
        return tag

    return re.sub(r"<img\b[^>]*>", repl, html, flags=re.I)


def rel_url(from_file: str, to_file: str) -> str:
    start = str(Path(from_file).parent)
    if start == ".":
        start = ""
    return Path(os.path.relpath(to_file, start or ".")).as_posix()


def rewrite_blogspot(html: str, from_file: str) -> str:
    def repl(match: re.Match) -> str:
        path = match.group(1) or "/"
        path = path.split("?")[0]
        fragment = match.group(2) or ""
        if path in ("", "/"):
            target = "index.html"
        elif path.endswith("/"):
            target = path.strip("/") + "/index.html"
        else:
            target = path.lstrip("/")
        if target.endswith(".html") and "showComment" in (match.group(0)):
            target = target.split(".html", 1)[0] + ".html"
        return rel_url(from_file, target) + fragment

    return re.sub(
        r"https?://gurebalidrvassaf\.blogspot\.com([^\"'\s#?]*)(?:\?[^\"'\s#]*)?(#[^\"'\s]*)?",
        repl,
        html,
        flags=re.I,
    )


def load_comments(post_id: str) -> list[dict]:
    path = ORIGINAL / "feeds" / post_id / "comments" / "default"
    if not path.exists():
        return []
    root = ET.parse(path).getroot()
    comments = []
    for entry in root:
        if local_name(entry.tag) != "entry":
            continue
        published = ""
        content = ""
        author = "Adsız"
        display = ""
        cid = ""
        parent = ""
        for child in entry.iter():
            name = local_name(child.tag)
            if name == "published" and not published and child.text:
                published = child.text
            elif name == "id" and not cid and child.text:
                cid = child.text.rsplit("-", 1)[-1]
            elif name == "content" and not content:
                content = inner_xml(child).strip()
            elif name == "name" and child.text and author == "Adsız":
                author = child.text.strip()
            elif name == "extendedProperty" and child.attrib.get("name") == "blogger.displayTime":
                display = child.attrib.get("value", "")
            elif name == "link" and child.attrib.get("rel") == "related" and not parent:
                parent = child.attrib.get("href", "").rstrip("/").rsplit("/", 1)[-1]
        if author == "Anonymous":
            author = "Adsız"
        if not content:
            continue
        comments.append(
            {
                "id": cid,
                "parent": parent,
                "published": published,
                "display": display or published,
                "author": author,
                "html": content,
                "replies": [],
            }
        )
    comments.sort(key=lambda c: c["published"])
    by_id = {c["id"]: c for c in comments if c["id"]}
    roots = []
    for comment in comments:
        parent = by_id.get(comment["parent"])
        if parent and parent is not comment:
            parent["replies"].append(comment)
        else:
            roots.append(comment)
    return roots


def count_comments(comments: list[dict]) -> int:
    return sum(1 + count_comments(comment["replies"]) for comment in comments)


def parse_post(path: Path) -> dict:
    raw = path.read_text(encoding="utf-8", errors="replace")
    rel = path.relative_to(ORIGINAL).as_posix()
    title_match = re.search(
        r"<h3\b[^>]*class=(['\"])post-title[^'\"]*\1[^>]*>(.*?)</h3>",
        raw,
        re.I | re.S,
    )
    title = text_only(title_match.group(2)) if title_match else ""
    date_match = re.search(
        r"<h2\b[^>]*class=(['\"])date-header\1[^>]*>\s*<span>(.*?)</span>",
        raw,
        re.I | re.S,
    )
    date_text = text_only(date_match.group(2)) if date_match else ""
    iso_match = re.search(
        r"itemprop=(['\"])datePublished\1[^>]*title=(['\"])([^'\"]+)\2",
        raw,
        re.I,
    )
    iso = iso_match.group(3) if iso_match else ""
    time_match = re.search(
        r"itemprop=(['\"])datePublished\1[^>]*>([^<]+)<",
        raw,
        re.I,
    )
    clock = text_only(time_match.group(2)) if time_match else ""
    id_match = re.search(r"id=(['\"])post-body-(\d+)\1", raw)
    post_id = id_match.group(2) if id_match else ""
    body = extract_div(raw, "post-body") or ""
    body = re.sub(r"<script\b[^>]*>.*?</script>", "", body, flags=re.I | re.S)
    body = re.sub(r"<style\b[^>]*>.*?</style>", "", body, flags=re.I | re.S)
    body = remove_div(body, "contact-form-widget")
    body = loosen_images(body)
    body = rewrite_blogspot(body, rel)
    if rel == "p/ile.html":
        body = shape_contact(body)
    else:
        body = body.replace(
            "doktorvassaf@gmail.com",
            '<a href="mailto:doktorvassaf@gmail.com">doktorvassaf@gmail.com</a>',
        )
    if not title:
        title = infer_title(body, path.stem)
    if rel == "p/hakkimiyda.html":
        title = "Hakkımda"
    elif rel == "p/ile.html":
        title = "İletişim"
    return {
        "path": rel,
        "title": title,
        "date_text": date_text,
        "iso": iso,
        "clock": clock,
        "post_id": post_id,
        "body": body.strip(),
        "kind": "page" if rel.startswith("p/") else "post",
    }


def shape_contact(body: str) -> str:
    """Email on its own line, then the map."""
    match = re.search(r"<iframe\b([^>]*)>", body, re.I)
    map_html = ""
    if match:
        src = re.search(r"""src\s*=\s*(['"])(.*?)\1""", match.group(1), re.I)
        if src:
            map_html = (
                '<iframe class="contact-map" src="'
                + src.group(2)
                + '" title="Bezmiâlem Vakıf Üniversitesi Tıp Fakültesi Hastanesi" '
                'loading="lazy" allowfullscreen></iframe>'
            )
    return (
        '<p class="contact-email">'
        '<a href="mailto:doktorvassaf@gmail.com">doktorvassaf@gmail.com</a>'
        "</p>"
        + map_html
    )


def date_label(post: dict) -> str:
    label = post["date_text"]
    if post["clock"] and post["clock"] not in label:
        label = f"{label} · {post['clock']}" if label else post["clock"]
    return label


def list_date(post: dict) -> str:
    """Day and month for a contents row. The year is the section heading."""
    iso = post.get("iso") or ""
    if len(iso) >= 10 and iso[4] == "-" and iso[7] == "-":
        try:
            month = int(iso[5:7])
            day = int(iso[8:10])
        except ValueError:
            return post["date_text"]
        if month in MONTHS_TR:
            return f"{day} {MONTHS_TR[month]}"
    return post["date_text"]


def first_image_src(html: str) -> str:
    match = re.search(r"<img\b[^>]*\bsrc=(['\"])(.*?)\1", html, re.I)
    return match.group(2) if match else ""


def post_item(from_file: str, post: dict) -> str:
    href = rel_url(from_file, post["path"])
    count = count_comments(post.get("comments") or [])
    count_html = ""
    if count:
        label = "1 yorum" if count == 1 else f"{count} yorum"
        count_html = (
            f'<a class="comment-count" href="{escape(href)}#yorumlar">{escape(label)}</a>'
        )
    thumb = ""
    src = first_image_src(post["body"])
    if src:
        thumb = (
            f'<a class="thumb" href="{escape(href)}">'
            f'<img src="{escape(src)}" alt="" width="68" height="68">'
            "</a>"
        )
    return (
        "<li>"
        f"{thumb}"
        f"<a class=\"post-date\" href=\"{escape(href)}\">"
        f"<time datetime=\"{escape(post['iso'])}\">{escape(list_date(post))}</time>"
        "</a>"
        f"<a class=\"post-link\" href=\"{escape(href)}\">{escape(post['title'])}</a>"
        f"{count_html}"
        "</li>"
    )


def footer_html() -> str:
    return (ROOT / "footer.html").read_text(encoding="utf-8").strip()


def shell(from_file: str, title: str, main: str, current: str, wide: bool = False) -> str:
    def nav(href: str, label: str, key: str) -> str:
        current_attr = ' aria-current="page"' if current == key else ""
        return f'<a href="{rel_url(from_file, href)}"{current_attr}>{escape(label)}</a>'

    portrait = rel_url(from_file, "media/portrait.png")
    wrap = "wrap wrap-wide" if wide else "wrap"
    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<link rel="icon" href="{rel_url(from_file, "favicon.ico")}" type="image/x-icon">
<link rel="stylesheet" href="{rel_url(from_file, "css/site.css")}">
<link rel="alternate" type="application/atom+xml" title="{escape(SITE_TITLE)}" href="{rel_url(from_file, "feeds/posts/default")}">
</head>
<body>
<div class="{wrap}">
<header class="site-header">
<img class="portrait" src="{portrait}" alt="Doktor Abdullah Vassaf İnanlı">
<div>
<p class="site-kicker">{escape(SITE_KICKER)}</p>
<a class="site-title" href="{rel_url(from_file, "index.html")}">{escape(SITE_TITLE)}</a>
<nav class="site-nav">
{nav("index.html", "Yazılar", "home")}
{nav("p/soyagaci.html", "Soy ağacı", "tree")}
{nav("p/hakkimiyda.html", "Hakkımda", "about")}
{nav("p/ile.html", "İletişim", "contact")}
</nav>
</div>
</header>
<main>
{main}
</main>
{footer_html()}
</div>
</body>
</html>
"""


def render_post(post: dict, newer: dict | None, older: dict | None, comments: list[dict]) -> str:
    when = date_label(post)
    time_html = ""
    if when:
        dt = f' datetime="{escape(post["iso"])}"' if post["iso"] else ""
        time_html = f"<p class=\"meta\"><time{dt}>{escape(when)}</time></p>"
    pager_html = ""
    if older or newer:
        pager = ['<p class="pager">']
        if older:
            pager.append(
                f'<a href="{rel_url(post["path"], older["path"])}">← Daha eski<br>{escape(older["title"])}</a>'
            )
        else:
            pager.append("<span></span>")
        if newer:
            pager.append(
                f'<a href="{rel_url(post["path"], newer["path"])}">Daha yeni →<br>{escape(newer["title"])}</a>'
            )
        else:
            pager.append("<span></span>")
        pager.append("</p>")
        pager_html = "".join(pager)
    comment_html = ""
    if comments:
        def comment_block(comment: dict) -> str:
            body = rewrite_blogspot(comment["html"], post["path"])
            replies = "".join(comment_block(reply) for reply in comment["replies"])
            return (
                "<article class=\"comment\">"
                f"<p class=\"who\">{escape(comment['author'])}</p>"
                f"<time datetime=\"{escape(comment['published'])}\">{escape(comment['display'])}</time>"
                f"<div class=\"comment-content\">{body}</div>"
                f"{replies}"
                "</article>"
            )

        blocks = [comment_block(comment) for comment in comments]
        count = count_comments(comments)
        label = "1 yorum" if count == 1 else f"{count} yorum"
        comment_html = (
            f'<section class="comments" id="yorumlar"><h2>Yorumlar</h2>'
            + "".join(blocks)
            + '<p class="comments-closed">Yeni yorum alınmıyor.</p></section>'
        )
        time_html += f'<p class="comment-jump"><a href="#yorumlar">{escape(label)}</a></p>'
    main = (
        "<article>"
        f"{time_html}<h1>{escape(post['title'])}</h1>"
        f"<div class=\"post-body\">{post['body']}</div>"
        f"{comment_html}{pager_html}</article>"
    )
    page_title = f"{post['title']} · {SITE_TITLE}"
    current = {"p/hakkimiyda.html": "about", "p/ile.html": "contact"}.get(post["path"], "")
    return shell(post["path"], page_title, main, current)


def render_index(posts: list[dict]) -> str:
    lede = (
        "<p class=\"lede\">Bu blog, babam Hasan Orhan İnanlı tarafından hazırlanmıştır. "
        "Babamın vefatından sonra bu görevi ben, oğlu olarak, devraldım.</p>"
        "<p class=\"lede\">Bu site, "
        '<a href="https://gurebalidrvassaf.blogspot.com/">gurebalidrvassaf.blogspot.com</a>'
        " blogunun arşividir.</p>"
    )
    chunks = [lede]
    year = None
    for post in posts:
        post_year = post["iso"][:4] if post["iso"] else ""
        if post_year != year:
            if year is not None:
                chunks.append("</ol>")
            year = post_year
            year_html = escape(post_year)
            if post_year:
                year_html = (
                    f'<a href="{escape(rel_url("index.html", post_year + "/index.html"))}">'
                    f"{year_html}</a>"
                )
            chunks.append(f'<h2 class="year">{year_html}</h2>')
            chunks.append('<ol class="post-list">')
        chunks.append(post_item("index.html", post))
    if year is not None:
        chunks.append("</ol>")
    return shell("index.html", SITE_TITLE, "\n".join(chunks), "home")


def render_archive(path: str, posts: list[dict], heading: str = "Yazılar") -> str:
    items = [post_item(path, post) for post in posts]
    main = (
        f"<h1>{escape(heading)}</h1>"
        '<ol class="post-list">'
        + "".join(items)
        + "</ol>"
        f'<p><a href="{rel_url(path, "index.html")}">Tüm yazılar</a></p>'
    )
    return shell(path, f"{heading} · {SITE_TITLE}", main, "")


def render_404() -> str:
    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sayfa bulunamadı · Gurebalı Dr. Vassaf</title>
<link rel="stylesheet" href="css/site.css">
</head>
<body>
<div class="wrap">
<header class="site-header">
<div>
<p class="site-kicker">İnanlı Ailesi</p>
<p class="site-title">Gurebalı Dr. Vassaf</p>
</div>
</header>
<main>
<h1>Bu sayfa yok</h1>
<p>Aradığınız yazı bu adreste durmuyor.</p>
<p><a id="home" href="index.html">Yazılara dön</a></p>
</main>
{footer_html()}
</div>
<script>
(function () {{
  var parts = location.pathname.split("/").filter(Boolean);
  if (parts.length && parts[parts.length - 1].indexOf(".") !== -1) parts.pop();
  var ups = parts.map(function () {{ return ".."; }}).join("/");
  document.getElementById("home").href = (ups ? ups + "/" : "") + "index.html";
}})();
</script>
</body>
</html>
"""


TREE_PAGE = "p/soyagaci.html"
TREE_SVG = ROOT / "media" / "soyagaci.svg"
TREE_LINKS = ROOT / "media" / "soyagaci-links.json"
TREE_PEOPLE = {
    "hurrem": ("2021/12/huseyinhurrem-inanl-ddy-genel-idare-bas.html", "Hüseyin Hürrem İnanlı"),
    "mehmet": ("2020/05/mehmetfazl-inanl-ogr.html", "Mehmet Fazıl İnanlı"),
    "orhan": ("2026/09/hasan-orhan-inanl.html", "Hasan Orhan İnanlı"),
    "abdullah": ("2016/08/doktor-abdullah-vassaf.html", "Doktor Abdullah Vassaf"),
}


def family_tree_source() -> Path | None:
    matches = sorted(ROOT.glob("FamilyTree*.xls"))
    return matches[-1] if matches else None


def pdf_words(pdf: Path) -> list[tuple[str, float, float, float, float]]:
    if shutil.which("pdftotext") is None:
        return []
    html_path = pdf.with_name("tree-bbox.html")
    subprocess.run(
        ["pdftotext", "-bbox", str(pdf), str(html_path)],
        check=True,
        capture_output=True,
    )
    html = html_path.read_text(encoding="utf-8", errors="replace")
    return [
        (match.group(5), float(match.group(1)), float(match.group(2)), float(match.group(3)), float(match.group(4)))
        for match in re.finditer(
            r'<word xMin="([^"]+)" yMin="([^"]+)" xMax="([^"]+)" yMax="([^"]+)">([^<]*)</word>',
            html,
        )
    ]


def phrase_box(words: list[tuple[str, float, float, float, float]], first: str, second: str):
    for index, word in enumerate(words[:-1]):
        nxt = words[index + 1]
        if word[0] == first and nxt[0] == second:
            return (
                min(word[1], nxt[1]),
                min(word[2], nxt[2]),
                max(word[3], nxt[3]),
                max(word[4], nxt[4]),
            )
    return None


def linked_people(words: list[tuple[str, float, float, float, float]]):
    """Hürrem, the Mehmet and Orhan beneath him, and Abdullah Vassaf above them."""
    found = []
    orhans = [word for word in words if word[0] == "Orhan"]
    if not orhans:
        return found
    orhan = orhans[0]
    mehmets = [
        word
        for word in words
        if word[0].strip() == "Mehmet" and abs(word[2] - orhan[2]) < 3 and word[1] < orhan[1]
    ]
    if not mehmets:
        return found
    mehmet = min(mehmets, key=lambda word: orhan[1] - word[3])
    span_left = min(mehmet[1], orhan[1]) - 40
    span_right = max(mehmet[3], orhan[3]) + 40
    hurrems = [
        word
        for word in words
        if word[0] == "Hürrem"
        and word[4] < mehmet[2]
        and word[3] > span_left
        and word[1] < span_right
    ]
    if not hurrems:
        return found
    hurrem = max(hurrems, key=lambda word: word[2])
    found.extend([("hurrem", hurrem), ("mehmet", mehmet), ("orhan", orhan)])
    abdullahs = []
    for index, word in enumerate(words[:-1]):
        nxt = words[index + 1]
        if word[0] != "Abdullah" or nxt[0] != "Vassaf" or abs(word[2] - nxt[2]) > 3:
            continue
        if word[4] > hurrem[2]:
            continue
        abdullahs.append(
            (
                "Abdullah Vassaf",
                min(word[1], nxt[1]),
                min(word[2], nxt[2]),
                max(word[3], nxt[3]),
                max(word[4], nxt[4]),
            )
        )
    if abdullahs:
        found.append(("abdullah", min(abdullahs, key=lambda word: hurrem[2] - word[4])))
    return found


def link_boxes(words: list[tuple[str, float, float, float, float]]) -> list[dict]:
    boxes = []
    pad = 3
    for key, word in linked_people(words):
        href, title = TREE_PEOPLE[key]
        boxes.append(
            {
                "href": href,
                "title": title,
                "x": round(word[1] - pad, 2),
                "y": round(word[2] - pad, 2),
                "w": round(word[3] - word[1] + pad * 2, 2),
                "h": round(word[4] - word[2] + pad * 2, 2),
            }
        )
    return boxes


def crop_svg_to_ink(pdf: Path, svg: str) -> tuple[str, list[dict]]:
    """Keep the mother's side, drop the page margin and the father's side."""
    match = re.search(r'viewBox="([\d.\-]+) ([\d.\-]+) ([\d.\-]+) ([\d.\-]+)"', svg)
    if not match:
        return svg, []
    page_w = float(match.group(3))
    page_h = float(match.group(4))
    try:
        from PIL import Image
    except ImportError:
        return svg, []
    png = pdf.with_name("tree-ink.png")
    subprocess.run(
        ["pdftocairo", "-png", "-r", "72", "-singlefile", str(pdf), str(png.with_suffix(""))],
        check=True,
        capture_output=True,
    )
    image = Image.open(png).convert("L")
    pixels = image.load()
    width, height = image.size
    min_x, min_y, max_x, max_y = width, height, 0, 0
    for y in range(height):
        for x in range(width):
            if pixels[x, y] < 245:
                min_x = min(min_x, x)
                min_y = min(min_y, y)
                max_x = max(max_x, x)
                max_y = max(max_y, y)
    if max_x <= min_x or max_y <= min_y:
        return svg, []
    pad = 18
    scale_x = page_w / width
    scale_y = page_h / height
    x = max(0, min_x * scale_x - pad)
    y = max(0, min_y * scale_y - pad)
    right = min(page_w, (max_x + 1) * scale_x + pad)
    bottom = min(page_h, (max_y + 1) * scale_y + pad)
    words = pdf_words(pdf)
    anne = phrase_box(words, "Anne", "tarafı")
    baba = phrase_box(words, "Baba", "tarafı")
    if baba:
        bottom = min(bottom, baba[1] - 10)
    box_w = right - x
    box_h = bottom - y
    svg = re.sub(r'\bwidth="[^"]+"', f'width="{box_w:.2f}pt"', svg, count=1)
    svg = re.sub(r'\bheight="[^"]+"', f'height="{box_h:.2f}pt"', svg, count=1)
    svg = re.sub(
        r'\bviewBox="[^"]+"',
        f'viewBox="{x:.2f} {y:.2f} {box_w:.2f} {box_h:.2f}"',
        svg,
        count=1,
    )
    if anne:
        cover = 4
        svg = svg.replace(
            "</svg>",
            (
                f'<rect x="{anne[0] - cover:.2f}" y="{anne[1] - cover:.2f}" '
                f'width="{anne[2] - anne[0] + cover * 2:.2f}" '
                f'height="{anne[3] - anne[1] + cover * 2:.2f}" fill="#ffffff"/>'
                "</svg>"
            ),
        )
    return svg, link_boxes(words)


def relax_family_tree_labels(xlsx: Path) -> None:
    """Reflow cramped labels and add the missing parents above Hürrem."""
    with zipfile.ZipFile(xlsx) as archive:
        parts = {name: archive.read(name) for name in archive.namelist()}
    sst = parts["xl/sharedStrings.xml"].decode("utf-8")
    sheet = parts["xl/worksheets/sheet1.xml"].decode("utf-8")
    note = "1860 Rus-Türk harbi sonrası geliyor"
    old_note = "( 1860 Rus- Türk harbi sonrası geliyor)"
    if old_note not in sst and note not in sst:
        print("family tree: could not find the 1860 note to reflow")
    elif old_note in sst:
        sst = re.sub(
            r"<r><rPr>.*?</rPr><t[^>]*>\( 1860 Rus- Türk harbi sonrası geliyor\)</t></r>",
            "",
            sst,
            count=1,
        )
        sst = sst.replace(">Havva(Çerkez)<", ">Havva (Çerkez)<", 1)
        unique = int(re.search(r'uniqueCount="(\d+)"', sst).group(1))
        sst = re.sub(r'count="(\d+)"', lambda match: f'count="{int(match.group(1)) + 1}"', sst, count=1)
        sst = re.sub(
            r'uniqueCount="(\d+)"',
            lambda match: f'uniqueCount="{int(match.group(1)) + 1}"',
            sst,
            count=1,
        )
        sst = sst.replace(
            "</sst>",
            f'<si><t xml:space="preserve">{note}</t></si></sst>',
            1,
        )
        sheet = sheet.replace(
            '<c r="T4" s="4"/>',
            f'<c r="T4" s="1" t="s"><v>{unique}</v></c>',
            1,
        )
    strings = re.findall(r"<si>(.*?)</si>", sst, flags=re.S)
    dava_index = next((index for index, item in enumerate(strings) if "Dava Vekili" in item), None)
    if dava_index is not None:
        sheet = sheet.replace(
            f'<c r="Q6" s="4"/>',
            f'<c r="Q6" s="8" t="s"><v>{dava_index}</v></c>',
            1,
        )
        sheet = re.sub(
            rf'<c r="R6" s="4" t="s"><v>{dava_index}</v></c>',
            '<c r="R6" s="4"/>',
            sheet,
            count=1,
        )
    # Doğu/Tibet is centered in a narrow cell, so its D overflows into Emre and is clipped.
    styles = parts["xl/styles.xml"].decode("utf-8")
    styles = styles.replace('<cellXfs count="14">', '<cellXfs count="15">', 1)
    styles = styles.replace(
        "</cellXfs>",
        '<xf numFmtId="164" fontId="5" fillId="0" borderId="0" xfId="0" '
        'applyFont="true" applyBorder="false" applyAlignment="true" applyProtection="false">'
        '<alignment horizontal="left" vertical="bottom" textRotation="0" wrapText="false" '
        'indent="2" shrinkToFit="false"/>'
        '<protection locked="true" hidden="false"/></xf></cellXfs>',
        1,
    )
    sheet = sheet.replace('<c r="J22" s="5" t="s">', '<c r="J22" s="14" t="s">', 1)
    # Behice's closing parenthesis is clipped where the label runs into Hürrem's cell.
    # Merge the empty cell beside it and shrink the label so the parenthesis stays visible.
    styles = styles.replace('<cellXfs count="15">', '<cellXfs count="16">', 1)
    styles = styles.replace(
        "</cellXfs>",
        '<xf numFmtId="164" fontId="5" fillId="0" borderId="0" xfId="0" '
        'applyFont="true" applyBorder="false" applyAlignment="true" applyProtection="false">'
        '<alignment horizontal="left" vertical="bottom" textRotation="0" wrapText="false" '
        'indent="0" shrinkToFit="true"/>'
        '<protection locked="true" hidden="false"/></xf></cellXfs>',
        1,
    )
    sheet = sheet.replace('<c r="F16" s="6" t="s">', '<c r="F16" s="15" t="s">', 1)
    sheet = sheet.replace(
        "</sheetData>",
        '</sheetData><mergeCells count="1"><mergeCell ref="F16:G16"/></mergeCells>',
        1,
    )
    sst = sst.replace("Adapazaro", "Adapazarı", 1)
    kids = "Emily/Ryan/Eric"
    kids_index = len(re.findall(r"<si>", sst))
    sst = sst.replace("</sst>", f'<si><t xml:space="preserve">{kids}</t></si></sst>', 1)
    sst = re.sub(r'count="(\d+)"', lambda match: f'count="{int(match.group(1)) + 1}"', sst, count=1)
    sst = re.sub(
        r'uniqueCount="(\d+)"',
        lambda match: f'uniqueCount="{int(match.group(1)) + 1}"',
        sst,
        count=1,
    )
    sheet = sheet.replace(
        '<c r="I24" s="5"/>',
        f'<c r="I24" s="5" t="s"><v>{kids_index}</v></c>',
        1,
    )
    # Hürrem's parents are Abdullah Vassaf and Samiye. The cell above him only
    # showed the clipped note "Ahmed Hurrem", so the couple gets its own level.
    sheet = sheet.replace('<c r="H11" s="7" t="s"><v>10</v></c>', '<c r="H11" s="5"/>', 1)
    sheet = sheet.replace(
        '<row r="11" customFormat="false" ht="19.8" hidden="false" customHeight="true"',
        '<row r="11" customFormat="false" ht="13.2" hidden="false" customHeight="false"',
        1,
    )
    couple_index = len(re.findall(r"<si>", sst))
    sst = sst.replace(
        "</sst>",
        '<si><t xml:space="preserve">Samiye</t></si>'
        '<si><t xml:space="preserve">Abdullah Vassaf</t></si>'
        '<si><t xml:space="preserve">Ahmed Hurrem</t></si></sst>',
        1,
    )
    sst = re.sub(r'count="(\d+)"', lambda match: f'count="{int(match.group(1)) + 3}"', sst, count=1)
    sst = re.sub(
        r'uniqueCount="(\d+)"',
        lambda match: f'uniqueCount="{int(match.group(1)) + 3}"',
        sst,
        count=1,
    )
    sheet = sheet.replace('<c r="G12" s="5"/>', f'<c r="G12" s="5" t="s"><v>{couple_index}</v></c>', 1)
    sheet = sheet.replace(
        '<c r="I12" s="5"/>',
        f'<c r="I12" s="6" t="s"><v>{couple_index + 1}</v></c>',
        1,
    )
    sheet = sheet.replace(
        '<c r="J11" s="5"/>',
        f'<c r="J11" s="5" t="s"><v>{couple_index + 2}</v></c>',
        1,
    )
    drawing = parts["xl/drawings/drawing1.xml"].decode("utf-8")
    # This sibling-bar fragment sits above Abdullah and reads as a stray arrow.
    drawing = re.sub(
        r"<xdr:twoCellAnchor[^>]*>.*?name=\"Line 13\".*?</xdr:twoCellAnchor>",
        "",
        drawing,
        count=1,
        flags=re.S,
    )
    drawing = drawing.replace(
        "<xdr:from><xdr:col>7</xdr:col><xdr:colOff>344160</xdr:colOff><xdr:row>11</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from>"
        "<xdr:to><xdr:col>7</xdr:col><xdr:colOff>345240</xdr:colOff><xdr:row>12</xdr:row><xdr:rowOff>159840</xdr:rowOff></xdr:to>",
        "<xdr:from><xdr:col>7</xdr:col><xdr:colOff>235440</xdr:colOff><xdr:row>9</xdr:row><xdr:rowOff>91800</xdr:rowOff></xdr:from>"
        "<xdr:to><xdr:col>7</xdr:col><xdr:colOff>236160</xdr:colOff><xdr:row>12</xdr:row><xdr:rowOff>159840</xdr:rowOff></xdr:to>",
        1,
    )
    drawing = drawing.replace(
        "</xdr:wsDr>",
        (
            '<xdr:twoCellAnchor editAs="oneCell">'
            "<xdr:from><xdr:col>6</xdr:col><xdr:colOff>620000</xdr:colOff>"
            "<xdr:row>11</xdr:row><xdr:rowOff>100000</xdr:rowOff></xdr:from>"
            "<xdr:to><xdr:col>8</xdr:col><xdr:colOff>15000</xdr:colOff>"
            "<xdr:row>11</xdr:row><xdr:rowOff>100000</xdr:rowOff></xdr:to>"
            '<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="92" name="Line 94"></xdr:cNvPr>'
            "<xdr:cNvSpPr/></xdr:nvSpPr><xdr:spPr>"
            '<a:xfrm><a:off x="0" y="0"/><a:ext cx="1000000" cy="0"/></a:xfrm>'
            '<a:prstGeom prst="line"><a:avLst/></a:prstGeom>'
            '<a:ln w="28440"><a:solidFill><a:srgbClr val="000000"/></a:solidFill><a:miter/></a:ln>'
            "</xdr:spPr><xdr:style><a:lnRef idx=\"0\"/><a:fillRef idx=\"0\"/>"
            '<a:effectRef idx="0"/><a:fontRef idx="minor"/></xdr:style></xdr:sp>'
            "<xdr:clientData/></xdr:twoCellAnchor>"
            '<xdr:twoCellAnchor editAs="oneCell">'
            "<xdr:from><xdr:col>9</xdr:col><xdr:colOff>288000</xdr:colOff>"
            "<xdr:row>10</xdr:row><xdr:rowOff>150000</xdr:rowOff></xdr:from>"
            "<xdr:to><xdr:col>9</xdr:col><xdr:colOff>288000</xdr:colOff>"
            "<xdr:row>11</xdr:row><xdr:rowOff>50000</xdr:rowOff></xdr:to>"
            '<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="94" name="Line 95"></xdr:cNvPr>'
            "<xdr:cNvSpPr/></xdr:nvSpPr><xdr:spPr>"
            '<a:xfrm><a:off x="0" y="0"/><a:ext cx="360" cy="120000"/></a:xfrm>'
            '<a:prstGeom prst="line"><a:avLst/></a:prstGeom>'
            '<a:ln w="28440"><a:solidFill><a:srgbClr val="000000"/></a:solidFill><a:miter/></a:ln>'
            "</xdr:spPr><xdr:style><a:lnRef idx=\"0\"/><a:fillRef idx=\"0\"/>"
            '<a:effectRef idx="0"/><a:fontRef idx="minor"/></xdr:style></xdr:sp>'
            "<xdr:clientData/></xdr:twoCellAnchor></xdr:wsDr>"
        ),
        1,
    )
    drawing = drawing.replace(
        "</xdr:wsDr>",
        (
            '<xdr:twoCellAnchor editAs="oneCell">'
            "<xdr:from><xdr:col>8</xdr:col><xdr:colOff>321120</xdr:colOff>"
            "<xdr:row>22</xdr:row><xdr:rowOff>75960</xdr:rowOff></xdr:from>"
            "<xdr:to><xdr:col>8</xdr:col><xdr:colOff>321480</xdr:colOff>"
            "<xdr:row>23</xdr:row><xdr:rowOff>30960</xdr:rowOff></xdr:to>"
            '<xdr:sp><xdr:nvSpPr><xdr:cNvPr id="91" name="Line 93"></xdr:cNvPr>'
            "<xdr:cNvSpPr/></xdr:nvSpPr><xdr:spPr>"
            '<a:xfrm><a:off x="6801120" y="4100000"/><a:ext cx="360" cy="122760"/></a:xfrm>'
            '<a:prstGeom prst="line"><a:avLst/></a:prstGeom>'
            '<a:ln w="28440"><a:solidFill><a:srgbClr val="000000"/></a:solidFill><a:miter/></a:ln>'
            "</xdr:spPr><xdr:style><a:lnRef idx=\"0\"/><a:fillRef idx=\"0\"/>"
            '<a:effectRef idx="0"/><a:fontRef idx="minor"/></xdr:style></xdr:sp>'
            "<xdr:clientData/></xdr:twoCellAnchor></xdr:wsDr>"
        ),
        1,
    )
    parts["xl/sharedStrings.xml"] = sst.encode("utf-8")
    parts["xl/worksheets/sheet1.xml"] = sheet.encode("utf-8")
    parts["xl/styles.xml"] = styles.encode("utf-8")
    parts["xl/drawings/drawing1.xml"] = drawing.encode("utf-8")
    with zipfile.ZipFile(xlsx, "w") as archive:
        for name, data in parts.items():
            archive.writestr(name, data)


def export_family_tree() -> bool:
    """Draw the spreadsheet as a sharp graphic. Keeps an older graphic if conversion fails."""
    source = family_tree_source()
    if source is None:
        return TREE_SVG.exists()
    if shutil.which("libreoffice") is None or shutil.which("pdftocairo") is None:
        print("family tree: LibreOffice or pdftocairo is missing; using the saved graphic")
        return TREE_SVG.exists()
    TREE_SVG.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = Path(tmp_name)
            env = os.environ.copy()
            env["SAL_USE_VCLPLUGIN"] = "svp"
            profile = tmp / "profile"
            subprocess.run(
                [
                    "libreoffice",
                    f"-env:UserInstallation={profile.as_uri()}",
                    "--headless",
                    "--norestore",
                    "--convert-to",
                    "xlsx",
                    "--outdir",
                    str(tmp),
                    str(source),
                ],
                check=True,
                capture_output=True,
                env=env,
                timeout=120,
            )
            workbook = next(tmp.glob("*.xlsx"))
            relax_family_tree_labels(workbook)
            subprocess.run(
                [
                    "libreoffice",
                    f"-env:UserInstallation={profile.as_uri()}",
                    "--headless",
                    "--norestore",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(tmp),
                    str(workbook),
                ],
                check=True,
                capture_output=True,
                env=env,
                timeout=120,
            )
            pdf = next(tmp.glob("*.pdf"))
            raw_svg = tmp / "tree.svg"
            subprocess.run(
                ["pdftocairo", "-svg", str(pdf), str(raw_svg)],
                check=True,
                capture_output=True,
                timeout=60,
            )
            graphic, links = crop_svg_to_ink(pdf, raw_svg.read_text(encoding="utf-8"))
            TREE_SVG.write_text(graphic, encoding="utf-8")
            TREE_LINKS.write_text(json.dumps(links, ensure_ascii=False, indent=2), encoding="utf-8")
            print("family tree links:", ", ".join(link["title"] for link in links) or "none")
    except (OSError, subprocess.SubprocessError, StopIteration) as error:
        print(f"family tree: could not redraw the spreadsheet ({error})")
        return TREE_SVG.exists()
    return True


def tree_link_markup() -> str:
    if not TREE_LINKS.exists() or not TREE_SVG.exists():
        return ""
    viewbox = re.search(r'viewBox="([^"]+)"', TREE_SVG.read_text(encoding="utf-8"))
    if not viewbox:
        return ""
    links = json.loads(TREE_LINKS.read_text(encoding="utf-8"))
    anchors = []
    for link in links:
        href = rel_url(TREE_PAGE, link["href"])
        anchors.append(
            f'<a href="{escape(href)}">'
            f'<rect x="{link["x"]}" y="{link["y"]}" width="{link["w"]}" height="{link["h"]}">'
            f"<title>{escape(link['title'])}</title></rect></a>"
        )
    if not anchors:
        return ""
    return (
        f'<svg class="tree-links" viewBox="{escape(viewbox.group(1))}" role="group" '
        f'aria-label="Yazısı olan kişiler">'
        + "".join(anchors)
        + "</svg>"
    )


def render_family_tree() -> str:
    people = json.loads((ROOT / "data" / "soyagaci.json").read_text(encoding="utf-8"))
    for person in people:
        href = person["data"].get("href")
        if href:
            person["data"]["href"] = rel_url(TREE_PAGE, href)
    payload = json.dumps(people, ensure_ascii=False).replace("<", "\\u003c")
    d3 = rel_url(TREE_PAGE, "vendor/family-chart/d3.min.js")
    lib = rel_url(TREE_PAGE, "vendor/family-chart/family-chart.min.js")
    style = rel_url(TREE_PAGE, "vendor/family-chart/family-chart.css")
    main = f"""<article>
<link rel="stylesheet" href="{escape(style)}">
<h1>Soy ağacı</h1>
<p class="lede">Ağaçta gezinmek için sürükleyin ve tekerleği kullanın. Bir isme tıklayınca o kişi ortaya gelir. Hürrem, Mehmet, Orhan ve Abdullah kendi yazılarına gider.</p>
<div id="family-chart" class="f3"></div>
<script src="{escape(d3)}"></script>
<script src="{escape(lib)}"></script>
<script>
(function () {{
  var data = {payload};
  var chart = f3.createChart("#family-chart", data)
    .setTransitionTime(0)
    .setCardXSpacing(240)
    .setCardYSpacing(160)
    .setShowSiblingsOfMain(true)
    .setAncestryDepth(4)
    .setProgenyDepth(3)
    .setSingleParentEmptyCard(false);
  function sizeChart() {{
    var box = document.getElementById("family-chart");
    var canvas = document.getElementById("f3Canvas");
    if (!canvas) return;
    var svg = canvas.querySelector("svg.main_svg");
    var html = document.getElementById("htmlSvg");
    var w = box.clientWidth;
    var h = box.clientHeight;
    canvas.style.width = w + "px";
    canvas.style.height = h + "px";
    if (svg) {{
      svg.setAttribute("width", w);
      svg.setAttribute("height", h);
      var rect = svg.querySelector("rect");
      if (rect) {{
        rect.setAttribute("width", w);
        rect.setAttribute("height", h);
      }}
    }}
    if (html) {{
      html.style.width = w + "px";
      html.style.height = h + "px";
    }}
  }}
  function fillChart() {{
    sizeChart();
    var box = document.getElementById("family-chart");
    var canvas = document.getElementById("f3Canvas");
    var nodes = box.querySelectorAll(".card_cont");
    if (!canvas || !canvas.__zoomObj || !nodes.length) return;
    var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    nodes.forEach(function (node) {{
      var match = /translate\\(\\s*([-\\d.]+)px,\\s*([-\\d.]+)px\\)/.exec(node.style.transform);
      if (!match) return;
      var card = node.querySelector(".card");
      var w = card ? card.offsetWidth : 200;
      var h = card ? card.offsetHeight : 64;
      var x = parseFloat(match[1]);
      var y = parseFloat(match[2]);
      minX = Math.min(minX, x - w / 2);
      minY = Math.min(minY, y - h / 2);
      maxX = Math.max(maxX, x + w / 2);
      maxY = Math.max(maxY, y + h / 2);
    }});
    var treeW = maxX - minX;
    var treeH = maxY - minY;
    if (!(treeW > 0 && treeH > 0)) return;
    var pad = 28;
    var k = (box.clientWidth - pad * 2) / treeW;
    box.style.height = (treeH * k + pad * 2) + "px";
    sizeChart();
    var tx = pad / k - minX;
    var ty = (box.clientHeight - treeH * k) / 2 / k - minY;
    d3.select(canvas).call(canvas.__zoomObj.transform, d3.zoomIdentity.scale(k).translate(tx, ty));
  }}
  chart.setAfterUpdate(function () {{ requestAnimationFrame(fillChart); }});
  chart.setCardHtml()
    .setStyle("rect")
    .setCardDim({{width: 200, height: 64, text_x: 12, text_y: 24}})
    .setCardDisplay([
      function (person) {{ return person.data.name || ""; }},
      function (person) {{ return person.data.note || ""; }}
    ])
    .setOnCardClick(function (event, datum) {{
      var href = datum.data.data && datum.data.data.href;
      if (href) {{
        window.location.href = href;
        return;
      }}
      chart.updateMainId(datum.data.id);
      chart.updateTree({{}});
    }});
  chart.updateMainId("hurrem");
  chart.updateTree({{initial: true}});
  window.addEventListener("resize", function () {{ requestAnimationFrame(fillChart); }});
}})();
</script>
"""
    return shell(TREE_PAGE, f"Soy ağacı · {SITE_TITLE}", main, "tree", wide=True)



IMAGE_RE = re.compile(
    r"(?:https?:)?//(?:blogger\.googleusercontent\.com|lh3\.googleusercontent\.com|"
    r"resources\.blogblog\.com|img1\.blogblog\.com)/[^\s\"'<>)]+",
    re.I,
)


def bump(url: str) -> str:
    url = re.sub(r"/s\d+(-[a-z])?/", "/s1600/", url)
    url = re.sub(r"=s\d+(-[a-z])?(?=$|[?#])", "=s1600", url)
    return url


def extension_for(url: str, content_type: str) -> str:
    path = urllib.parse_url_path(url) if False else url.split("?", 1)[0]
    from urllib.parse import urlparse, unquote

    suffix = Path(unquote(urlparse(path).path)).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
        return ".jpg" if suffix == ".jpeg" else suffix
    if "png" in content_type:
        return ".png"
    if "gif" in content_type:
        return ".gif"
    if "webp" in content_type:
        return ".webp"
    return ".jpg"


def download_images(html_files: list[Path]) -> None:
    from urllib.parse import urlparse, unquote

    media = ROOT / "media"
    media.mkdir(exist_ok=True)
    urls: set[str] = set()
    texts = {}
    for path in html_files:
        text = path.read_text(encoding="utf-8")
        texts[path] = text
        for match in IMAGE_RE.findall(text):
            url = match
            if url.startswith("//"):
                url = "https:" + url
            urls.add(url.rstrip(".,"))
    urls.add(PORTRAIT_URL)
    context = ssl.create_default_context()
    saved = 0
    failed = []
    mapping: dict[str, str] = {}
    for url in sorted(urls):
        if url.endswith("blank.gif") or "icon18_" in url:
            continue
        target_remote = bump(url)
        data = None
        content_type = ""
        used = None
        for candidate in (target_remote, url):
            digest = hashlib.sha1(candidate.encode()).hexdigest()[:16]
            cached = list(media.glob(digest + ".*"))
            if cached:
                used = candidate
                name = cached[0].name
                mapping[url] = name
                if target_remote != url:
                    mapping[target_remote] = name
                saved += 1
                data = b"cached"
                break
            request = urllib.request.Request(
                candidate,
                headers={"User-Agent": "Mozilla/5.0 (family-archive)"},
            )
            try:
                with urllib.request.urlopen(request, timeout=40, context=context) as response:
                    data = response.read()
                    content_type = response.headers.get("Content-Type", "")
                    used = candidate
                    break
            except Exception:
                continue
        if not data or not used:
            failed.append(url)
            continue
        if data == b"cached":
            continue
        suffix = Path(unquote(urlparse(used).path)).suffix.lower()
        if suffix not in {".jpg", ".jpeg", ".png", ".gif", ".webp"}:
            if "png" in content_type:
                suffix = ".png"
            elif "gif" in content_type:
                suffix = ".gif"
            elif "webp" in content_type:
                suffix = ".webp"
            else:
                suffix = ".jpg"
        if suffix == ".jpeg":
            suffix = ".jpg"
        name = hashlib.sha1(used.encode()).hexdigest()[:16] + suffix
        (media / name).write_bytes(data)
        mapping[url] = name
        if target_remote != url:
            mapping[target_remote] = name
        saved += 1
    for path, text in texts.items():
        depth = rel_url(path.relative_to(ROOT).as_posix(), "media")
        # rel_url expects a file; point at the directory via a placeholder file
        prefix = rel_url(path.relative_to(ROOT).as_posix(), "media/x").rsplit("/", 1)[0]

        def repl(match: re.Match, prefix=prefix) -> str:
            raw = match.group(0).rstrip(".,")
            absolute = raw if raw.startswith("http") else "https:" + raw
            name = mapping.get(absolute) or mapping.get(bump(absolute))
            if not name:
                return match.group(0)
            return f"{prefix}/{name}"

        path.write_text(IMAGE_RE.sub(repl, text), encoding="utf-8")
    portrait = None
    for name in mapping.values():
        if name.endswith(".png"):
            # Prefer the known portrait bytes if that URL was mapped.
            pass
    portrait_name = mapping.get(PORTRAIT_URL) or mapping.get(bump(PORTRAIT_URL))
    if portrait_name:
        shutil.copy2(media / portrait_name, media / "portrait.png")
    print(f"images saved: {saved}, failed: {len(failed)}")
    for url in failed:
        print("  missing", url)


def main() -> None:
    archive_mirror()
    posts = []
    pages = []
    for path in sorted(ORIGINAL.rglob("*.html")):
        rel = path.relative_to(ORIGINAL).as_posix()
        if rel == "index.html" or rel.endswith("/index.html"):
            continue
        if "showComment" in path.name or "/comments/" in rel or rel.startswith("feeds/"):
            continue
        item = parse_post(path)
        if item["kind"] == "page":
            pages.append(item)
        else:
            posts.append(item)
    posts.sort(key=lambda p: p["iso"], reverse=True)
    by_path = {p["path"]: p for p in posts}
    chronological = list(reversed(posts))
    index_of = {p["path"]: i for i, p in enumerate(chronological)}

    written: list[Path] = []

    def write(rel: str, html: str) -> None:
        dest = ROOT / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(html, encoding="utf-8")
        written.append(dest)

    for post in posts:
        post["comments"] = load_comments(post["post_id"])
    write("index.html", render_index(posts))
    for post in posts:
        i = index_of[post["path"]]
        older = chronological[i - 1] if i > 0 else None
        newer = chronological[i + 1] if i + 1 < len(chronological) else None
        write(post["path"], render_post(post, newer, older, post["comments"]))
    for page in pages:
        write(page["path"], render_post(page, None, None, []))
    write(TREE_PAGE, render_family_tree())

    folders: dict[str, list[dict]] = {}
    for post in posts:
        parts = Path(post["path"]).parts
        if len(parts) >= 2:
            folders.setdefault(str(Path(parts[0])), []).append(post)
        if len(parts) >= 3:
            folders.setdefault(str(Path(*parts[:2])), []).append(post)
    for folder, group in folders.items():
        group_sorted = sorted(group, key=lambda p: p["iso"], reverse=True)
        write(f"{folder}/index.html", render_archive(f"{folder}/index.html", group_sorted))

    # Blogger's year and month URLs follow the publication date, which is
    # sometimes later than the folder in the permalink.
    by_year: dict[str, list[dict]] = {}
    by_month: dict[str, list[dict]] = {}
    for post in posts:
        if len(post["iso"]) < 7:
            continue
        year, month = post["iso"][:4], post["iso"][5:7]
        by_year.setdefault(year, []).append(post)
        by_month.setdefault(f"{year}/{month}", []).append(post)
    for year, group in by_year.items():
        group_sorted = sorted(group, key=lambda p: p["iso"], reverse=True)
        write(f"{year}/index.html", render_archive(f"{year}/index.html", group_sorted, year))
    for key, group in by_month.items():
        year, month = key.split("/")
        heading = f"{MONTHS_TR[int(month)]} {year}"
        group_sorted = sorted(group, key=lambda p: p["iso"], reverse=True)
        write(f"{key}/index.html", render_archive(f"{key}/index.html", group_sorted, heading))

    write("404.html", render_404())
    (ROOT / ".nojekyll").write_text("", encoding="utf-8")
    (ROOT / "robots.txt").write_text(
        "User-agent: *\nAllow: /\n",
        encoding="utf-8",
    )
    # Portrait markup points at media/portrait.png before download rewrites URLs.
    download_images(written)
    print(f"posts: {len(posts)}")
    for post in posts:
        print(f"  {post['iso'][:10] if post['iso'] else '----------'}  {post['date_text']}  {post['title']}")
    missing = [p["title"] for p in posts if len(p["body"]) < 20]
    if missing:
        print("short bodies:", ", ".join(missing))


if __name__ == "__main__":
    main()
