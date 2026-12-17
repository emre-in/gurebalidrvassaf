#!/usr/bin/env python3
"""Rebuild the Blogger mirror as a static site for GitHub Pages.

Reads the untouched copy in original/ and writes HTML next to this script.
Safe to run again. Does not modify original/.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import ssl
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
SKIP_COPY_FILES = {"build.py", "README.md", ".nojekyll"}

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


def post_item(from_file: str, post: dict) -> str:
    href = rel_url(from_file, post["path"])
    count = count_comments(post.get("comments") or [])
    count_html = ""
    if count:
        label = "1 yorum" if count == 1 else f"{count} yorum"
        count_html = (
            f'<a class="comment-count" href="{escape(href)}#yorumlar">{escape(label)}</a>'
        )
    return (
        "<li>"
        f"<a class=\"post-date\" href=\"{escape(href)}\">"
        f"<time datetime=\"{escape(post['iso'])}\">{escape(list_date(post))}</time>"
        "</a>"
        f"<a class=\"post-link\" href=\"{escape(href)}\">{escape(post['title'])}</a>"
        f"{count_html}"
        "</li>"
    )


def shell(from_file: str, title: str, main: str, current: str) -> str:
    def nav(href: str, label: str, key: str) -> str:
        current_attr = ' aria-current="page"' if current == key else ""
        return f'<a href="{rel_url(from_file, href)}"{current_attr}>{escape(label)}</a>'

    portrait = rel_url(from_file, "media/portrait.png")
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
<div class="wrap">
<header class="site-header">
<img class="portrait" src="{portrait}" alt="Doktor Abdullah Vassaf İnanlı">
<div>
<p class="site-kicker">{escape(SITE_KICKER)}</p>
<a class="site-title" href="{rel_url(from_file, "index.html")}">{escape(SITE_TITLE)}</a>
<nav class="site-nav">
{nav("index.html", "Yazılar", "home")}
{nav("p/hakkimiyda.html", "Hakkımda", "about")}
{nav("p/ile.html", "İletişim", "contact")}
</nav>
</div>
</header>
<main>
{main}
</main>
<footer class="site-footer">
<p>Hasan Orhan İnanlı’nın aile arşivi. Yazıların yayım tarihleri olduğu gibi duruyor.</p>
</footer>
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
            chunks.append(f'<h2 class="year">{escape(post_year)}</h2>')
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
    return """<!DOCTYPE html>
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
</div>
<script>
(function () {
  var parts = location.pathname.split("/").filter(Boolean);
  if (parts.length && parts[parts.length - 1].indexOf(".") !== -1) parts.pop();
  var ups = parts.map(function () { return ".."; }).join("/");
  document.getElementById("home").href = (ups ? ups + "/" : "") + "index.html";
})();
</script>
</body>
</html>
"""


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
