// Annual AI report local server + exporter. No npm dependencies (Node 22+). Binds to 127.0.0.1 only.
//
//   GET  /                 the interactive report (render/story.html)
//   GET  /data/...         out/story.json, out/visuals/*   (the user's own data, local only)
//   GET  /exports/...      exported files
//   POST /api/export       {mode: "cards"|"video", state} -> {job}
//   GET  /api/job/:id      {status, progress, files, dir}
//
// Export drives a headless local Chrome over the DevTools protocol against the same page in export mode,
// so the images and the video look exactly like what the user just clicked through.
import { spawn } from "node:child_process";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

export const HERE = path.dirname(fileURLToPath(import.meta.url));
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".mjs": "text/javascript", ".json": "application/json",
  ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".ttf": "font/ttf", ".m4a": "audio/mp4",
  ".mp3": "audio/mpeg", ".mp4": "video/mp4", ".svg": "image/svg+xml", ".zip": "application/zip" };

function safeJoin(root, rel) {
  const p = path.resolve(root, "." + path.posix.normalize("/" + decodeURIComponent(rel)));
  return p.startsWith(path.resolve(root) + path.sep) || p === path.resolve(root) ? p : null;
}

function sendFile(res, file, req) {
  if (!file || !fs.existsSync(file) || !fs.statSync(file).isFile()) { res.writeHead(404); return res.end("not found"); }
  const size = fs.statSync(file).size, type = TYPES[path.extname(file).toLowerCase()] || "application/octet-stream";
  const range = req.headers.range && /bytes=(\d*)-(\d*)/.exec(req.headers.range);
  if (range) {  // audio/video seeking
    const start = range[1] ? +range[1] : 0, end = range[2] ? +range[2] : size - 1;
    res.writeHead(206, { "content-type": type, "content-range": `bytes ${start}-${end}/${size}`, "accept-ranges": "bytes", "content-length": end - start + 1 });
    return fs.createReadStream(file, { start, end }).pipe(res);
  }
  res.writeHead(200, { "content-type": type, "content-length": size, "accept-ranges": "bytes", "cache-control": "no-store" });
  fs.createReadStream(file).pipe(res);
}

export function startServer({ outDir, port = 0 }) {
  const jobs = new Map();
  let running = null, seq = 0;
  const server = http.createServer(async (req, res) => {
    const u = new URL(req.url, "http://x");
    try {
      if (req.method === "POST" && u.pathname === "/api/export") {
        let body = "";
        for await (const c of req) body += c;
        const { mode, state } = JSON.parse(body || "{}");
        if (!["cards", "video"].includes(mode)) { res.writeHead(400); return res.end("mode must be cards or video"); }
        if (running) { res.writeHead(409); return res.end("另一个导出还在进行"); }
        const id = String(++seq), job = { status: "running", progress: 0, files: [], dir: path.join(outDir, "export") };
        jobs.set(id, job);
        running = id;
        exportReport({ outDir, mode, state, baseUrl: `http://127.0.0.1:${server.address().port}`, onProgress: p => job.progress = p })
          .then(files => { job.status = "done"; job.progress = 1; job.files = files.map(f => ({ name: path.basename(f), url: "/exports/" + path.basename(f) })); })
          .catch(e => { job.status = "error"; job.error = String(e.message || e); })
          .finally(() => { running = null; });
        res.writeHead(200, { "content-type": "application/json" });
        return res.end(JSON.stringify({ job: id }));
      }
      if (u.pathname.startsWith("/api/job/")) {
        res.writeHead(200, { "content-type": "application/json" });
        return res.end(JSON.stringify(jobs.get(u.pathname.slice(9)) || { status: "missing" }));
      }
      if (u.pathname === "/" || u.pathname === "/index.html") return sendFile(res, path.join(HERE, "story.html"), req);
      if (u.pathname.startsWith("/data/")) return sendFile(res, safeJoin(outDir, u.pathname.slice(6)), req);
      if (u.pathname.startsWith("/exports/")) return sendFile(res, safeJoin(path.join(outDir, "export"), u.pathname.slice(9)), req);
      return sendFile(res, safeJoin(HERE, u.pathname.slice(1)), req);  // story assets: assets/gen/realm/*.jpg, cover, music
    } catch (e) {
      res.writeHead(500); res.end(String(e));
    }
  });
  return new Promise(r => server.listen(port, "127.0.0.1", () => r(server)));
}

/* ---------------- headless Chrome over CDP ---------------- */
function findChrome() {
  const c = [process.env.CHROME_PATH,
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser", "C:/Program Files/Google/Chrome/Application/chrome.exe"].filter(Boolean);
  const hit = c.find(p => fs.existsSync(p));
  if (!hit) throw new Error("没有找到 Chrome / Chromium / Edge。可以设置 CHROME_PATH。");
  return hit;
}

async function launch() {
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), "ai-report-chrome-"));
  const proc = spawn(findChrome(), ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--hide-scrollbars",
    "--no-first-run", "--no-default-browser-check", "--force-color-profile=srgb", "--font-render-hinting=none", "--autoplay-policy=no-user-gesture-required",
    "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
  const wsUrl = await new Promise((resolve, reject) => {
    let buf = "";
    const timer = setTimeout(() => reject(new Error("Chrome did not start")), 20000);
    proc.stderr.on("data", d => { buf += d; const m = buf.match(/DevTools listening on (ws:\/\/\S+)/); if (m) { clearTimeout(timer); resolve(m[1]); } });
    proc.on("exit", code => reject(new Error("Chrome exited " + code)));
  });
  const ws = new WebSocket(wsUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let id = 0;
  const pending = new Map(), listeners = [];
  ws.onmessage = ev => {
    const msg = JSON.parse(ev.data);
    if (msg.id && pending.has(msg.id)) { const { resolve, reject } = pending.get(msg.id); pending.delete(msg.id); msg.error ? reject(new Error(msg.error.message)) : resolve(msg.result); }
    else if (msg.method) listeners.forEach(fn => fn(msg));
  };
  const send = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
    const mid = ++id; pending.set(mid, { resolve, reject });
    ws.send(JSON.stringify({ id: mid, method, params, ...(sessionId ? { sessionId } : {}) }));
  });
  const close = async () => {
    try { ws.close(); } catch {}
    const exited = new Promise(r => proc.once("exit", r));
    proc.kill();
    await Promise.race([exited, new Promise(r => setTimeout(r, 3000))]);
    try { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 }); } catch {}
  };
  return { send, listeners, close };
}

// width × height in CSS pixels; dsf 2 gives a 2× sharper picture (540 × 960 CSS → 1080 × 1920 pixels, the phone layout)
async function openPage(browser, pageUrl, width, height, dsf = 1) {
  const { targetId } = await browser.send("Target.createTarget", { url: "about:blank" });
  const { sessionId } = await browser.send("Target.attachToTarget", { targetId, flatten: true });
  const s = (m, p) => browser.send(m, p, sessionId);
  await s("Page.enable");
  await s("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: dsf, mobile: false });
  const loaded = new Promise(res => browser.listeners.push(m => { if (m.sessionId === sessionId && m.method === "Page.loadEventFired") res(); }));
  await s("Page.navigate", { url: pageUrl });
  await loaded;
  const evaluate = async expr => {
    const r = await s("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text);
    return r.result.value;
  };
  const shot = async (format = "png", quality, clip) => Buffer.from((await s("Page.captureScreenshot",
    { format, ...(quality ? { quality } : {}), captureBeyondViewport: false, clip: clip || { x: 0, y: 0, width, height, scale: 1 } })).data, "base64");
  return { evaluate, shot };
}

/* ---------------- export ---------------- */
export async function exportReport({ outDir, mode, state = {}, baseUrl, fps = 30, bgm, speed = 1, onProgress = () => {}, frames }) {
  const story = JSON.parse(fs.readFileSync(path.join(outDir, "story.json"), "utf8"));
  const dir = path.join(outDir, "export");
  fs.mkdirSync(dir, { recursive: true });
  const browser = await launch();
  try {
    const page = await openPage(browser, `${baseUrl}/?export=1`, 540, 960, 2);
    const info = await page.evaluate(`__load(${JSON.stringify(story)}, {base: "data/", state: ${JSON.stringify(state)}, speed: ${Number(speed) || 1}})`);
    const files = [];
    if (frames) {  // debugging: stills of the video timeline at given seconds
      for (const t of frames) {
        await page.evaluate(`__seek(${t})`);
        const f = path.join(dir, `frame-${String(t).replace(".", "_")}s.png`);
        fs.writeFileSync(f, await page.shot("png")); files.push(f);
      }
      return files;
    }
    if (mode === "cards") {
      // pages from an earlier export may have different numbers; clear them so the folder holds one report
      for (const f of fs.readdirSync(dir)) if (/^ai-(?:bti|annual-report)-(\d\d-[\w-]+|share-card)\.png$/.test(f)) fs.rmSync(path.join(dir, f));
      for (let i = 0; i < info.pages.length; i++) {
        const kind = await page.evaluate(`__still(${i})`);
        const f = path.join(dir, `ai-annual-report-${String(i + 1).padStart(2, "0")}-${kind}.png`);
        fs.writeFileSync(f, await page.shot("png")); files.push(f);
        if (kind === "summary") {  // the card alone, cut out of the last page
          const r = await page.evaluate("__cardRect()");
          if (r) {
            const share = path.join(dir, "ai-annual-report-share-card.png");
            fs.writeFileSync(share, await page.shot("png", undefined, { x: Math.floor(r.x), y: Math.floor(r.y), width: Math.ceil(r.width), height: Math.ceil(r.height), scale: 1 }));
            files.push(share);
          }
        }
        onProgress((i + 1) / info.pages.length);
      }
      const zip = path.join(dir, "ai-annual-report-images.zip");  // one download instead of twenty
      try { fs.rmSync(zip, { force: true }); } catch {}
      const z = spawn("zip", ["-j", "-q", zip, ...files]);
      const ok = await new Promise(r => { z.on("exit", c => r(c === 0)); z.on("error", () => r(false)); });
      return ok ? [zip, ...files] : files;
    }
    const total = Math.ceil((info.total + 1) * fps), out = path.join(dir, "ai-annual-report.mp4");
    const music = bgm === null ? null : (bgm || path.join(HERE, "assets", "bgm-ticking-meadow.m4a"));
    const useBgm = music && fs.existsSync(music), dur = (total / fps).toFixed(2);
    const ff = spawn("ffmpeg", ["-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", String(fps), "-i", "-",
      ...(useBgm ? ["-stream_loop", "-1", "-i", music] : []),
      "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "26", "-preset", "medium", "-movflags", "+faststart",
      ...(useBgm ? ["-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "160k", "-af", `afade=t=in:d=1.2,afade=t=out:st=${(dur - 3).toFixed(2)}:d=3`, "-t", dur] : []),
      out], { stdio: ["pipe", "inherit", "inherit"] });
    const done = new Promise((res, rej) => ff.on("exit", c => c === 0 ? res() : rej(new Error("ffmpeg exited " + c))));
    for (let f = 0; f < total; f++) {
      await page.evaluate(`__seek(${f / fps})`);
      const buf = await page.shot("jpeg", 90);
      if (!ff.stdin.write(buf)) await new Promise(r => ff.stdin.once("drain", r));
      if (f % fps === 0) onProgress(f / total);
    }
    ff.stdin.end();
    await done;
    files.push(out);
    return files;
  } finally {
    await browser.close();
  }
}
