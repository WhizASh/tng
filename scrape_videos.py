#!/usr/bin/env python3
"""Scrape paginated video listings from fullvideosporn.com and extract video stream URLs."""

from __future__ import annotations

import argparse
import html as html_lib
import json
import math
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlencode, urljoin, urlparse, urlunparse

import requests

DEFAULT_URL = "https://fullvideosporn.com/en/videos.php?p=1&q=Tonights+Girlfriend"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Custom base64 alphabet used by Videoplayer.base164_decode in assets/player.js
# Contains Cyrillic homoglyphs: А (\u0410), В (\u0412), С (\u0421), Е (\u0415), М (\u041c)
_DECODE_ALPHABET = (
    "\u0410\u0412\u0421D\u0415FGHIJKL\u041cNOPQRSTUVWXYZ"
    "abcdefghijklmnopqrstuvwxyz0123456789.,~"
)
_TRANS = {ch: idx for idx, ch in enumerate(_DECODE_ALPHABET)}

_ARTICLE_RE = re.compile(r'<article\s+class="item".*?</article>', re.S | re.I)
_HREF_RE = re.compile(r'href=["\']([^"\']*?/video/\d+/[^"\']*)["\']', re.I)
_TITLE_H2_RE = re.compile(r'<h2\s+class="title"[^>]*>(.*?)</h2>', re.S | re.I)
_TITLE_ATTR_RE = re.compile(r'title=["\']([^"\']+)["\']', re.I)
_DURATION_RE = re.compile(r'<span\s+class="duration"[^>]*>(.*?)</span>', re.S | re.I)
_PAGINATION_RE = re.compile(
    r'data-page=["\'](\d+)["\'][^>]*data-count=["\'](\d+)["\'][^>]*data-total=["\'](\d+)["\']',
    re.S | re.I,
)


def base164_decode(encoded: str) -> str:
    """Decode the player's homoglyph-substituted base64 payload."""
    cleaned = [ch for ch in encoded if ch in _TRANS]
    while len(cleaned) % 4 != 0:
        cleaned.append("~")

    out: list[str] = []
    for idx in range(0, len(cleaned), 4):
        o = _TRANS[cleaned[idx]]
        p = _TRANS[cleaned[idx + 1]]
        q = _TRANS[cleaned[idx + 2]]
        r = _TRANS[cleaned[idx + 3]]

        out.append(chr((o << 2) | (p >> 4)))
        if q != 64:
            out.append(chr(((15 & p) << 4) | (q >> 2)))
        if r != 64:
            out.append(chr(((3 & q) << 6) | r))

    return unquote("".join(out))


def _skip_js_string(src: str, pos: int) -> int:
    """Advance past a single/double/backtick-quoted JS string starting at `pos`."""
    quote = src[pos]
    pos += 1
    while pos < len(src):
        ch = src[pos]
        if ch == "\\":
            pos += 2
            continue
        if ch == quote:
            return pos + 1
        pos += 1
    return pos


def _extract_init_player_files_arg(page_html: str) -> str | list[Any] | dict[str, Any]:
    """Locate `window.initPlayer(params, files, ...)` and return its 2nd argument."""
    marker = "window.initPlayer("
    start = page_html.find(marker)
    if start == -1:
        raise ValueError("window.initPlayer(...) call not found in HTML")

    pos = start + len(marker)
    n = len(page_html)

    # Skip first argument (the params object) while respecting strings and nested braces.
    depth = 0
    while pos < n:
        ch = page_html[pos]
        if ch in ("'", '"', "`"):
            pos = _skip_js_string(page_html, pos)
            continue
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            depth -= 1
        elif ch == "," and depth == 0:
            pos += 1
            break
        pos += 1

    while pos < n and page_html[pos].isspace():
        pos += 1
    if pos >= n:
        raise ValueError("Missing second argument in window.initPlayer(...)")

    if page_html[pos] in ("'", '"'):
        end = _skip_js_string(page_html, pos)
        raw_literal = page_html[pos + 1 : end - 1]
        return re.sub(
            r"\\u([0-9a-fA-F]{4})",
            lambda m: chr(int(m.group(1), 16)),
            raw_literal,
        ).replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")

    # Handle unquoted JSON array/object fallback.
    arg_start = pos
    depth = 0
    while pos < n:
        ch = page_html[pos]
        if ch in ("'", '"', "`"):
            pos = _skip_js_string(page_html, pos)
            continue
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            if depth == 0:
                break
            depth -= 1
        elif ch == "," and depth == 0:
            break
        pos += 1
    return json.loads(page_html[arg_start:pos].strip())


def extract_video_streams(page_html: str, page_url: str) -> list[dict[str, Any]]:
    """Decode all stream entries for a video page."""
    files_arg = _extract_init_player_files_arg(page_html)
    if isinstance(files_arg, str):
        decoded = base164_decode(files_arg)
        files_data = json.loads(decoded)
    else:
        files_data = files_arg

    if isinstance(files_data, dict):
        entries = list(files_data.values())
    elif isinstance(files_data, list):
        entries = files_data
    else:
        raise ValueError(f"Unexpected files payload type: {type(files_data).__name__}")

    streams: list[dict[str, Any]] = []
    for entry in entries:
        raw_url = entry.get("video_url")
        if not raw_url:
            continue
        decoded_url = base164_decode(raw_url) if not raw_url.startswith(("/", "http")) else raw_url
        streams.append(
            {
                "format": entry.get("format", ""),
                "url": urljoin(page_url, decoded_url),
                "is_default": bool(entry.get("is_default")),
            }
        )
    return streams


def pick_primary_stream(streams: list[dict[str, Any]]) -> str | None:
    """Choose the default stream URL, or fall back to the last/first available stream."""
    for stream in streams:
        if stream.get("is_default"):
            return stream["url"]
    return streams[0]["url"] if streams else None


def build_page_url(base_url: str, page: int) -> str:
    """Return `base_url` with query parameter `p` set to `page`."""
    parsed = urlparse(base_url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    query["p"] = [str(page)]
    new_query = urlencode(query, doseq=True)
    return urlunparse(parsed._replace(query=new_query))


def parse_listing_page(listing_html: str, base_url: str) -> tuple[list[dict[str, str]], int | None]:
    """Extract video card metadata and optional total page count from a listing page."""
    videos: list[dict[str, str]] = []
    for block in _ARTICLE_RE.findall(listing_html):
        href_match = _HREF_RE.search(block)
        if not href_match:
            continue

        page_url = urljoin(base_url, html_lib.unescape(href_match.group(1)))
        h2_match = _TITLE_H2_RE.search(block)
        if h2_match:
            name = re.sub(r"\s+", " ", html_lib.unescape(h2_match.group(1))).strip()
        else:
            title_match = _TITLE_ATTR_RE.search(block)
            name = html_lib.unescape(title_match.group(1)).strip() if title_match else ""

        dur_match = _DURATION_RE.search(block)
        duration = dur_match.group(1).strip() if dur_match else ""

        videos.append({"name": name, "duration": duration, "page_url": page_url})

    total_pages: int | None = None
    pag_match = _PAGINATION_RE.search(listing_html)
    if pag_match:
        per_page = int(pag_match.group(2))
        total_items = int(pag_match.group(3))
        if per_page > 0 and total_items > 0:
            total_pages = math.ceil(total_items / per_page)

    return videos, total_pages


def fetch_with_retries(
    session: requests.Session, url: str, timeout: float = 20.0, retries: int = 3
) -> str:
    """Fetch a URL with exponential backoff retries."""
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            resp = session.get(url, timeout=timeout)
            resp.raise_for_status()
            return resp.text
        except requests.RequestException as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Failed to fetch {url}: {last_err}") from last_err


_thread_local = threading.local()


def get_session() -> requests.Session:
    """Return a thread-local requests.Session configured with the browser User-Agent."""
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})
        _thread_local.session = session
    return session


def scrape_video_entry(item: dict[str, str], delay: float) -> dict[str, Any]:
    """Fetch an individual video page and attach its extracted stream URL."""
    if delay > 0:
        time.sleep(delay)
    page_url = item["page_url"]
    session = get_session()
    try:
        page_html = fetch_with_retries(session, page_url)
        streams = extract_video_streams(page_html, page_url)
        primary_url = pick_primary_stream(streams)
        result: dict[str, Any] = {
            "name": item["name"],
            "duration": item["duration"],
            "url": primary_url,
            "page_url": page_url,
        }
        if len(streams) > 1:
            result["streams"] = streams
        return result
    except Exception as exc:
        return {
            "name": item["name"],
            "duration": item["duration"],
            "url": None,
            "page_url": page_url,
            "error": str(exc),
        }


def collect_listings(
    session: requests.Session,
    start_url: str,
    max_pages: int | None,
    delay: float,
) -> list[dict[str, str]]:
    """Iterate through paginated search/listing pages and deduplicate videos."""
    parsed_qs = parse_qs(urlparse(start_url).query)
    page = int(parsed_qs.get("p", ["1"])[0])
    pages_fetched = 0
    seen_urls: set[str] = set()
    collected: list[dict[str, str]] = []
    known_total_pages: int | None = None

    while True:
        if max_pages is not None and pages_fetched >= max_pages:
            break
        if known_total_pages is not None and page > known_total_pages:
            break

        listing_url = build_page_url(start_url, page)
        print(f"[listing] Fetching page {page}: {listing_url}", file=sys.stderr)
        listing_html = fetch_with_retries(session, listing_url)
        items, total_pages = parse_listing_page(listing_html, listing_url)
        if total_pages is not None:
            known_total_pages = total_pages

        if not items:
            print(f"[listing] Page {page} returned 0 items; stopping.", file=sys.stderr)
            break

        added = 0
        for item in items:
            if item["page_url"] not in seen_urls:
                seen_urls.add(item["page_url"])
                collected.append(item)
                added += 1

        print(
            f"[listing] Page {page}/{known_total_pages or '?'}: "
            f"{len(items)} items ({added} new, {len(collected)} total)",
            file=sys.stderr,
        )
        pages_fetched += 1
        page += 1
        if delay > 0:
            time.sleep(delay)

    return collected


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract video names, durations, and stream URLs into a JSON file."
    )
    parser.add_argument("--url", default=DEFAULT_URL, help="Starting listing URL")
    parser.add_argument(
        "-o", "--output", default="videos.json", help="Output JSON file path"
    )
    parser.add_argument(
        "-w", "--workers", type=int, default=8, help="Concurrent worker threads"
    )
    parser.add_argument(
        "--max-pages", type=int, default=None, help="Optional max listing pages to crawl"
    )
    parser.add_argument(
        "--limit", type=int, default=None, help="Optional max number of videos to process"
    )
    parser.add_argument(
        "--delay", type=float, default=0.0, help="Optional delay (seconds) per request"
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    session = get_session()

    items = collect_listings(session, args.url, args.max_pages, args.delay)
    if args.limit is not None:
        items = items[: args.limit]

    print(f"[videos] Extracting stream URLs for {len(items)} videos...", file=sys.stderr)
    results: list[dict[str, Any] | None] = [None] * len(items)

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        future_to_idx = {
            pool.submit(scrape_video_entry, item, args.delay): idx
            for idx, item in enumerate(items)
        }
        completed = 0
        for future in as_completed(future_to_idx):
            idx = future_to_idx[future]
            results[idx] = future.result()
            completed += 1
            if completed % 25 == 0 or completed == len(items):
                print(f"[videos] Processed {completed}/{len(items)}", file=sys.stderr)

    final_results = [entry for entry in results if entry is not None]
    out_path = Path(args.output)
    out_path.write_text(json.dumps(final_results, indent=2, ensure_ascii=False), encoding="utf-8")

    failures = sum(1 for entry in final_results if not entry.get("url"))
    print(
        f"[done] Saved {len(final_results)} entries ({failures} failed) to {out_path}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
