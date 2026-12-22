"""Look up and download every link in tests/links.txt, and report results.

Run: python -m tests.smoke            (from the repo root)
On GitHub Actions each result is also printed as an annotation.
"""

import os
import sys
import time
from pathlib import Path

from app import jobs
from app.extract import get_info

GH = os.environ.get("GITHUB_ACTIONS") == "true"
links = [l.strip() for l in Path(__file__).with_name("links.txt").read_text().splitlines()
         if l.strip() and not l.startswith("#")]


def pick(info):
    opts = info["options"]
    for want in ("ytdlp:h360", "ytdlp:h480", "ytdlp:h720"):
        for o in opts:
            if o["id"] == want:
                return o
    return opts[0] if opts else None


rows = []
for url in links:
    t0 = time.time()
    try:
        info = get_info(url)
        if info["kind"] == "list":
            info = get_info(info["entries"][0]["url"])
        opt = pick(info)
        if not opt:
            raise RuntimeError(f"{info['engine']} {info['kind']} gave no options")
        job = jobs.create_job(info["url"], opt["id"], opt.get("media_url"))
        while job.status not in ("done", "error") and time.time() - t0 < 240:
            time.sleep(1)
        if job.status == "done":
            size = job.file_path.stat().st_size
            ok, detail = True, f"{info['engine']} {opt['id']} -> {job.file_name} ({size // 1024} KB)"
        else:
            ok, detail = False, f"{info['engine']} {opt['id']} download failed: {job.error or job.status}"
    except Exception as exc:  # noqa: BLE001
        ok, detail = False, f"lookup failed: {exc}"
    if not ok and ("twitter.com" in url or "x.com" in url):
        try:
            from app.extract import _tweet_info
            r = _tweet_info(url)
            detail += f" [fxtwitter: {'ok ' + str(len(r['options'])) if r else 'no media'}]"
        except Exception as e:  # noqa: BLE001
            detail += f" [fxtwitter error: {e}]"
    secs = time.time() - t0
    rows.append((ok, url, detail))
    line = f"{'PASS' if ok else 'FAIL'} {url} | {detail} | {secs:.0f}s"
    print(line, flush=True)

# Instagram's lighter embed page, used when the post page turns the server away.
try:
    from app.extract import _instagram_info
    r = _instagram_info("https://www.instagram.com/reel/Chunk8-jurw/")
    ok = bool(r and r["options"])
    rows.append((ok, "instagram embed fallback", f"{len(r['options']) if r else 0} video(s) found"))
    print(f"{'PASS' if ok else 'FAIL'} instagram embed fallback", flush=True)
    if GH:
        from app.extract import http_client
        with http_client() as c:
            resp = c.get("https://www.instagram.com/p/Chunk8-jurw/embed/captioned/")
        t = resp.text
        diag = (f"status {resp.status_code}, {len(t)} chars, video_url:{t.count('video_url')}, "
                f"mp4:{t.count('.mp4')}, login:{t.count('login')}, EmbeddedMedia:{t.count('EmbeddedMedia')}, "
                f"contextJSON:{t.count('contextJSON')}, gql_data:{t.count('gql_data')}")
        i = t.find("video_url"); snip = t[max(0, i - 80):i + 160] if i >= 0 else ""
        snip = snip.replace("\n", " ").replace("::", ":")
        print(f"::notice title=IG-EMBED {'PASS' if ok else 'FAIL'}::{len(r['options']) if r else 0} video(s) found; {diag}; snip={snip}", flush=True)
except Exception as exc:  # noqa: BLE001
    rows.append((False, "instagram embed fallback", f"error: {exc}"))

passed = sum(r[0] for r in rows)
print(f"\n{passed}/{len(rows)} links worked")
if GH:
    # GitHub shows only 10 annotations per step, so put every result in one.
    body = "%0A".join(
        f"{'PASS' if ok else 'FAIL'} {url} | {d.replace(chr(10), ' ')[:250]}" for ok, url, d in rows
    )
    print(f"::notice title=SUMMARY {passed}/{len(rows)} links worked::{body}")
sys.exit(0)
