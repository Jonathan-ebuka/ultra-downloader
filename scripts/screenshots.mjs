// Takes iPhone screenshots of the page with sample data, no real downloads.
// Run: npx playwright install --with-deps webkit && node scripts/screenshots.mjs http://127.0.0.1:8000
import { webkit, devices } from "playwright";
import { mkdirSync } from "node:fs";

const base = process.argv[2] || "http://127.0.0.1:8000";
const outDir = "docs/screenshots";
mkdirSync(outDir, { recursive: true });

// An original sample picture so the screenshots have something to show.
const art = `<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" viewBox="0 0 1280 720">
<defs><linearGradient id="s" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ff7a59"/><stop offset=".55" stop-color="#ffb36b"/><stop offset="1" stop-color="#6b4fd8"/></linearGradient></defs>
<rect width="1280" height="720" fill="url(#s)"/><circle cx="880" cy="300" r="110" fill="#ffe7a3"/>
<path d="M0 520 260 330 430 460 640 280 900 500 1080 380 1280 520V720H0Z" fill="#3b2a7a"/>
<path d="M0 600 300 470 520 590 760 450 1000 610 1280 500V720H0Z" fill="#241a4f"/></svg>`;

const info = {
  url: "https://www.pinterest.com/pin/664281013778109217/",
  engine: "yt-dlp", kind: "single", source: "pinterest.com",
  title: "Golden hour over the hills, a calm 30 second timelapse",
  uploader: "studio.lagos", duration: 31, thumbnail: "https://example.com/t.jpg",
  options: [
    { id: "ytdlp:best", label: "Best quality MP4 (1080p)", kind: "video", note: "Plays on iPhone" },
    { id: "ytdlp:h720", label: "720p MP4", kind: "video" },
    { id: "ytdlp:h480", label: "480p MP4", kind: "video" },
    { id: "ytdlp:mp3", label: "Audio only (MP3)", kind: "audio" },
  ],
  entries: [],
};

const gallery = {
  url: "https://www.pinterest.com/user/board/", engine: "gallery-dl", kind: "single", source: "pinterest.com",
  title: "Warm light, a board of 12 photos", uploader: "studio.lagos", thumbnail: "https://example.com/1.jpg",
  options: [{ id: "gdl:all", label: "All 12 items (ZIP)", kind: "file" },
    ...[1, 2, 3, 4].map((i) => ({ id: "gdl:" + i, label: `Item ${i} (jpg)`, kind: "image", preview: `https://example.com/${i}.jpg` }))],
  entries: [],
};
const tweet = {
  url: "https://x.com/someone/status/1", engine: "fxtwitter", kind: "single", source: "x.com",
  title: "Four photos from the weekend market", uploader: "@someone", thumbnail: "https://example.com/1.jpg",
  options: [{ id: "multi:all", label: "All 4 photos", kind: "image", media_urls: ["https://example.com/1.jpg"] },
    ...[1, 2, 3, 4].map((i) => ({ id: "page:" + (i - 1), label: `Photo ${i}`, kind: "image", media_url: `https://example.com/${i}.jpg`, preview: `https://example.com/${i}.jpg` }))],
  entries: [],
};
let current = info;
let jobState = { id: "demo", status: "downloading", progress: 64, speed: "4.2MiB/s", eta: 6 };

async function shoot(scheme, name, steps, saved = null, share = false, hist = null) {
  const ctx = await webkit.launch().then((b) => b.newContext({ ...devices["iPhone 15 Pro"], deviceScaleFactor: 2, colorScheme: scheme }));
  if (saved) await ctx.addInitScript((v) => localStorage.setItem("ud.settings", v), JSON.stringify(saved));
  if (hist) await ctx.addInitScript((v) => localStorage.setItem("ud.history", v), JSON.stringify(hist));
  if (share) await ctx.addInitScript(() => { navigator.canShare = () => true; navigator.share = async () => {}; });
  const page = await ctx.newPage();
  await page.route("**/api/jobs/demo/files/**", (r) => r.fulfill({ body: art, contentType: "image/svg+xml" }));
  await page.route("**/api/info", (r) => r.fulfill({ json: current }));
  await page.route("**/api/thumb**", (r) => r.fulfill({ body: art, contentType: "image/svg+xml" }));
  await page.route("**/api/jobs", (r) => r.fulfill({ json: { id: "demo", status: "queued", progress: 0 } }));
  await page.route("**/api/jobs/demo", (r) => r.fulfill({ json: jobState }));
  await page.goto(base + "/");
  await steps(page);
  await page.waitForTimeout(900);
  await page.screenshot({ path: `${outDir}/${name}.png` });
  await ctx.browser().close();
  console.log("saved", name);
}

const find = async (p) => { await p.fill("#url", info.url); await p.click("#go"); await p.waitForSelector(".media"); };

const toFolder = async (p) => { await find(p); await p.locator(".folder").scrollIntoViewIfNeeded(); await p.evaluate(() => window.scrollBy(0, 140)); await p.waitForTimeout(900); };
await shoot("light", "12-gallery-light", async (p) => { current = gallery; await toFolder(p); current = info; });
await shoot("dark", "13-gallery-dark", async (p) => { current = gallery; await toFolder(p); current = info; });
await shoot("light", "14-x-photos-light", async (p) => { current = tweet; await toFolder(p); current = info; });
await shoot("light", "15-save-to-photos-light", async (p) => {
  current = tweet;
  jobState = { id: "demo", status: "done", progress: 100, file_name: "download.zip", size: 900000,
    files: [1, 2, 3, 4].map((i) => ({ name: `0${i}-photo.jpg`, size: 220000 })) };
  await find(p); await p.click("[data-opt='0']"); await p.waitForTimeout(2200); current = info;
}, null, true);
await shoot("dark", "16-save-to-photos-dark", async (p) => {
  current = tweet;
  jobState = { id: "demo", status: "done", progress: 100, file_name: "download.zip", size: 900000,
    files: [1, 2, 3, 4].map((i) => ({ name: `0${i}-photo.jpg`, size: 220000 })) };
  await find(p); await p.click("[data-opt='0']"); await p.waitForTimeout(2200); current = info;
}, null, true);
await shoot("light", "1-home-light", async () => {});
await shoot("light", "2-result-light", find);
await shoot("dark", "3-result-dark", find);
await shoot("light", "4-downloading-light", async (p) => {
  jobState = { id: "demo", status: "downloading", progress: 64, speed: "4.2MiB/s", eta: 6 };
  await find(p); await p.click("[data-opt='0']"); await p.waitForTimeout(1500);
});
await shoot("dark", "5-ready-dark", async (p) => {
  jobState = { id: "demo", status: "done", progress: 100, file_name: "Golden hour over the hills.mp4", size: 18874368 };
  await find(p); await p.click("[data-opt='0']"); await p.waitForTimeout(1500);
});
await shoot("dark", "6-home-dark", async () => {});
const now = Date.now();
const hist = [
  { id: "demo", url: info.url, title: info.title, thumb: "https://example.com/t.jpg", label: "720p MP4", kind: "video", at: now - 4 * 60000 },
  { id: "old1", url: "https://x.com/someone/status/1", title: "Four photos from the weekend market", thumb: "https://example.com/1.jpg", label: "All 4 photos", kind: "image", at: now - 3 * 3600000 },
  { id: "old2", url: "https://soundcloud.com/a/b", title: "Morning set, live from the rooftop", thumb: null, label: "Audio only (MP3)", kind: "audio", at: now - 26 * 3600000 },
];
await shoot("light", "17-history-light", async (p) => { await p.click(".tab[data-tab=history]"); }, null, false, hist);
await shoot("dark", "18-history-dark", async (p) => { await p.click(".tab[data-tab=history]"); }, null, false, hist);
await shoot("dark", "19-pill-while-downloading-dark", async (p) => {
  jobState = { id: "demo", status: "downloading", progress: 64, speed: "4.2MiB/s", eta: 6 };
  await find(p); await p.click("[data-opt='0']"); await p.waitForTimeout(1200); await p.click("#closeSheet"); await p.waitForTimeout(1500);
});
await shoot("light", "20-pill-ready-light", async (p) => {
  jobState = { id: "demo", status: "downloading", progress: 90, speed: "4.2MiB/s", eta: 1 };
  await find(p); await p.click("[data-opt='0']"); await p.waitForTimeout(1200); await p.click("#closeSheet");
  jobState = { id: "demo", status: "done", progress: 100, file_name: "Golden hour.mp4", size: 18874368, files: [{ name: "Golden hour.mp4", size: 18874368 }] };
  await p.waitForTimeout(1800);
});
await shoot("light", "7-settings-light", async (p) => { await p.click(".tab[data-tab=settings]"); await p.waitForTimeout(700); },
  { auto: true, save: true, kind: "video", quality: "720", gallery: "all" });
await shoot("dark", "8-settings-dark", async (p) => { await p.click(".tab[data-tab=settings]"); await p.waitForTimeout(700); },
  { auto: true, save: true, kind: "video", quality: "720", gallery: "all" });
await shoot("light", "11-share-steps-light", async (p) => {
  await p.click(".tab[data-tab=settings]"); await p.waitForTimeout(500);
  const d = p.locator("#settings details summary"); await d.click(); await d.scrollIntoViewIfNeeded();
  await p.locator("#shortcutUrl").scrollIntoViewIfNeeded();
}, { auto: true, save: true, kind: "video", quality: "720", gallery: "all" });
await shoot("light", "9-auto-on-light", async () => {}, { auto: true, save: true, kind: "video", quality: "720", gallery: "all" });
await shoot("light", "10-shared-link-autostart", async (p) => {
  jobState = { id: "demo", status: "downloading", progress: 38, speed: "3.1MiB/s", eta: 9 };
  await p.goto(base + "/?url=" + encodeURIComponent(info.url)); await p.waitForSelector(".media"); await p.waitForTimeout(1500);
}, { auto: true, save: true, kind: "video", quality: "720", gallery: "all" });
