"""Work out what can be downloaded from a link.

The lookup tries several engines in order, so that almost any public link
gives something back:

1. yt-dlp       - 1,800+ video and audio sites (YouTube, TikTok, Instagram,
                  Pinterest, X, Facebook, Reddit, Vimeo, SoundCloud, ...)
2. gallery-dl   - image and gallery sites (Pinterest boards and image pins,
                  Instagram photo posts, Imgur, DeviantArt, Tumblr, ...)
3. direct file  - a link that already points at a file (mp4, jpg, pdf, zip)
4. page scan    - any other web page: its og:video / og:image tags and
                  <video>/<source> elements
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
import yt_dlp

from .safety import BlockedURL, check_public_url

BROWSER_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)

OUTBOUND_PROXY = os.environ.get("OUTBOUND_PROXY") or None
MAX_ENTRIES = 50
VIDEO_HEIGHTS = [2160, 1440, 1080, 720, 480, 360]
IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "avif", "heic", "bmp"}


class NothingFound(Exception):
    pass


def _site_name(url: str) -> str:
    host = urlparse(url).hostname or ""
    return host.removeprefix("www.").removeprefix("m.")


def _quiet_logger():
    class _L:
        def debug(self, msg):
            pass

        def info(self, msg):
            pass

        def warning(self, msg):
            pass

        def error(self, msg):
            pass

    return _L()


# --------------------------------------------------------------------------
# 1. yt-dlp
# --------------------------------------------------------------------------

def _ytdlp_info(url: str) -> dict[str, Any] | None:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist",
        "noplaylist": False,
        "logger": _quiet_logger(),
        "socket_timeout": 20,
    }
    if OUTBOUND_PROXY:
        opts["proxy"] = OUTBOUND_PROXY
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        msg = str(exc)
        if "Unsupported URL" in msg or "No video formats found" in msg:
            return None
        if "DRM" in msg:
            raise NothingFound(_friendly_ytdlp_error(msg)) from exc
        # Keep the reason, but let the other engines have a go first.
        return {"_error": _friendly_ytdlp_error(msg)}
    except Exception:  # noqa: BLE001 - an extractor bug shouldn't stop the fallbacks
        return None
    if not info:
        return None

    if info.get("_type") in ("playlist", "multi_video"):
        entries = []
        for e in (info.get("entries") or [])[:MAX_ENTRIES]:
            if not e:
                continue
            entry_url = e.get("webpage_url") or e.get("url")
            if not entry_url:
                continue
            entries.append(
                {
                    "title": e.get("title") or entry_url,
                    "url": entry_url,
                    "thumbnail": _pick_thumb(e),
                    "duration": e.get("duration"),
                }
            )
        if not entries:
            return None
        return {
            "engine": "yt-dlp",
            "kind": "list",
            "title": info.get("title") or "Playlist",
            "thumbnail": _pick_thumb(info) or entries[0].get("thumbnail"),
            "uploader": info.get("uploader") or info.get("channel"),
            "entries": entries,
            "options": [],
        }

    formats = info.get("formats") or []
    if not formats and info.get("url"):
        formats = [info]
    if not formats:
        return None

    heights = sorted(
        {f.get("height") for f in formats if f.get("height") and f.get("vcodec") not in (None, "none")},
        reverse=True,
    )
    has_video = bool(heights) or any(f.get("vcodec") not in (None, "none") for f in formats)
    has_audio = any(f.get("acodec") not in (None, "none") for f in formats)
    only_images = formats and all((f.get("ext") or "").lower() in IMAGE_EXTS for f in formats)

    options: list[dict[str, Any]] = []
    if only_images:
        options.append({"id": "ytdlp:best", "label": "Image (original)", "kind": "image"})
    elif has_video:
        top = heights[0] if heights else None
        options.append(
            {
                "id": "ytdlp:best",
                "label": f"Best quality MP4{f' ({top}p)' if top else ''}",
                "kind": "video",
                "note": "Plays on iPhone",
            }
        )
        for h in VIDEO_HEIGHTS:
            if top and h < top and h in heights:
                options.append({"id": f"ytdlp:h{h}", "label": f"{h}p MP4", "kind": "video"})
        if has_audio or info.get("acodec") not in (None, "none"):
            options.append({"id": "ytdlp:mp3", "label": "Audio only (MP3)", "kind": "audio"})
    elif has_audio:
        options.append({"id": "ytdlp:mp3", "label": "Audio (MP3)", "kind": "audio"})
        options.append({"id": "ytdlp:audio", "label": "Audio (original format)", "kind": "audio"})
    else:
        options.append({"id": "ytdlp:best", "label": "Download", "kind": "file"})

    if info.get("extractor_key") == "Generic" and not has_video and not has_audio:
        return None

    return {
        "engine": "yt-dlp",
        "kind": "single",
        "title": info.get("title") or info.get("id") or "Untitled",
        "thumbnail": _pick_thumb(info),
        "uploader": info.get("uploader") or info.get("channel") or info.get("creator"),
        "duration": info.get("duration"),
        "site": info.get("extractor_key"),
        "options": options,
        "entries": [],
    }


def _pick_thumb(info: dict[str, Any]) -> str | None:
    if info.get("thumbnail"):
        return info["thumbnail"]
    thumbs = info.get("thumbnails") or []
    if thumbs:
        return thumbs[-1].get("url")
    return None


def _friendly_ytdlp_error(msg: str) -> str:
    msg = msg.replace("ERROR: ", "")
    low = msg.lower()
    if "not a bot" in low or "ip address is blocked" in low or "blocked from accessing" in low:
        return "This site is blocking the server's network right now. Try again later, or set OUTBOUND_PROXY."
    if "impersonat" in low:
        return "This site needs browser impersonation, which isn't installed on the server."
    if "drm" in low:
        return "This video is protected by DRM, so it can't be downloaded."
    if "sign in" in low or "login" in low or "logged-in" in low or "cookies" in low:
        return "This site only shows this to signed-in accounts, so it can't be downloaded here."
    if "private" in low:
        return "This post is private."
    if "not available" in low or "unavailable" in low:
        return "This video isn't available (it may be removed or blocked in this region)."
    # Trim the leading "[extractor] id: " part yt-dlp adds.
    if "] " in msg and msg.startswith("["):
        msg = msg.split("] ", 1)[1]
    return msg[:300]


# --------------------------------------------------------------------------
# 2. gallery-dl
# --------------------------------------------------------------------------

def _gallerydl_info(url: str) -> dict[str, Any] | None:
    try:
        proc = subprocess.run(
            ["gallery-dl", "--simulate", "-j", "--range", f"1-{MAX_ENTRIES}"]
            + (["--proxy", OUTBOUND_PROXY] if OUTBOUND_PROXY else [])
            + [url],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None
    try:
        messages = json.loads(proc.stdout or "[]")
    except json.JSONDecodeError:
        return None

    files: list[dict[str, Any]] = []
    title = None
    uploader = None
    for m in messages:
        if not isinstance(m, list) or not m:
            continue
        kind = m[0]
        if kind == 2 and len(m) > 1 and isinstance(m[1], dict):
            title = title or m[1].get("title") or m[1].get("description")
        if kind == 3 and len(m) > 2:
            file_url, meta = m[1], m[2] if isinstance(m[2], dict) else {}
            if not isinstance(file_url, str) or not file_url.startswith("http"):
                continue
            ext = (meta.get("extension") or "").lower()
            files.append({"url": file_url, "ext": ext})
            title = title or meta.get("title") or meta.get("description") or meta.get("content")
            uploader = uploader or _gdl_user(meta)
    if not files:
        return None

    first = files[0]
    is_image = first["ext"] in IMAGE_EXTS
    options = []
    if len(files) == 1:
        options.append(
            {
                "id": "gdl:1",
                "label": "Image (original)" if is_image else f"Download ({first['ext'] or 'file'})",
                "kind": "image" if is_image else "video" if first["ext"] in ("mp4", "mov", "webm") else "file",
            }
        )
    else:
        for i, f in enumerate(files, 1):
            options.append(
                {
                    "id": f"gdl:{i}",
                    "label": f"Item {i} ({f['ext'] or 'file'})",
                    "kind": "image" if f["ext"] in IMAGE_EXTS else "file",
                    "preview": f["url"] if f["ext"] in IMAGE_EXTS else None,
                }
            )
        options.insert(0, {"id": "gdl:all", "label": f"All {len(files)} items (ZIP)", "kind": "file"})

    if isinstance(title, str):
        title = " ".join(title.split())[:140]
    return {
        "engine": "gallery-dl",
        "kind": "single",
        "title": title or _site_name(url),
        "thumbnail": first["url"] if is_image else None,
        "uploader": uploader,
        "options": options,
        "entries": [],
    }


def _gdl_user(meta: dict[str, Any]) -> str | None:
    for key in ("username", "uploader", "author", "user", "owner"):
        v = meta.get(key)
        if isinstance(v, str):
            return v
        if isinstance(v, dict):
            for k in ("username", "name", "full_name"):
                if isinstance(v.get(k), str):
                    return v[k]
    return None


# --------------------------------------------------------------------------
# 3 + 4. direct file / page scan
# --------------------------------------------------------------------------

class _MediaTagParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta: dict[str, str] = {}
        self.media: list[str] = []
        self.title: str | None = None
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            if key and a.get("content") and key not in self.meta:
                self.meta[key] = a["content"]
        elif tag in ("video", "audio", "source") and a.get("src"):
            self.media.append(a["src"])
        elif tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title and not self.title and data.strip():
            self.title = data.strip()


def _check_redirect(request: httpx.Request):
    check_public_url(str(request.url))


def http_client(timeout: float = 20.0) -> httpx.Client:
    return httpx.Client(
        follow_redirects=True,
        timeout=timeout,
        headers={"User-Agent": BROWSER_UA},
        event_hooks={"request": [_check_redirect]},
        max_redirects=8,
    )


def _guess_kind(content_type: str, url: str) -> str:
    ct = content_type.lower()
    ext = urlparse(url).path.rsplit(".", 1)[-1].lower() if "." in urlparse(url).path else ""
    if ct.startswith("video/") or ext in ("mp4", "mov", "webm", "mkv", "m4v"):
        return "video"
    if ct.startswith("audio/") or ext in ("mp3", "m4a", "wav", "flac", "ogg", "aac"):
        return "audio"
    if ct.startswith("image/") or ext in IMAGE_EXTS:
        return "image"
    return "file"


def _direct_or_page(url: str) -> dict[str, Any] | None:
    with http_client() as client:
        with client.stream("GET", url) as resp:
            if resp.status_code >= 400:
                return None
            ctype = resp.headers.get("content-type", "").split(";")[0].strip()
            final_url = str(resp.url)
            if ctype and "html" not in ctype and "xml" not in ctype:
                size = resp.headers.get("content-length")
                kind = _guess_kind(ctype, final_url)
                name = urlparse(final_url).path.rsplit("/", 1)[-1] or "file"
                return {
                    "engine": "direct",
                    "kind": "single",
                    "title": name,
                    "thumbnail": final_url if kind == "image" else None,
                    "size": int(size) if size and size.isdigit() else None,
                    "options": [{"id": "direct:0", "label": f"Download {ctype or 'file'}", "kind": kind}],
                    "entries": [],
                }
            # It's a page: read up to 2 MB of HTML and look for media tags.
            body = b""
            for chunk in resp.iter_bytes():
                body += chunk
                if len(body) > 2_000_000:
                    break
    parser = _MediaTagParser()
    try:
        parser.feed(body.decode("utf-8", errors="replace"))
    except Exception:
        pass
    found: list[tuple[str, str]] = []
    for key in ("og:video:secure_url", "og:video:url", "og:video", "twitter:player:stream"):
        if parser.meta.get(key):
            found.append(("video", parser.meta[key]))
    for src in parser.media:
        found.append(("video", src))
    for key in ("og:image:secure_url", "og:image", "twitter:image", "twitter:image:src"):
        if parser.meta.get(key):
            found.append(("image", parser.meta[key]))

    seen = set()
    options = []
    for kind, src in found:
        full = urljoin(final_url, src)
        if not full.startswith("http") or full in seen:
            continue
        seen.add(full)
        options.append(
            {
                "id": f"page:{len(options)}",
                "label": f"{'Video' if kind == 'video' else 'Image'} found on page",
                "kind": kind,
                "media_url": full,
            }
        )
    if not options:
        return None
    imgs = [o for o in options[:10] if o["kind"] == "image"]
    if len(imgs) > 1:
        options.insert(0, {"id": "multi:all", "label": f"All {len(imgs)} images", "kind": "image",
                           "media_urls": [o["media_url"] for o in imgs]})
    title = parser.meta.get("og:title") or parser.title or _site_name(url)
    thumb = next((o["media_url"] for o in options if o["kind"] == "image"), None)
    return {
        "page_type": (parser.meta.get("og:type") or "").lower(),
        "engine": "page",
        "kind": "single",
        "title": title[:140],
        "thumbnail": thumb,
        "options": options[:10],
        "entries": [],
    }


# --------------------------------------------------------------------------

_TWEET_RE = re.compile(r"^https?://(?:www\.|mobile\.)?(?:twitter|x)\.com/[^/]+/status/(\d+)", re.I)


def _tweet_info(url: str) -> dict[str, Any] | None:
    """X/Twitter often refuses servers, so ask the public FixTweet API instead."""
    m = _TWEET_RE.match(url)
    if not m:
        return None
    with http_client() as client:
        resp = client.get(f"https://api.fxtwitter.com/status/{m.group(1)}")
    if resp.status_code != 200:
        return None
    tweet = (resp.json() or {}).get("tweet") or {}
    media = (tweet.get("media") or {}).get("all") or []
    options = []
    for item in media:
        src = item.get("url")
        if not src:
            continue
        kind = "image" if item.get("type") == "photo" else "video"
        if kind == "image" and "name=" not in src:
            src += ("&" if "?" in src else "?") + "name=orig"
        options.append({
            "id": f"page:{len(options)}",
            "label": f"{'Photo' if kind == 'image' else 'Video'} {len(options) + 1}",
            "kind": kind,
            "media_url": src,
            "preview": item.get("thumbnail_url") or (src if kind == "image" else None),
        })
    if not options:
        return None
    if len(options) > 1:
        kinds = {o["kind"] for o in options}
        noun = "photos" if kinds == {"image"} else "videos" if kinds == {"video"} else "items"
        options.insert(0, {"id": "multi:all", "label": f"All {len(options)} {noun}", "kind": "image" if noun == "photos" else "file",
                           "media_urls": [o["media_url"] for o in options], "preview": None})
    author = (tweet.get("author") or {}).get("screen_name")
    text = " ".join((tweet.get("text") or "").split())[:140]
    return {
        "engine": "fxtwitter",
        "kind": "single",
        "title": text or f"Post by @{author}",
        "thumbnail": options[0].get("preview"),
        "uploader": f"@{author}" if author else None,
        "options": options,
        "entries": [],
    }


_IG_RE = re.compile(r"^https?://(?:www\.|m\.)?instagram\.com/(?:[^/]+/)?(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", re.I)
# Links whose page is about a video, so a picture alone means the video was missed.
_VIDEO_PATH_RE = re.compile(r"/(reel|reels|tv|video|videos|watch|shorts|clip|clips)(/|\?|$)", re.I)


def _unescape_json_str(v: str) -> str:
    try:
        return json.loads(f'"{v}"')
    except ValueError:
        return v.replace("\\/", "/")


def _instagram_info(url: str) -> dict[str, Any] | None:
    """Instagram often turns servers away from the post itself; its embed page
    is lighter and still carries the video address for many public posts."""
    m = _IG_RE.match(url)
    if not m:
        return None
    code = m.group(1)
    with http_client() as client:
        resp = client.get(f"https://www.instagram.com/p/{code}/embed/captioned/")
    if resp.status_code != 200:
        return None
    html = resp.text
    # The page carries the post as JSON, sometimes escaped once more inside a string.
    for text in (html, html.replace('\\"', '"')):
        videos = re.findall(r'"video_url"\s*:\s*"([^"]+)"', text)
        if videos:
            break
    videos = [_unescape_json_str(v) for v in videos]
    videos = list(dict.fromkeys(v for v in videos if v.startswith("http")))
    if not videos:
        return None
    thumb = None
    tm = re.search(r'"display_url"\s*:\s*"([^"]+)"', html.replace('\\"', '"'))
    if tm:
        thumb = _unescape_json_str(tm.group(1))
    title = None
    cm = re.search(r'<div class="Caption"[^>]*>(.*?)</div>', html, re.S)
    if cm:
        title = " ".join(re.sub(r"<[^>]+>", " ", cm.group(1)).split())[:140] or None
    options = [{"id": f"page:{i}", "label": "Video (MP4)" if len(videos) == 1 else f"Video {i + 1} (MP4)",
                "kind": "video", "media_url": v, "note": "Plays on iPhone"} for i, v in enumerate(videos)]
    if len(options) > 1:
        options.insert(0, {"id": "multi:all", "label": f"All {len(options)} videos", "kind": "video",
                           "media_urls": videos})
    return {"engine": "instagram-embed", "kind": "single", "title": title or "Instagram video",
            "thumbnail": thumb, "options": options, "entries": []}


def get_info(url: str) -> dict[str, Any]:
    url = check_public_url(url)
    soft_error = None

    result = _ytdlp_info(url)
    if result and "_error" in result:
        soft_error = result["_error"]
        result = None
    if not result:
        try:
            result = _instagram_info(url)
        except (httpx.HTTPError, ValueError):
            result = None
    if not result:
        try:
            result = _tweet_info(url)
        except (httpx.HTTPError, ValueError):
            result = None
    if not result:
        result = _gallerydl_info(url)
    if not result:
        try:
            result = _direct_or_page(url)
        except BlockedURL:
            raise
        except httpx.HTTPError:
            result = None
    if result and result.get("kind") == "single" and not result.get("options"):
        result = None
    if result and result.get("kind") == "list" and not result.get("entries"):
        result = None
    if not result:
        raise NothingFound(
            soft_error
            or "I couldn't find anything to download on that link. It may need a sign-in, be private, or hold no media."
        )
    # Say plainly when a video link only gave us a picture, instead of quietly offering it.
    kinds = {o.get("kind") for o in result.get("options") or []}
    expects_video = bool(_VIDEO_PATH_RE.search(urlparse(url).path)) or result.get("page_type", "").startswith("video")
    if result.get("engine") == "page" and expects_video and "video" not in kinds:
        site = _site_name(url).split(".")[0].capitalize() or "This site"
        result["warning"] = (f"{site} didn't let this server get the video, so only its cover picture is here. "
                             "Try again in a few minutes; if it keeps happening, the site is blocking this server.")
    result.pop("page_type", None)
    result["url"] = url
    result["source"] = _site_name(url)
    return result
