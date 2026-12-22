# ultra-downloader

Paste a link from almost any site and save the video, audio or image to your phone.

It tries four engines in turn, so most public links give something back:

| Step | Engine | Covers |
|---|---|---|
| 1 | [yt-dlp](https://github.com/yt-dlp/yt-dlp) | 1,800+ video/audio sites: YouTube, TikTok, Instagram, Pinterest, X, Facebook, Reddit, Vimeo, Dailymotion, SoundCloud, Bandcamp, Twitch clips, Bilibili, Rumble, Bluesky and more |
| 2 | [gallery-dl](https://github.com/mikf/gallery-dl) | Image and gallery sites: Pinterest image pins and boards, Instagram photo posts, Imgur, Tumblr, DeviantArt, ArtStation and more |
| 3 | Direct file | Links that already point at a file (`.mp4`, `.jpg`, `.pdf`, `.zip`, ...) |
| 4 | Page scan | Any other page: its `og:video` / `og:image` tags and `<video>` elements |

Video comes out as H.264 MP4 where the site offers it, so it plays in the iPhone Photos app.
Audio can be saved as MP3. Playlists and boards list their items so you can pick one.

## What won't work

- Private posts, or anything that needs you signed in (the server holds no accounts or cookies).
- Paid or members-only content, and DRM-protected streams (Netflix, Spotify, Apple Music, Disney+ and similar).
- Live streams that are still running.
- Some sites block cloud servers. YouTube in particular may ask a cloud server to "sign in to confirm you're not a bot".

## Run it

```bash
pip install -r requirements.txt     # also needs ffmpeg, and deno for YouTube
uvicorn app.main:app --reload
```

Or with Docker:

```bash
docker build -t ultra-downloader . && docker run -p 8000:8000 ultra-downloader
```

### Free hosting

This needs a server that can run ffmpeg and long downloads, so Vercel's serverless functions don't fit.
`render.yaml` sets it up as a free Docker web service on [Render](https://render.com) (New → Blueprint → this repo).
Any host that runs a Dockerfile works the same way (Koyeb, Fly.io, Hugging Face Spaces, a VPS).

Sites change often, so redeploy now and then to pick up the newest yt-dlp and gallery-dl.

### Settings (env vars)

| Name | Default | |
|---|---|---|
| `MAX_FILE_MB` | 1500 | Largest file the server will fetch |
| `MAX_PARALLEL_DOWNLOADS` | 3 | Downloads running at once |
| `JOB_TTL_SECONDS` | 3600 | How long finished files are kept |
| `OUTBOUND_PROXY` | (none) | Optional proxy URL for sites that block cloud servers |

## Tests

`python -m tests.smoke` looks up and downloads every link in `tests/links.txt`.
The same test runs on GitHub Actions on each push.

## API

- `POST /api/info {url}` → title, thumbnail and download options
- `POST /api/jobs {url, option, media_url?}` → starts a download
- `GET /api/jobs/{id}` → progress
- `GET /api/jobs/{id}/file` → the finished file

Only public `http(s)` addresses are fetched; private network addresses are refused.
