#!/usr/bin/env python3
"""FastAPI web server for searching, streaming, scraping, and downloading videos."""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from download_videos import (
    assign_target_paths,
    download_one,
    extract_video_id,
    get_session as get_download_session,
    parse_duration_seconds,
    random_tasks,
    random_thumb_urls,
    search_tasks,
)
from scrape_videos import (
    DEFAULT_URL,
    collect_listings,
    extract_video_streams,
    fetch_with_retries,
    get_session as get_scrape_session,
    pick_primary_stream,
    scrape_video_entry,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
VIDEOS_FILE = Path(os.environ.get("VIDEOS_FILE", str(BASE_DIR / "videos.json")))
SCRAPE_LINKS_FILE = Path(
    os.environ.get("SCRAPE_LINKS_FILE", str(VIDEOS_FILE.parent / "scrape_links.json"))
)
BOOKMARKS_FILE = Path(
    os.environ.get("BOOKMARKS_FILE", str(VIDEOS_FILE.parent / "bookmarks.json"))
)
DOWNLOADS_DIR = Path(os.environ.get("DOWNLOADS_DIR", str(BASE_DIR / "downloads")))
DOWNLOAD_WORKERS = max(1, int(os.environ.get("DOWNLOAD_WORKERS", "2")))
DOWNLOAD_CONNECTIONS = max(1, int(os.environ.get("DOWNLOAD_CONNECTIONS", "4")))
APP_USERNAME = os.environ.get("APP_USERNAME", "").strip()
APP_PASSWORD = os.environ.get("APP_PASSWORD", "").strip()

security = HTTPBasic(auto_error=False)


def require_auth(
    credentials: HTTPBasicCredentials | None = Depends(security),
) -> None:
    """Enforce HTTP Basic Auth when APP_USERNAME and APP_PASSWORD are set."""
    if not (APP_USERNAME and APP_PASSWORD):
        return
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Basic"},
        )
    valid_user = secrets.compare_digest(credentials.username, APP_USERNAME)
    valid_pass = secrets.compare_digest(credentials.password, APP_PASSWORD)
    if not (valid_user and valid_pass):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Basic"},
        )


class CatalogStore:
    """Thread-safe cache over videos.json with target download path mapping."""

    def __init__(self, videos_path: Path, downloads_dir: Path) -> None:
        self._videos_path = videos_path
        self._downloads_dir = downloads_dir
        self._lock = threading.Lock()
        self._mtime: float | None = None
        self._tasks: list[tuple[dict[str, Any], Path]] = []
        self._by_page_url: dict[str, tuple[dict[str, Any], Path]] = {}
        self._by_filename: dict[str, dict[str, Any]] = {}

    def get_tasks(self) -> list[tuple[dict[str, Any], Path]]:
        with self._lock:
            self._reload_if_needed()
            return list(self._tasks)

    def get_by_page_url(self, page_url: str) -> tuple[dict[str, Any], Path] | None:
        with self._lock:
            self._reload_if_needed()
            return self._by_page_url.get(page_url)

    def get_by_filename(self, filename: str) -> dict[str, Any] | None:
        with self._lock:
            self._reload_if_needed()
            return self._by_filename.get(filename)

    def _reload_if_needed(self) -> None:
        if not self._videos_path.exists():
            self._tasks = []
            self._by_page_url = {}
            self._by_filename = {}
            self._mtime = None
            return

        mtime = self._videos_path.stat().st_mtime
        if self._mtime == mtime and self._tasks:
            return

        raw = json.loads(self._videos_path.read_text(encoding="utf-8"))
        valid = [entry for entry in raw if isinstance(entry, dict) and entry.get("url")]
        tasks = assign_target_paths(valid, self._downloads_dir)
        self._tasks = tasks
        self._by_page_url = {
            entry["page_url"]: (entry, dest)
            for entry, dest in tasks
            if entry.get("page_url")
        }
        self._by_filename = {dest.name: entry for entry, dest in tasks}
        self._mtime = mtime


class DownloadManager:
    """Manages background video downloads and live byte-level progress."""

    def __init__(self, max_workers: int, connections: int) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers)
        self._connections = connections
        self._lock = threading.Lock()
        self._jobs: dict[str, dict[str, Any]] = {}
        self._stop_events: dict[int, threading.Event] = {}
        self._next_run_id = 0

    def _public_job(self, job: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in job.items() if k != "run_id"}

    def enqueue(self, entry: dict[str, Any], dest: Path) -> dict[str, Any]:
        page_url = entry.get("page_url") or dest.name
        with self._lock:
            existing = self._jobs.get(page_url)
            if existing and existing["status"] in {"queued", "downloading"}:
                return self._public_job(existing)

            self._next_run_id += 1
            run_id = self._next_run_id
            stop_event = threading.Event()
            self._stop_events[run_id] = stop_event

            part_exists = dest.with_name(dest.name + ".part").exists()
            prev_done = existing.get("bytes_done", 0) if (existing and part_exists) else 0
            prev_total = existing.get("total_bytes") if (existing and part_exists) else None

            job: dict[str, Any] = {
                "run_id": run_id,
                "page_url": page_url,
                "name": entry.get("name", dest.stem),
                "duration": entry.get("duration", ""),
                "filename": dest.name,
                "status": "queued",
                "bytes_done": prev_done,
                "total_bytes": prev_total,
                "message": "Resuming..." if prev_done > 0 else "Queued",
                "updated_at": time.time(),
            }
            self._jobs[page_url] = job

        self._executor.submit(self._run_job, page_url, run_id, entry, dest, stop_event)
        return self._public_job(job)

    def stop(self, page_url: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(page_url)
            if job is None:
                return None
            run_id = job.get("run_id")
            if isinstance(run_id, int):
                stop_event = self._stop_events.get(run_id)
                if stop_event is not None:
                    stop_event.set()
            if job["status"] == "queued":
                job["status"] = "paused"
                job["message"] = "Paused"
                job["updated_at"] = time.time()
            elif job["status"] == "downloading":
                job["message"] = "Stopping..."
                job["updated_at"] = time.time()
            return self._public_job(job)

    def _run_job(
        self,
        page_url: str,
        run_id: int,
        entry: dict[str, Any],
        dest: Path,
        stop_event: threading.Event,
    ) -> None:
        with self._lock:
            job = self._jobs.get(page_url)
            if job is None or job.get("run_id") != run_id or stop_event.is_set():
                if job is not None and job.get("run_id") == run_id and stop_event.is_set():
                    job["status"] = "paused"
                    job["message"] = "Paused"
                    job["updated_at"] = time.time()
                self._stop_events.pop(run_id, None)
                return
            job["status"] = "downloading"
            job["message"] = "Resuming..." if job.get("bytes_done", 0) > 0 else "Starting..."
            job["updated_at"] = time.time()

        def on_progress(written: int, total: int | None) -> None:
            with self._lock:
                current = self._jobs.get(page_url)
                if current is None or current.get("run_id") != run_id or stop_event.is_set():
                    return
                current["bytes_done"] = max(0, written)
                if total is not None and total > 0:
                    current["total_bytes"] = total
                if current["bytes_done"] > 0:
                    current["message"] = "Downloading..."
                current["updated_at"] = time.time()

        try:
            outcome, final_dest, note = download_one(
                entry=entry,
                dest=dest,
                retries=3,
                connections=self._connections,
                on_progress=on_progress,
                stop_event=stop_event,
            )
            with self._lock:
                current = self._jobs.get(page_url)
                if current is not None and current.get("run_id") == run_id:
                    if outcome == "paused":
                        current["status"] = "paused"
                    elif outcome in {"downloaded", "skipped"}:
                        current["status"] = "done"
                    else:
                        current["status"] = "failed"
                    current["message"] = note
                    current["filename"] = final_dest.name
                    if current["status"] == "done" and final_dest.exists():
                        size = final_dest.stat().st_size
                        current["bytes_done"] = size
                        current["total_bytes"] = size
                    current["updated_at"] = time.time()
        except Exception as exc:
            with self._lock:
                current = self._jobs.get(page_url)
                if current is not None and current.get("run_id") == run_id:
                    current["status"] = "paused" if stop_event.is_set() else "failed"
                    current["message"] = "Paused" if stop_event.is_set() else str(exc)
                    current["updated_at"] = time.time()
        finally:
            with self._lock:
                self._stop_events.pop(run_id, None)

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            jobs = [self._public_job(job) for job in self._jobs.values()]
        jobs.sort(key=lambda item: item["updated_at"], reverse=True)
        return jobs


class ScrapeManager:
    """Runs catalog scraping in a background thread and updates videos.json."""

    def __init__(self, videos_path: Path) -> None:
        self._videos_path = videos_path
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {
            "running": False,
            "phase": "idle",
            "collected": 0,
            "scraped": 0,
            "total": 0,
            "error": None,
            "updated_at": None,
        }

    def status(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._state)

    def start(self, url: str, max_pages: int | None) -> dict[str, Any]:
        with self._lock:
            if self._state["running"]:
                return dict(self._state)
            self._state = {
                "running": True,
                "phase": "listings",
                "collected": 0,
                "scraped": 0,
                "total": 0,
                "error": None,
                "updated_at": time.time(),
            }

        thread = threading.Thread(
            target=self._run, args=(url or DEFAULT_URL, max_pages), daemon=True
        )
        thread.start()
        return self.status()

    def _run(self, url: str, max_pages: int | None) -> None:
        try:
            session = get_scrape_session()
            listings = collect_listings(session, url, max_pages=max_pages, delay=0.0)
            with self._lock:
                self._state["phase"] = "streams"
                self._state["collected"] = len(listings)
                self._state["total"] = len(listings)
                self._state["updated_at"] = time.time()

            results: list[dict[str, Any]] = []
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = [pool.submit(scrape_video_entry, item, 0.0) for item in listings]
                for fut in as_completed(futures):
                    results.append(fut.result())
                    with self._lock:
                        self._state["scraped"] += 1
                        self._state["updated_at"] = time.time()

            order = {item["page_url"]: idx for idx, item in enumerate(listings)}
            results.sort(key=lambda item: order.get(item["page_url"], 10**9))

            self._videos_path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._videos_path.with_suffix(".json.tmp")
            tmp_path.write_text(
                json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            tmp_path.replace(self._videos_path)

            with self._lock:
                self._state["running"] = False
                self._state["phase"] = "done"
                self._state["updated_at"] = time.time()
        except Exception as exc:
            with self._lock:
                self._state["running"] = False
                self._state["phase"] = "error"
                self._state["error"] = str(exc)
                self._state["updated_at"] = time.time()


class ScrapeLinkStore:
    """Thread-safe JSON store for saved catalog scrape URLs."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    @staticmethod
    def derive_label(url: str) -> str:
        parsed = urlparse(url)
        query_q = parse_qs(parsed.query).get("q", [])
        if query_q and query_q[0].strip():
            return query_q[0].strip()
        path = parsed.path.strip("/")
        if path:
            return f"{parsed.netloc}/{path}"
        return parsed.netloc or url

    @staticmethod
    def _validate_url(url: str) -> str:
        cleaned = url.strip()
        parsed = urlparse(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise HTTPException(status_code=400, detail="Invalid http(s) URL")
        return cleaned

    def _read_unlocked(self) -> list[dict[str, str]]:
        if not self._path.exists():
            return [{"url": DEFAULT_URL, "label": self.derive_label(DEFAULT_URL)}]
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            return [{"url": DEFAULT_URL, "label": self.derive_label(DEFAULT_URL)}]
        links: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            url = str(item.get("url", "")).strip()
            if not url or url in seen:
                continue
            seen.add(url)
            label = str(item.get("label", "")).strip() or self.derive_label(url)
            links.append({"url": url, "label": label})
        return links

    def _write_unlocked(self, links: list[dict[str, str]]) -> None:
        _write_json_atomic(self._path, links)

    def list_links(self) -> list[dict[str, str]]:
        with self._lock:
            return self._read_unlocked()

    def save_link(self, url: str, label: str | None = None) -> list[dict[str, str]]:
        cleaned = self._validate_url(url)
        clean_label = (label or "").strip()
        with self._lock:
            links = self._read_unlocked()
            existing = next((item for item in links if item["url"] == cleaned), None)
            resolved_label = (
                clean_label
                or (existing["label"] if existing else "")
                or self.derive_label(cleaned)
            )
            updated = [item for item in links if item["url"] != cleaned]
            updated.insert(0, {"url": cleaned, "label": resolved_label})
            self._write_unlocked(updated)
            return updated

    def delete_link(self, url: str) -> list[dict[str, str]]:
        cleaned = url.strip()
        with self._lock:
            links = [item for item in self._read_unlocked() if item["url"] != cleaned]
            self._write_unlocked(links)
            return links


def _write_json_atomic(path: Path, data: Any) -> None:
    """Atomically write JSON data via a sibling temp file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(path)


class BookmarkStore:
    """Persistent thread-safe store for bookmarked videos without downloading."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def _read_unlocked(self) -> list[dict[str, Any]]:
        if not self._path.exists():
            return []
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except Exception:
            return []
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            page_url = str(item.get("page_url", "")).strip()
            if not page_url or page_url in seen:
                continue
            seen.add(page_url)
            items.append(
                {
                    "page_url": page_url,
                    "name": str(item.get("name", "")).strip(),
                    "duration": str(item.get("duration", "")).strip(),
                    "url": str(item.get("url", "")).strip(),
                    "saved_at": float(item.get("saved_at") or 0.0),
                }
            )
        return items

    def list_bookmarks(self) -> list[dict[str, Any]]:
        with self._lock:
            return self._read_unlocked()

    def bookmarked_urls(self) -> set[str]:
        with self._lock:
            return {item["page_url"] for item in self._read_unlocked()}

    def add_bookmark(self, entry: dict[str, Any]) -> list[dict[str, Any]]:
        page_url = str(entry.get("page_url", "")).strip()
        if not page_url:
            raise HTTPException(status_code=400, detail="page_url is required")
        with self._lock:
            current = self._read_unlocked()
            updated = [item for item in current if item["page_url"] != page_url]
            updated.insert(
                0,
                {
                    "page_url": page_url,
                    "name": str(entry.get("name", "")).strip() or page_url,
                    "duration": str(entry.get("duration", "")).strip(),
                    "url": str(entry.get("url", "")).strip(),
                    "saved_at": float(entry.get("saved_at") or time.time()),
                },
            )
            _write_json_atomic(self._path, updated)
            return updated

    def remove_bookmark(self, page_url: str) -> list[dict[str, Any]]:
        cleaned = page_url.strip()
        with self._lock:
            updated = [item for item in self._read_unlocked() if item["page_url"] != cleaned]
            _write_json_atomic(self._path, updated)
            return updated


catalog = CatalogStore(VIDEOS_FILE, DOWNLOADS_DIR)
downloads = DownloadManager(max_workers=DOWNLOAD_WORKERS, connections=DOWNLOAD_CONNECTIONS)
scraper = ScrapeManager(VIDEOS_FILE)
scrape_links = ScrapeLinkStore(SCRAPE_LINKS_FILE)
bookmarks = BookmarkStore(BOOKMARKS_FILE)

app = FastAPI(title="TNG Video Server", dependencies=[Depends(require_auth)])
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class DownloadRequest(BaseModel):
    page_url: str


class ScrapeRequest(BaseModel):
    url: str = DEFAULT_URL
    max_pages: int | None = None
    label: str | None = None


class ScrapeLinkRequest(BaseModel):
    url: str
    label: str | None = None


class BookmarkRequest(BaseModel):
    page_url: str
    name: str | None = None
    duration: str | None = None
    url: str | None = None


class DeleteLibraryRequest(BaseModel):
    filename: str


def _safe_media_path(filename: str) -> Path:
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    root = DOWNLOADS_DIR.resolve()
    candidate = (root / filename).resolve()
    if candidate.parent != root or not candidate.is_file():
        raise HTTPException(status_code=404, detail="File not found")
    return candidate


def _unlink_library_file(filename: str) -> dict[str, Any]:
    target = _safe_media_path(filename)
    target.unlink()
    return {"deleted": filename}


def _serialize_match(
    entry: dict[str, Any],
    dest: Path,
    score: float,
    thumb_count: int,
    bookmarked: bool = False,
) -> dict[str, Any]:
    page_url = entry.get("page_url", "")
    duration = entry.get("duration", "")
    is_downloaded = dest.exists() and dest.stat().st_size > 0
    return {
        "id": extract_video_id(page_url) or dest.stem,
        "name": entry.get("name", ""),
        "duration": duration,
        "duration_seconds": parse_duration_seconds(duration),
        "url": entry.get("url", ""),
        "page_url": page_url,
        "filename": dest.name,
        "downloaded": is_downloaded,
        "bookmarked": bookmarked,
        "media_url": f"/media/{dest.name}" if is_downloaded else None,
        "thumbs": random_thumb_urls(page_url, thumb_count),
        "score": round(score, 3),
    }


def _serialize_bookmarks(items: list[dict[str, Any]], thumb_count: int) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for item in items:
        page_url = item["page_url"]
        match = catalog.get_by_page_url(page_url)
        if match:
            entry, dest = match
            data = _serialize_match(entry, dest, 1.0, thumb_count, bookmarked=True)
            data["saved_at"] = item.get("saved_at", 0.0)
            serialized.append(data)
            continue
        serialized.append(
            {
                "id": extract_video_id(page_url) or page_url,
                "name": item.get("name") or page_url,
                "duration": item.get("duration", ""),
                "duration_seconds": parse_duration_seconds(item.get("duration", "")),
                "url": item.get("url", ""),
                "page_url": page_url,
                "filename": None,
                "downloaded": False,
                "bookmarked": True,
                "media_url": None,
                "thumbs": random_thumb_urls(page_url, thumb_count) if thumb_count > 0 else [],
                "saved_at": item.get("saved_at", 0.0),
                "score": 1.0,
            }
        )
    return serialized


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="Frontend not found")
    return HTMLResponse(
        index_file.read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "ok": True,
        "catalog_count": len(catalog.get_tasks()),
        "downloads_dir": str(DOWNLOADS_DIR),
    }


@app.get("/api/catalog")
def get_catalog(
    q: str = Query(default="", description="Search query"),
    mode: str = Query(default="search", pattern="^(search|random)$"),
    min_minutes: float = Query(default=0.0, ge=0.0),
    limit: int = Query(default=15, ge=1, le=50),
    thumbs: int = Query(default=5, ge=0, le=10),
) -> dict[str, Any]:
    tasks = catalog.get_tasks()
    min_seconds = int(min_minutes * 60)
    filtered = [
        (entry, dest)
        for entry, dest in tasks
        if parse_duration_seconds(entry.get("duration", "")) >= min_seconds
    ]

    if mode == "random" or not q.strip():
        matches = random_tasks(filtered, limit)
    else:
        matches = search_tasks(filtered, q.strip(), limit)

    bookmarked_urls = bookmarks.bookmarked_urls()
    return {
        "total_catalog": len(tasks),
        "filtered_count": len(filtered),
        "bookmark_count": len(bookmarked_urls),
        "items": [
            _serialize_match(
                entry,
                dest,
                score,
                thumbs,
                bookmarked=entry.get("page_url", "") in bookmarked_urls,
            )
            for entry, dest, score in matches
        ],
    }


@app.get("/api/stream-url")
def refresh_stream_url(page_url: str = Query(..., min_length=1)) -> dict[str, Any]:
    match = catalog.get_by_page_url(page_url)
    fallback_url = match[0].get("url") if match else None
    try:
        session = get_download_session()
        page_html = fetch_with_retries(session, page_url)
        streams = extract_video_streams(page_html, page_url)
        primary = pick_primary_stream(streams)
        if primary:
            return {"url": primary, "streams": streams, "refreshed": True}
    except Exception:
        pass
    if fallback_url:
        return {"url": fallback_url, "streams": [], "refreshed": False}
    raise HTTPException(status_code=502, detail="Could not resolve video stream URL")


@app.post("/api/downloads")
def start_download(payload: DownloadRequest) -> dict[str, Any]:
    match = catalog.get_by_page_url(payload.page_url)
    if not match:
        raise HTTPException(status_code=404, detail="Video not found in catalog")
    entry, dest = match
    job = downloads.enqueue(entry, dest)
    return {"job": job}


@app.post("/api/downloads/stop")
def stop_download(payload: DownloadRequest) -> dict[str, Any]:
    job = downloads.stop(payload.page_url)
    if job is None:
        raise HTTPException(status_code=404, detail="Download job not found")
    return {"job": job}


@app.post("/api/downloads/resume")
def resume_download(payload: DownloadRequest) -> dict[str, Any]:
    match = catalog.get_by_page_url(payload.page_url)
    if not match:
        raise HTTPException(status_code=404, detail="Video not found in catalog")
    entry, dest = match
    job = downloads.enqueue(entry, dest)
    return {"job": job}


@app.get("/api/downloads")
def list_downloads(
    thumbs: int = Query(default=5, ge=0, le=10),
) -> dict[str, Any]:
    DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)
    files: list[dict[str, Any]] = []
    for path in DOWNLOADS_DIR.iterdir():
        if not path.is_file() or path.name.endswith((".part", ".part.state.json", ".seg.json", ".tmp")):
            continue
        stat = path.stat()
        entry = catalog.get_by_filename(path.name)
        page_url = entry.get("page_url", "") if entry else ""
        files.append(
            {
                "filename": path.name,
                "name": entry.get("name") if entry else None,
                "duration": entry.get("duration") if entry else None,
                "page_url": page_url or None,
                "images": random_thumb_urls(page_url, thumbs) if page_url and thumbs > 0 else [],
                "size_bytes": stat.st_size,
                "modified_at": stat.st_mtime,
                "media_url": f"/media/{path.name}",
                "download_url": f"/media/{path.name}?download=1",
            }
        )
    files.sort(key=lambda item: item["modified_at"], reverse=True)
    return {"jobs": downloads.list_jobs(), "files": files}


@app.delete("/api/library/{filename}")
def delete_library_file(filename: str) -> dict[str, Any]:
    return _unlink_library_file(filename)


@app.post("/api/library/delete")
def delete_library_file_post(payload: DeleteLibraryRequest) -> dict[str, Any]:
    return _unlink_library_file(payload.filename)


@app.get("/api/bookmarks")
def list_bookmarks(thumbs: int = Query(default=5, ge=0, le=10)) -> dict[str, Any]:
    return {"bookmarks": _serialize_bookmarks(bookmarks.list_bookmarks(), thumbs)}


@app.post("/api/bookmarks")
def add_bookmark(
    payload: BookmarkRequest,
    thumbs: int = Query(default=5, ge=0, le=10),
) -> dict[str, Any]:
    match = catalog.get_by_page_url(payload.page_url)
    entry = (
        dict(match[0])
        if match
        else {
            "page_url": payload.page_url,
            "name": payload.name or payload.page_url,
            "duration": payload.duration or "",
            "url": payload.url or "",
        }
    )
    updated = bookmarks.add_bookmark(entry)
    return {"bookmarks": _serialize_bookmarks(updated, thumbs)}


@app.post("/api/bookmarks/remove")
def remove_bookmark_post(
    payload: DownloadRequest,
    thumbs: int = Query(default=5, ge=0, le=10),
) -> dict[str, Any]:
    updated = bookmarks.remove_bookmark(payload.page_url)
    return {"bookmarks": _serialize_bookmarks(updated, thumbs)}


@app.delete("/api/bookmarks")
def delete_bookmark(
    page_url: str = Query(..., min_length=1),
    thumbs: int = Query(default=5, ge=0, le=10),
) -> dict[str, Any]:
    updated = bookmarks.remove_bookmark(page_url)
    return {"bookmarks": _serialize_bookmarks(updated, thumbs)}


@app.get("/media/{filename}")
def serve_media(
    filename: str,
    download: bool = Query(default=False),
) -> FileResponse:
    target = _safe_media_path(filename)
    headers: dict[str, str] = {}
    if download:
        headers["Content-Disposition"] = f'attachment; filename="{target.name}"'
    return FileResponse(path=target, media_type="video/mp4", headers=headers)


@app.get("/api/scrape")
def get_scrape_status() -> dict[str, Any]:
    return scraper.status()


@app.post("/api/scrape")
def trigger_scrape(payload: ScrapeRequest) -> dict[str, Any]:
    target_url = (payload.url or DEFAULT_URL).strip()
    scrape_links.save_link(target_url, label=payload.label)
    return scraper.start(url=target_url, max_pages=payload.max_pages)


@app.get("/api/scrape/links")
def list_scrape_links() -> dict[str, Any]:
    return {"links": scrape_links.list_links()}


@app.post("/api/scrape/links")
def save_scrape_link(payload: ScrapeLinkRequest) -> dict[str, Any]:
    return {"links": scrape_links.save_link(payload.url, label=payload.label)}


@app.delete("/api/scrape/links")
def delete_scrape_link(url: str = Query(..., min_length=1)) -> dict[str, Any]:
    return {"links": scrape_links.delete_link(url)}


if __name__ == "__main__":
    import uvicorn

    host = os.environ.get("APP_HOST", "0.0.0.0")
    port = int(os.environ.get("APP_PORT", "8000"))
    uvicorn.run("server:app", host=host, port=port, reload=False)
