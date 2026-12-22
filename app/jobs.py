"""Background download jobs.

The phone starts a job, polls it for progress, then fetches the finished
file. Doing it this way keeps long downloads from timing out the request.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp

from .extract import OUTBOUND_PROXY, _friendly_ytdlp_error, _quiet_logger, http_client
from .safety import check_public_url

MAX_BYTES = int(os.environ.get("MAX_FILE_MB", "1500")) * 1024 * 1024
JOB_TTL = int(os.environ.get("JOB_TTL_SECONDS", "3600"))
WORKERS = int(os.environ.get("MAX_PARALLEL_DOWNLOADS", "3"))
WORK_DIR = Path(os.environ.get("WORK_DIR", tempfile.gettempdir())) / "ultra-downloader"
WORK_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class Job:
    id: str
    url: str
    option: str
    media_url: str | None = None
    media_urls: list[str] = field(default_factory=list)
    files: list[Path] = field(default_factory=list)
    status: str = "queued"  # queued | downloading | processing | done | error
    progress: float = 0.0
    speed: str | None = None
    eta: int | None = None
    error: str | None = None
    file_path: Path | None = None
    file_name: str | None = None
    created: float = field(default_factory=time.time)

    @property
    def dir(self) -> Path:
        return WORK_DIR / self.id

    def public(self) -> dict:
        size = self.file_path.stat().st_size if self.file_path and self.file_path.exists() else None
        return {
            "id": self.id,
            "status": self.status,
            "progress": round(self.progress, 1),
            "speed": self.speed,
            "eta": self.eta,
            "error": self.error,
            "file_name": self.file_name,
            "size": size,
            # Every file on its own, so a phone can save them all to Photos at once.
            "files": [{"name": f.name, "size": f.stat().st_size} for f in self.files if f.exists()],
        }


_jobs: dict[str, Job] = {}
_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=WORKERS)


MAX_ITEMS = 50


def create_job(url: str, option: str, media_url: str | None = None, media_urls: list[str] | None = None) -> Job:
    cleanup()
    check_public_url(url)
    if media_url:
        check_public_url(media_url)
    media_urls = (media_urls or [])[:MAX_ITEMS]
    for u in media_urls:
        check_public_url(u)
    job = Job(id=uuid.uuid4().hex, url=url, option=option, media_url=media_url, media_urls=media_urls)
    job.dir.mkdir(parents=True, exist_ok=True)
    with _lock:
        _jobs[job.id] = job
    _pool.submit(_run, job)
    return job


def get_job(job_id: str) -> Job | None:
    with _lock:
        return _jobs.get(job_id)


def cleanup():
    now = time.time()
    with _lock:
        old = [j for j in _jobs.values() if now - j.created > JOB_TTL]
        for j in old:
            _jobs.pop(j.id, None)
    for j in old:
        shutil.rmtree(j.dir, ignore_errors=True)


def _run(job: Job):
    job.status = "downloading"
    try:
        engine, _, arg = job.option.partition(":")
        if engine == "ytdlp":
            _run_ytdlp(job, arg)
        elif engine == "gdl":
            _run_gallerydl(job, arg)
        elif engine == "direct":
            _run_direct(job, job.url)
        elif engine == "page":
            _run_direct(job, job.media_url or job.url)
        elif engine == "multi":
            if not job.media_urls:
                raise RuntimeError("No items to download.")
            for i, u in enumerate(job.media_urls, 1):
                job.progress = (i - 1) * 100 / len(job.media_urls)
                _run_direct(job, u, prefix=f"{i:02d}-", track=False)
        else:
            raise RuntimeError("Unknown download option.")
        _finish(job)
    except Exception as exc:  # noqa: BLE001 - report anything to the phone
        job.status = "error"
        msg = str(exc)
        job.error = _friendly_ytdlp_error(msg) if "ERROR" in msg else msg[:300]


def _finish(job: Job):
    files = [p for p in job.dir.rglob("*") if p.is_file() and not p.name.endswith((".part", ".ytdl"))]
    if not files:
        raise RuntimeError("The download finished but no file came out.")
    files.sort(key=lambda p: p.name)
    job.files = files
    if len(files) == 1:
        path = files[0]
    else:
        path = job.dir / "download.zip"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as zf:
            for f in files:
                zf.write(f, f.relative_to(job.dir))
    job.file_path = path
    job.file_name = path.name
    job.progress = 100.0
    job.status = "done"


# ---------------------------------------------------------------- yt-dlp

def _format_for(arg: str) -> tuple[str, list[dict]]:
    """Map an option to a yt-dlp format selector and post-processors.

    H.264 + AAC in MP4 is preferred so files play in the iPhone Photos app.
    """
    def video(limit: str) -> str:
        return (
            f"bv*{limit}[vcodec^=avc]+ba[acodec^=mp4a]/"
            f"bv*{limit}[vcodec^=avc]+ba/"
            f"b{limit}[vcodec^=avc]/"
            f"bv*{limit}+ba/b{limit}/b"
        )

    if arg == "best":
        return video(""), []
    if arg.startswith("h") and arg[1:].isdigit():
        return video(f"[height<={int(arg[1:])}]"), []
    if arg == "mp3":
        return "ba/b", [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}]
    if arg == "audio":
        return "ba[ext=m4a]/ba/b", []
    raise RuntimeError("Unknown format option.")


def _run_ytdlp(job: Job, arg: str):
    fmt, post = _format_for(arg)

    def hook(d):
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes") or 0
            if total:
                job.progress = min(99.0, done * 100 / total)
            job.speed = d.get("_speed_str", "").strip() or None
            job.eta = d.get("eta")
        elif d.get("status") == "finished":
            job.status = "processing"

    opts = {
        "format": fmt,
        "outtmpl": str(job.dir / "%(title).80B [%(id)s].%(ext)s"),
        "noplaylist": True,
        "merge_output_format": "mp4",
        "postprocessors": post,
        "progress_hooks": [hook],
        "postprocessor_hooks": [lambda d: setattr(job, "status", "processing")],
        "max_filesize": MAX_BYTES,
        "quiet": True,
        "no_warnings": True,
        "logger": _quiet_logger(),
        "socket_timeout": 30,
        "retries": 3,
        "concurrent_fragment_downloads": 4,
        "trim_file_name": 120,
    }
    if OUTBOUND_PROXY:
        opts["proxy"] = OUTBOUND_PROXY
    with yt_dlp.YoutubeDL(opts) as ydl:
        ydl.download([job.url])


# ---------------------------------------------------------------- gallery-dl

def _run_gallerydl(job: Job, arg: str):
    cmd = ["gallery-dl", "--quiet", "-D", str(job.dir), "--filesize-max", f"{MAX_BYTES // (1024 * 1024)}M"]
    if arg != "all":
        if not arg.isdigit():
            raise RuntimeError("Unknown item.")
        cmd += ["--range", arg]
    else:
        cmd += ["--range", "1-50"]
    if OUTBOUND_PROXY:
        cmd += ["--proxy", OUTBOUND_PROXY]
    cmd.append(job.url)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    if proc.returncode not in (0, 4) and not any(job.dir.iterdir()):
        raise RuntimeError((proc.stderr or "The gallery download failed.").strip().splitlines()[-1][:300])


# ---------------------------------------------------------------- direct

def _run_direct(job: Job, media_url: str, prefix: str = "", track: bool = True):
    name = Path(urlparse(media_url).path).name or "download"
    name = prefix + ("".join(c for c in name if c.isalnum() or c in "._- ")[:120] or "download")
    out = job.dir / name
    with http_client(timeout=60) as client:
        with client.stream("GET", media_url, headers={"Referer": job.url}) as resp:
            resp.raise_for_status()
            total = int(resp.headers.get("content-length") or 0)
            if total > MAX_BYTES:
                raise RuntimeError("That file is bigger than this server allows.")
            if "." not in name:
                ctype = resp.headers.get("content-type", "").split(";")[0]
                ext = {"video/mp4": ".mp4", "image/jpeg": ".jpg", "image/png": ".png",
                       "image/webp": ".webp", "image/gif": ".gif", "audio/mpeg": ".mp3",
                       "application/pdf": ".pdf"}.get(ctype, "")
                out = job.dir / f"{name}{ext}"
            done = 0
            start = time.time()
            with open(out, "wb") as fh:
                for chunk in resp.iter_bytes(1024 * 256):
                    fh.write(chunk)
                    done += len(chunk)
                    if done > MAX_BYTES:
                        raise RuntimeError("That file is bigger than this server allows.")
                    if total and track:
                        job.progress = min(99.0, done * 100 / total)
                    elapsed = max(time.time() - start, 0.1)
                    job.speed = f"{done / elapsed / 1024 / 1024:.1f}MiB/s"
