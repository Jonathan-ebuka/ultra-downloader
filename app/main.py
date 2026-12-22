from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import jobs
from .extract import NothingFound, get_info, http_client
from .safety import BlockedURL, check_public_url

STATIC = Path(__file__).resolve().parent.parent / "static"

app = FastAPI(title="Ultra Downloader")
app.mount("/static", StaticFiles(directory=STATIC), name="static")


class InfoRequest(BaseModel):
    url: str


class JobRequest(BaseModel):
    url: str
    option: str
    media_url: str | None = None
    media_urls: list[str] | None = None


@app.get("/", response_class=HTMLResponse)
def index():
    return (STATIC / "index.html").read_text()


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.post("/api/info")
async def info(req: InfoRequest):
    try:
        return await run_in_threadpool(get_info, req.url)
    except BlockedURL as exc:
        raise HTTPException(400, str(exc))
    except NothingFound as exc:
        raise HTTPException(422, str(exc))


@app.post("/api/jobs")
def start_job(req: JobRequest):
    try:
        job = jobs.create_job(req.url, req.option, req.media_url, req.media_urls)
    except BlockedURL as exc:
        raise HTTPException(400, str(exc))
    return job.public()


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = jobs.get_job(job_id)
    if not job:
        raise HTTPException(404, "That download has expired.")
    return job.public()


@app.get("/api/jobs/{job_id}/file")
def job_file(job_id: str):
    job = jobs.get_job(job_id)
    if not job or job.status != "done" or not job.file_path:
        raise HTTPException(404, "That file isn't ready.")
    name = job.file_name or job.file_path.name
    ascii_name = name.encode("ascii", "ignore").decode() or "download"
    ascii_name = ascii_name.replace('"', "")
    headers = {
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"
    }
    return FileResponse(job.file_path, headers=headers)


@app.get("/api/jobs/{job_id}/files/{index}")
def job_part(job_id: str, index: int):
    """One file of a multi-item download, so the phone can share them all to Photos."""
    job = jobs.get_job(job_id)
    if not job or job.status != "done" or not (0 <= index < len(job.files)):
        raise HTTPException(404, "That file isn't ready.")
    path = job.files[index]
    return FileResponse(path, headers={"Content-Disposition": f"inline; filename*=UTF-8''{quote(path.name)}"})


@app.get("/api/thumb")
def thumb(u: str = Query(...)):
    """Fetch a preview image server-side, since many CDNs block hotlinking."""
    try:
        check_public_url(u)
        with http_client(timeout=15) as client:
            resp = client.get(u)
    except (BlockedURL, httpx.HTTPError):
        raise HTTPException(404)
    ctype = resp.headers.get("content-type", "")
    if resp.status_code >= 400 or not ctype.startswith("image/") or len(resp.content) > 8_000_000:
        raise HTTPException(404)
    return Response(resp.content, media_type=ctype, headers={"Cache-Control": "public, max-age=86400"})
