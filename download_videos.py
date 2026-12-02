#!/usr/bin/env python3
"""Download videos longer than a minimum duration from videos.json."""

from __future__ import annotations

import argparse
from difflib import SequenceMatcher
import html as html_lib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests

try:
    from rich.console import Console
    from rich.progress import (
        BarColumn,
        DownloadColumn,
        Progress,
        TaskID,
        TaskProgressColumn,
        TextColumn,
        TimeRemainingColumn,
        TransferSpeedColumn,
    )
    from rich.table import Column

    _HAS_RICH = True
except ImportError:  # pragma: no cover
    _HAS_RICH = False

from scrape_videos import USER_AGENT, extract_video_streams, fetch_with_retries

_INVALID_FILENAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')
_VIDEO_ID_RE = re.compile(r"/video/(\d+)/")
_thread_local = threading.local()


def parse_duration_seconds(duration: str) -> int:
    """Convert a `MM:SS` or `HH:MM:SS` duration string into total seconds."""
    text = (duration or "").strip()
    if not text:
        return 0
    parts = text.split(":")
    if not all(part.isdigit() for part in parts):
        return 0
    nums = [int(part) for part in parts]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    return 0


def sanitize_filename(name: str, max_len: int = 180) -> str:
    """Sanitize a video title into a safe cross-platform filename stem."""
    cleaned = _INVALID_FILENAME_RE.sub(" ", name or "video")
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "video"
    return cleaned[:max_len].rstrip(" .")


def extract_video_id(page_url: str) -> str | None:
    """Extract numeric video ID from a video page URL if present."""
    match = _VIDEO_ID_RE.search(page_url or "")
    return match.group(1) if match else None


def guess_extension(url: str) -> str:
    """Infer file extension from the video URL path, defaulting to `.mp4`."""
    path = urlparse(url).path.rstrip("/")
    suffix = Path(path).suffix.lower()
    if suffix in {".mp4", ".webm", ".mkv", ".mov"}:
        return suffix
    return ".mp4"


def assign_target_paths(
    entries: list[dict[str, Any]], output_dir: Path
) -> list[tuple[dict[str, Any], Path]]:
    """Assign unique destination paths for each entry, disambiguating duplicate titles."""
    stem_counts: dict[str, int] = {}
    for entry in entries:
        stem = sanitize_filename(entry.get("name", ""))
        stem_counts[stem] = stem_counts.get(stem, 0) + 1

    used_paths: set[Path] = set()
    assigned: list[tuple[dict[str, Any], Path]] = []

    for idx, entry in enumerate(entries, start=1):
        stem = sanitize_filename(entry.get("name", ""))
        ext = guess_extension(entry["url"])
        if stem_counts[stem] > 1:
            vid_id = extract_video_id(entry.get("page_url", "")) or str(idx)
            candidate_stem = f"{stem} ({vid_id})"
        else:
            candidate_stem = stem

        dest = output_dir / f"{candidate_stem}{ext}"
        counter = 2
        while dest in used_paths:
            dest = output_dir / f"{candidate_stem} ({counter}){ext}"
            counter += 1

        used_paths.add(dest)
        assigned.append((entry, dest))

    return assigned


def get_session() -> requests.Session:
    """Return a thread-local requests.Session configured for video downloads."""
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = requests.Session()
        session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Referer": "https://fullvideosporn.com/",
            }
        )
        _thread_local.session = session
    return session


def _refresh_stream_url(session: requests.Session, entry: dict[str, Any]) -> str | None:
    """Re-fetch `page_url` to obtain a fresh stream URL if an existing token expired."""
    page_url = entry.get("page_url")
    if not page_url:
        return None
    page_html = fetch_with_retries(session, page_url)
    streams = extract_video_streams(page_html, page_url)
    for stream in streams:
        if stream.get("is_default"):
            return stream["url"]
    return streams[0]["url"] if streams else None


class DownloadProgress:
    """Thread-safe terminal progress display showing each active download's title and bar."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._progress: Progress | None = None
        if _HAS_RICH:
            self._progress = Progress(
                TextColumn(
                    "[bold cyan]{task.description}",
                    table_column=Column(max_width=48, no_wrap=True, overflow="ellipsis"),
                ),
                BarColumn(bar_width=24),
                TaskProgressColumn(),
                DownloadColumn(),
                TransferSpeedColumn(),
                TimeRemainingColumn(),
                console=Console(stderr=True),
                transient=True,
                refresh_per_second=10,
            )

    def __enter__(self) -> DownloadProgress:
        if self._progress is not None:
            self._progress.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        if self._progress is not None:
            self._progress.stop()
        elif sys.stderr.isatty():
            sys.stderr.write("\n")
            sys.stderr.flush()

    def make_callback(self, title: str) -> tuple[Callable[[int, int | None], None], Callable[[], None]]:
        """Return `(on_progress, finish)` callbacks for a single download task."""
        if self._progress is not None:
            task_id: list[TaskID | None] = [None]

            def on_progress(written: int, total: int | None) -> None:
                with self._lock:
                    assert self._progress is not None
                    if task_id[0] is None:
                        task_id[0] = self._progress.add_task(title, total=total, completed=written)
                    else:
                        self._progress.update(task_id[0], total=total, completed=written)

            def finish() -> None:
                with self._lock:
                    if self._progress is not None and task_id[0] is not None:
                        self._progress.remove_task(task_id[0])
                        self._progress.refresh()

            return on_progress, finish

        short = title if len(title) <= 45 else title[:42] + "..."

        def on_progress_plain(written: int, total: int | None) -> None:
            if not sys.stderr.isatty():
                return
            mb_done = written / (1024 * 1024)
            if total and total > 0:
                pct = min(100.0, written * 100.0 / total)
                filled = int(20 * pct // 100)
                bar = "#" * filled + "-" * (20 - filled)
                mb_total = total / (1024 * 1024)
                line = f"\r[{bar}] {pct:5.1f}% {mb_done:.1f}/{mb_total:.1f} MB | {short}"
            else:
                line = f"\r[downloading] {mb_done:.1f} MB | {short}"
            with self._lock:
                sys.stderr.write(line)
                sys.stderr.flush()

        def finish_plain() -> None:
            if sys.stderr.isatty():
                with self._lock:
                    sys.stderr.write("\r\033[K")
                    sys.stderr.flush()

        return on_progress_plain, finish_plain

    def log(self, message: str) -> None:
        """Print a status line cleanly without colliding with active progress bars."""
        if self._progress is not None:
            self._progress.console.print(message, markup=False, highlight=False)
        else:
            with self._lock:
                if sys.stderr.isatty():
                    sys.stderr.write("\r\033[K")
                print(message, file=sys.stderr)


_SEG_STATE_SUFFIX = ".part.state.json"
_MIN_SEG_CHUNK_BYTES = 2 * 1024 * 1024


def _probe_stream(
    session: requests.Session, entry: dict[str, Any], url: str
) -> tuple[str, int | None, bool]:
    """Probe the final stream URL, total byte size, and byte-range support."""
    for _ in range(2):
        with session.get(
            url, headers={"Range": "bytes=0-0"}, stream=True, timeout=(15, 30)
        ) as resp:
            if resp.status_code in (403, 410):
                refreshed = _refresh_stream_url(session, entry)
                if refreshed and refreshed != url:
                    url = refreshed
                    continue
            resp.raise_for_status()
            if resp.status_code == 206:
                cr = resp.headers.get("Content-Range", "")
                match = re.search(r"/(\d+)\s*$", cr)
                total = int(match.group(1)) if match else None
                return (resp.url, total, total is not None and total > 0)
            return (resp.url, None, False)
    return (url, None, False)


def _save_segment_state(state_path: Path, total_size: int, segments: list[list[int]]) -> None:
    """Atomically persist segmented download progress for resume."""
    tmp_path = state_path.with_name(state_path.name + ".tmp")
    payload = json.dumps({"total_size": total_size, "segments": segments})
    tmp_path.write_text(payload, encoding="utf-8")
    tmp_path.replace(state_path)


def _build_or_load_segments(
    state_path: Path, part_path: Path, total_size: int, connections: int
) -> list[list[int]]:
    """Load existing segment offsets if valid, otherwise partition `[0, total_size)`."""
    if state_path.exists() and part_path.exists() and part_path.stat().st_size == total_size:
        try:
            saved = json.loads(state_path.read_text(encoding="utf-8"))
            if saved.get("total_size") == total_size and isinstance(saved.get("segments"), list):
                loaded = [
                    [int(s), int(e), int(w)]
                    for s, e, w in saved["segments"]
                    if 0 <= int(w) <= (int(e) - int(s) + 1)
                ]
                if loaded and loaded[-1][1] == total_size - 1:
                    return loaded
        except (ValueError, TypeError, OSError):
            pass

    target_parts = min(
        max(connections * 2, connections),
        max(1, total_size // _MIN_SEG_CHUNK_BYTES),
    )
    chunk_size = (total_size + target_parts - 1) // target_parts
    segments: list[list[int]] = []
    pos = 0
    while pos < total_size:
        end = min(total_size - 1, pos + chunk_size - 1)
        segments.append([pos, end, 0])
        pos = end + 1

    with part_path.open("r+b" if part_path.exists() else "wb") as fh:
        fh.truncate(total_size)
    _save_segment_state(state_path, total_size, segments)
    return segments


def _download_segmented(
    entry: dict[str, Any],
    dest: Path,
    part_path: Path,
    state_path: Path,
    cdn_url: str,
    total_size: int,
    connections: int,
    retries: int,
    on_progress: Callable[[int, int | None], None] | None,
    stop_event: threading.Event | None = None,
) -> tuple[str, Path, str]:
    """Download a file using parallel HTTP `Range` connections with `.part` resume."""
    segments = _build_or_load_segments(state_path, part_path, total_size, connections)
    lock = threading.Lock()
    state = {"url": cdn_url, "done": sum(seg[2] for seg in segments), "unsaved_bytes": 0}

    if on_progress is not None:
        on_progress(state["done"], total_size)

    def fetch_segment(seg_idx: int) -> None:
        seg = segments[seg_idx]
        start, end, written = seg
        last_err: Exception | None = None

        for attempt in range(retries):
            if stop_event is not None and stop_event.is_set():
                return
            with lock:
                pos = start + seg[2]
                cur_url = state["url"]
            if pos > end:
                return
            try:
                session = get_session()
                with session.get(
                    cur_url,
                    headers={"Range": f"bytes={pos}-{end}"},
                    stream=True,
                    timeout=(20, 60),
                ) as resp:
                    if resp.status_code in (403, 410):
                        with lock:
                            if state["url"] == cur_url:
                                refreshed = _refresh_stream_url(session, entry)
                                if refreshed:
                                    probed_url, _, _ = _probe_stream(session, entry, refreshed)
                                    state["url"] = probed_url
                        continue
                    if resp.status_code != 206:
                        raise IOError(f"Expected 206 Partial Content, got {resp.status_code}")

                    with part_path.open("r+b") as fh:
                        fh.seek(pos)
                        for chunk in resp.iter_content(chunk_size=1024 * 64):
                            if stop_event is not None and stop_event.is_set():
                                break
                            if not chunk:
                                continue
                            remaining = end - pos + 1
                            if len(chunk) > remaining:
                                chunk = chunk[:remaining]
                            fh.write(chunk)
                            pos += len(chunk)
                            with lock:
                                delta = len(chunk)
                                seg[2] += delta
                                state["done"] += delta
                                state["unsaved_bytes"] += delta
                                cur_done = state["done"]
                                if state["unsaved_bytes"] >= _MIN_SEG_CHUNK_BYTES:
                                    _save_segment_state(state_path, total_size, segments)
                                    state["unsaved_bytes"] = 0
                            if on_progress is not None:
                                on_progress(cur_done, total_size)
                            if pos > end:
                                break

                with lock:
                    _save_segment_state(state_path, total_size, segments)
                    state["unsaved_bytes"] = 0
                    if stop_event is not None and stop_event.is_set():
                        return
                    if seg[2] < (end - start + 1):
                        raise IOError(
                            f"Short segment {seg_idx}: {seg[2]}/{end - start + 1} bytes"
                        )
                return
            except Exception as exc:
                last_err = exc
                if stop_event is not None and stop_event.is_set():
                    return
                if attempt + 1 < retries:
                    wait_s = 1.5 * (attempt + 1)
                    if stop_event is not None:
                        if stop_event.wait(wait_s):
                            return
                    else:
                        time.sleep(wait_s)

        raise IOError(f"Segment {seg_idx} failed: {last_err}")

    pending = [idx for idx, (s, e, w) in enumerate(segments) if w < (e - s + 1)]
    try:
        if pending and not (stop_event is not None and stop_event.is_set()):
            with ThreadPoolExecutor(max_workers=max(1, connections)) as pool:
                futures = [pool.submit(fetch_segment, idx) for idx in pending]
                for future in as_completed(futures):
                    future.result()
    except Exception as exc:
        with lock:
            _save_segment_state(state_path, total_size, segments)
            paused_done = sum(seg[2] for seg in segments)
        if stop_event is not None and stop_event.is_set():
            return ("paused", dest, f"Paused at {paused_done / (1024 * 1024):.1f} MB")
        return ("failed", dest, str(exc))

    if stop_event is not None and stop_event.is_set():
        with lock:
            _save_segment_state(state_path, total_size, segments)
            paused_done = sum(seg[2] for seg in segments)
        return ("paused", dest, f"Paused at {paused_done / (1024 * 1024):.1f} MB")

    written = sum(seg[2] for seg in segments)
    if written != total_size:
        with lock:
            _save_segment_state(state_path, total_size, segments)
        return ("failed", dest, f"Incomplete segmented transfer ({written}/{total_size} bytes)")

    state_path.unlink(missing_ok=True)
    part_path.replace(dest)
    return ("downloaded", dest, f"{written / (1024 * 1024):.1f} MB ({connections}x)")


def download_one(
    entry: dict[str, Any],
    dest: Path,
    retries: int = 3,
    connections: int = 4,
    on_progress: Callable[[int, int | None], None] | None = None,
    stop_event: threading.Event | None = None,
) -> tuple[str, Path, str]:
    """Download a single video using parallel byte-ranges when supported, with `.part` resume."""
    if dest.exists() and dest.stat().st_size > 0:
        return ("skipped", dest, "already exists")
    if stop_event is not None and stop_event.is_set():
        return ("paused", dest, "Paused")

    dest.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest.with_name(dest.name + ".part")
    state_path = dest.with_name(dest.name + _SEG_STATE_SUFFIX)
    session = get_session()
    url = entry["url"]

    # Preserve legacy single-stream `.part` files unless segmented state exists.
    can_segment = connections > 1 and (state_path.exists() or not part_path.exists())
    if can_segment:
        try:
            cdn_url, total_size, supports_ranges = _probe_stream(session, entry, url)
            if stop_event is not None and stop_event.is_set():
                return ("paused", dest, "Paused")
            if supports_ranges and total_size is not None and total_size >= _MIN_SEG_CHUNK_BYTES:
                return _download_segmented(
                    entry=entry,
                    dest=dest,
                    part_path=part_path,
                    state_path=state_path,
                    cdn_url=cdn_url,
                    total_size=total_size,
                    connections=connections,
                    retries=retries,
                    on_progress=on_progress,
                    stop_event=stop_event,
                )
        except Exception:
            if stop_event is not None and stop_event.is_set():
                return ("paused", dest, "Paused")

    last_err: Exception | None = None

    for attempt in range(retries):
        if stop_event is not None and stop_event.is_set():
            existing = part_path.stat().st_size if part_path.exists() else 0
            return ("paused", dest, f"Paused at {existing / (1024 * 1024):.1f} MB")
        try:
            existing_bytes = part_path.stat().st_size if part_path.exists() else 0
            headers = {"Range": f"bytes={existing_bytes}-"} if existing_bytes > 0 else {}

            with session.get(url, headers=headers, stream=True, timeout=(20, 60)) as resp:
                if resp.status_code in (403, 410):
                    refreshed = _refresh_stream_url(session, entry)
                    if refreshed and refreshed != url:
                        url = refreshed
                        continue
                if resp.status_code == 416 and existing_bytes > 0:
                    part_path.replace(dest)
                    return ("downloaded", dest, f"{existing_bytes / (1024 * 1024):.1f} MB")

                resp.raise_for_status()

                # If server ignored Range (200 instead of 206), restart from byte 0.
                mode = "ab" if resp.status_code == 206 and existing_bytes > 0 else "wb"
                written = existing_bytes if mode == "ab" else 0
                raw_len = resp.headers.get("Content-Length")
                expected = (
                    int(raw_len) + (existing_bytes if mode == "ab" else 0)
                    if raw_len is not None and raw_len.isdigit()
                    else None
                )
                if on_progress is not None:
                    on_progress(written, expected)

                with part_path.open(mode) as fh:
                    for chunk in resp.iter_content(chunk_size=1024 * 64):
                        if stop_event is not None and stop_event.is_set():
                            break
                        if chunk:
                            fh.write(chunk)
                            written += len(chunk)
                            if on_progress is not None:
                                on_progress(written, expected)

                if stop_event is not None and stop_event.is_set():
                    return ("paused", dest, f"Paused at {written / (1024 * 1024):.1f} MB")

                if expected is not None and written < expected:
                    raise IOError(f"Incomplete transfer ({written}/{expected} bytes)")

            part_path.replace(dest)
            return ("downloaded", dest, f"{written / (1024 * 1024):.1f} MB")
        except Exception as exc:
            last_err = exc
            if stop_event is not None and stop_event.is_set():
                existing = part_path.stat().st_size if part_path.exists() else 0
                return ("paused", dest, f"Paused at {existing / (1024 * 1024):.1f} MB")
            if attempt + 1 < retries:
                wait_s = 2.0 * (attempt + 1)
                if stop_event is not None:
                    if stop_event.wait(wait_s):
                        existing = part_path.stat().st_size if part_path.exists() else 0
                        return ("paused", dest, f"Paused at {existing / (1024 * 1024):.1f} MB")
                else:
                    time.sleep(wait_s)

    return ("failed", dest, str(last_err))


def score_match(query: str, title: str) -> float:
    """Score how well a video title matches a search query (higher is better)."""
    q = re.sub(r"\s+", " ", query.strip().lower())
    t = re.sub(r"\s+", " ", title.strip().lower())
    if not q or not t:
        return 0.0

    q_tokens = re.findall(r"[a-z0-9]+", q)
    t_tokens = re.findall(r"[a-z0-9]+", t)

    exact_phrase = 1.0 if q in t else 0.0
    if q_tokens:
        token_scores: list[float] = []
        for qt in q_tokens:
            if qt in t_tokens:
                token_scores.append(1.0)
            elif any(qt in tt for tt in t_tokens):
                token_scores.append(0.85)
            elif t_tokens:
                best_fuzzy = max(SequenceMatcher(None, qt, tt).ratio() for tt in t_tokens)
                token_scores.append(best_fuzzy * 0.75 if best_fuzzy >= 0.72 else 0.0)
            else:
                token_scores.append(0.0)
        token_coverage = sum(token_scores) / len(q_tokens)
    else:
        token_coverage = 0.0

    seq_ratio = SequenceMatcher(None, q, t).ratio()
    return exact_phrase * 2.0 + token_coverage * 2.0 + seq_ratio


def search_tasks(
    tasks: list[tuple[dict[str, Any], Path]], query: str, top_n: int
) -> list[tuple[dict[str, Any], Path, float]]:
    """Return up to `top_n` matching tasks for `query` in shuffled order."""
    scored = [
        (entry, dest, score_match(query, entry.get("name", "")))
        for entry, dest in tasks
    ]
    scored.sort(key=lambda item: item[2], reverse=True)
    strong = [item for item in scored if item[2] >= 1.5]
    if strong:
        random.shuffle(strong)
        return strong[: max(1, top_n)]

    fallback = scored[: max(1, top_n)]
    random.shuffle(fallback)
    return fallback


def random_tasks(
    tasks: list[tuple[dict[str, Any], Path]], count: int
) -> list[tuple[dict[str, Any], Path, float]]:
    """Return up to `count` randomly sampled tasks."""
    if not tasks:
        return []
    sample = random.sample(tasks, min(max(1, count), len(tasks)))
    return [(entry, dest, 1.0) for entry, dest in sample]


def parse_selection(raw: str, max_idx: int) -> list[int]:
    """Parse user selection like `1`, `1 3`, `1-3`, `all`, `random`, or `q` into 0-based indices."""
    text = raw.strip().lower()
    if not text or text in {"q", "quit", "exit"}:
        return []
    if text == "all":
        return list(range(max_idx))
    if text in {"random", "rand"}:
        return [random.randrange(max_idx)] if max_idx > 0 else []

    indices: list[int] = []
    seen: set[int] = set()
    for part in re.split(r"[\s,]+", text):
        if not part:
            continue
        if "-" in part:
            bounds = part.split("-", 1)
            if not (bounds[0].isdigit() and bounds[1].isdigit()):
                raise ValueError(f"Invalid range: {part}")
            start, end = int(bounds[0]), int(bounds[1])
            if start < 1 or end > max_idx or start > end:
                raise ValueError(f"Range out of bounds (1-{max_idx}): {part}")
            for num in range(start, end + 1):
                if num - 1 not in seen:
                    seen.add(num - 1)
                    indices.append(num - 1)
        else:
            if not part.isdigit():
                raise ValueError(f"Invalid selection: {part}")
            num = int(part)
            if num < 1 or num > max_idx:
                raise ValueError(f"Number out of bounds (1-{max_idx}): {num}")
            if num - 1 not in seen:
                seen.add(num - 1)
                indices.append(num - 1)
    return indices


_THUMB_INDICES = range(1, 12)


def random_thumb_urls(page_url: str, count: int) -> list[str]:
    """Return `count` random thumbnail URLs for a video from `tn.sextu.com`."""
    vid_id = extract_video_id(page_url)
    if not vid_id or count <= 0:
        return []
    picks = random.sample(list(_THUMB_INDICES), min(count, len(_THUMB_INDICES)))
    return [f"https://tn.sextu.com/media/tn/{vid_id}_{idx}.webp" for idx in picks]


def render_preview_html(
    matches: list[tuple[dict[str, Any], Path, float]],
    title_label: str,
    thumb_count: int,
) -> str:
    """Build the HTML preview gallery with direct video title links and page links."""
    cards: list[str] = []
    for idx, (entry, _dest, _score) in enumerate(matches, start=1):
        name = html_lib.escape(entry.get("name", ""))
        duration = html_lib.escape(entry.get("duration", "??:??"))
        video_url = html_lib.escape(entry.get("url", "#"))
        page_url = html_lib.escape(entry.get("page_url", "#"))
        thumbs = random_thumb_urls(entry.get("page_url", ""), thumb_count)
        imgs_html = "".join(
            f'<img src="{html_lib.escape(src)}" loading="lazy" referrerpolicy="no-referrer" '
            f'onerror="this.style.display=\'none\'" alt="Frame preview">'
            for src in thumbs
        )
        cards.append(
            f"""<article class="card">
  <div class="meta">
    <span class="badge">#{idx}</span>
    <span class="dur">{duration}</span>
    <a class="title" href="{video_url}" target="_blank" rel="noreferrer">{name}</a>
    <a class="ext" href="{page_url}" target="_blank" rel="noreferrer" title="Open video webpage">page</a>
  </div>
  <div class="thumbs">{imgs_html}</div>
</article>"""
        )

    safe_title = html_lib.escape(title_label)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<title>{safe_title}</title>
<style>
  :root {{ color-scheme: dark; }}
  body {{ margin: 0; padding: 24px; font-family: system-ui, -apple-system, sans-serif; background: #111317; color: #e8eaed; }}
  header {{ max-width: 1200px; margin: 0 auto 20px; }}
  h1 {{ margin: 0 0 6px; font-size: 20px; }}
  .hint {{ color: #9aa0a6; font-size: 14px; margin: 0; }}
  .list {{ max-width: 1200px; margin: 0 auto; display: flex; flex-direction: column; gap: 16px; }}
  .card {{ background: #1b1f26; border: 1px solid #2b313c; border-radius: 10px; padding: 14px; }}
  .meta {{ display: flex; align-items: center; gap: 10px; margin-bottom: 12px; flex-wrap: wrap; }}
  .badge {{ background: #ffa31a; color: #111; font-weight: 700; padding: 2px 8px; border-radius: 6px; font-size: 14px; }}
  .dur {{ background: #2b313c; color: #e8eaed; padding: 2px 8px; border-radius: 6px; font-size: 13px; font-variant-numeric: tabular-nums; }}
  .title {{ color: #f1f3f4; text-decoration: none; font-weight: 600; font-size: 15px; }}
  .title:hover {{ text-decoration: underline; color: #ffa31a; }}
  .ext {{ color: #8ab4f8; text-decoration: none; font-size: 11px; opacity: 0.85; }}
  .ext:hover {{ text-decoration: underline; opacity: 1; }}
  .thumbs {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; }}
  .thumbs img {{ width: 100%; aspect-ratio: 16 / 9; object-fit: cover; border-radius: 6px; background: #0d0f12; display: block; }}
</style>
</head>
<body>
  <header>
    <h1>{safe_title} ({len(matches)})</h1>
    <p class="hint">Click any video title to open the video directly (or click <code>page</code> for the video webpage), then return to your terminal and enter the number(s) to download (e.g. <code>1</code>, <code>1 3</code>, <code>1-3</code>, <code>all</code>, or <code>random</code>).</p>
  </header>
  <main class="list">
    {"".join(cards)}
  </main>
</body>
</html>
"""


def write_preview_html(
    matches: list[tuple[dict[str, Any], Path, float]],
    title_label: str,
    preview_path: Path,
    thumb_count: int,
) -> Path:
    """Write the HTML preview gallery to `preview_path`."""
    doc = render_preview_html(matches, title_label, thumb_count)
    preview_path.write_text(doc, encoding="utf-8")
    return preview_path


def open_preview_in_browser(preview_path: Path) -> bool:
    """Open `preview_path` in the user's browser (WSL-aware)."""
    target = str(preview_path)
    if "WSL_DISTRO_NAME" in os.environ:
        if shutil.which("wslview"):
            res = subprocess.run(["wslview", target], check=False)
            if res.returncode == 0:
                return True
        if shutil.which("cmd.exe"):
            win_target = target
            if shutil.which("wslpath"):
                win_target = subprocess.check_output(["wslpath", "-w", target], text=True).strip()
            res = subprocess.run(
                ["cmd.exe", "/c", "start", "", win_target],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            if res.returncode == 0:
                return True
    return webbrowser.open(preview_path.as_uri())


def interactive_select(
    matches: list[tuple[dict[str, Any], Path, float]],
    pick_expr: str | None,
    header: str = "Best matches",
) -> list[tuple[dict[str, Any], Path]]:
    """Display candidate videos and let the user pick which video(s) to download."""
    if not matches:
        print("No matching videos found.", file=sys.stderr)
        return []

    print(f"\n{header} ({len(matches)}):")
    for idx, (entry, _dest, _score) in enumerate(matches, start=1):
        duration = entry.get("duration", "??:??")
        name = entry.get("name", "")
        print(f"  {idx:2d}. [{duration}] {name}")

    if pick_expr is not None:
        selected = parse_selection(pick_expr, len(matches))
        if pick_expr.strip().lower() in {"random", "rand"} and selected:
            chosen = selected[0]
            print(f"Randomly selected: #{chosen + 1}. {matches[chosen][0].get('name', '')}")
        return [(matches[i][0], matches[i][1]) for i in selected]

    while True:
        try:
            raw = input(
                "\nSelect video number(s) to download (e.g. 1, 1 3, 1-3, all, random, or q): "
            )
        except (EOFError, KeyboardInterrupt):
            print()
            return []
        try:
            selected = parse_selection(raw, len(matches))
            if raw.strip().lower() in {"random", "rand"} and selected:
                chosen = selected[0]
                print(
                    f"Randomly selected: #{chosen + 1}. {matches[chosen][0].get('name', '')}"
                )
            return [(matches[i][0], matches[i][1]) for i in selected]
        except ValueError as exc:
            print(f"Invalid input: {exc}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Download or search videos from videos.json."
    )
    parser.add_argument(
        "-i", "--input", default="videos.json", help="Input JSON file (default: videos.json)"
    )
    parser.add_argument(
        "-d", "--output-dir", default="downloads", help="Directory to save downloaded videos"
    )
    parser.add_argument(
        "-s",
        "--search",
        nargs="?",
        const="",
        default=None,
        help="Search videos by name (optionally omit text to be prompted interactively)",
    )
    parser.add_argument(
        "-r",
        "--random",
        action="store_true",
        help="Select random videos (shows -n random picks with preview, or combine with --pick random)",
    )
    parser.add_argument(
        "-n",
        "--top",
        type=int,
        default=10,
        help="Number of matches to show in --search or --random mode (default: 10)",
    )
    parser.add_argument(
        "--pick",
        default=None,
        help="Auto-select result(s) without prompting (e.g. 1, 1-3, all, random)",
    )
    parser.add_argument(
        "--images",
        type=int,
        default=5,
        help="Random preview images per match in web preview; 0 disables preview (default: 5)",
    )
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Write preview.html without opening a browser automatically",
    )
    parser.add_argument(
        "--min-minutes",
        type=float,
        default=None,
        help="Minimum video duration in minutes (default: 20 in batch mode, 0 in --search mode)",
    )
    parser.add_argument(
        "-w", "--workers", type=int, default=3, help="Concurrent video downloads (default: 3)"
    )
    parser.add_argument(
        "-c",
        "--connections",
        type=int,
        default=4,
        help="Parallel byte-range connections per video (default: 4; 1 disables segmented mode)",
    )
    parser.add_argument(
        "--limit", type=int, default=None, help="Optional max number of videos to download"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print matched videos and target filenames without downloading",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    input_path = Path(args.input)
    if not input_path.exists():
        print(f"Error: {input_path} not found.", file=sys.stderr)
        return 1

    entries: list[dict[str, Any]] = json.loads(input_path.read_text(encoding="utf-8"))
    is_search = args.search is not None
    is_interactive = is_search or args.random
    min_minutes = (0.0 if is_interactive else 20.0) if args.min_minutes is None else args.min_minutes
    min_seconds = int(min_minutes * 60)

    eligible = [
        entry
        for entry in entries
        if entry.get("url") and parse_duration_seconds(entry.get("duration", "")) > min_seconds
    ]

    output_dir = Path(args.output_dir)
    # Assign paths before slicing/searching so duplicate-title IDs stay consistent.
    tasks = assign_target_paths(eligible, output_dir)

    if is_interactive:
        if is_search:
            query = args.search
            if not query.strip():
                try:
                    query = input("Enter search query: ")
                except (EOFError, KeyboardInterrupt):
                    print()
                    return 0
            if not query.strip():
                print("Empty search query.", file=sys.stderr)
                return 1
            matches = search_tasks(tasks, query, args.top)
            preview_title = f'Matches for "{query}"'
            select_header = "Best matches"
        else:
            matches = random_tasks(tasks, args.top)
            preview_title = "Random picks"
            select_header = "Random picks"

        pick_expr = args.pick
        if is_search and args.random and pick_expr is None:
            pick_expr = "random"

        if args.dry_run:
            for idx, (entry, dest, score) in enumerate(matches, start=1):
                thumbs = random_thumb_urls(entry.get("page_url", ""), args.images)
                score_part = f" (score={score:.2f})" if is_search else ""
                print(
                    f"{idx:2d}. [{entry.get('duration', '')}]{score_part} "
                    f"{dest.name} <- {entry['url']}"
                )
                if thumbs:
                    print(f"    thumbs: {', '.join(thumbs)}")
            return 0
        if matches and args.images > 0 and pick_expr is None:
            preview_path = write_preview_html(
                matches, preview_title, Path("preview.html").resolve(), args.images
            )
            print(
                f"[preview] Web gallery written to: {preview_path}",
                file=sys.stderr,
            )
            if not args.no_open:
                if not open_preview_in_browser(preview_path):
                    print(
                        f"[preview] Open {preview_path} in your browser.",
                        file=sys.stderr,
                    )
        tasks = interactive_select(matches, pick_expr, header=select_header)
    else:
        print(
            f"[filter] {len(eligible)}/{len(entries)} videos have duration > {min_minutes:g} min",
            file=sys.stderr,
        )
        if args.limit is not None:
            tasks = tasks[: args.limit]
        if args.dry_run:
            for entry, dest in tasks:
                print(f"[{entry.get('duration', '')}] {dest.name} <- {entry['url']}")
            return 0

    if not tasks:
        print("[done] Nothing selected to download.", file=sys.stderr)
        return 0

    counts = {"downloaded": 0, "skipped": 0, "failed": 0}
    connections = max(1, args.connections)
    with DownloadProgress() as progress:
        def run_task(entry: dict[str, Any], dest: Path) -> tuple[str, Path, str]:
            title = entry.get("name") or dest.stem
            on_progress, finish = progress.make_callback(title)
            try:
                return download_one(entry, dest, connections=connections, on_progress=on_progress)
            finally:
                finish()

        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futures = {pool.submit(run_task, entry, dest): (entry, dest) for entry, dest in tasks}
            completed = 0
            for future in as_completed(futures):
                entry, _orig_dest = futures[future]
                status, dest, info = future.result()
                counts[status] += 1
                completed += 1
                title = entry.get("name") or dest.stem
                progress.log(f"[{completed}/{len(tasks)}] {status.upper()}: {title} ({info})")

    print(
        f"[done] downloaded={counts['downloaded']}, "
        f"skipped={counts['skipped']}, failed={counts['failed']}",
        file=sys.stderr,
    )
    return 1 if counts["failed"] > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
