#!/usr/bin/env node
// Export the interactive report without opening it: the same pages, captured by a headless local Chrome.
//
//   node render/render.mjs --mode cards|video [--out out] [--fps 30] [--speed 1.0] [--bgm music.m4a | --no-bgm]
//   node render/render.mjs --frames 3,12.5,40      # stills of the video timeline, for checking layout
// Files land in out/export/.
import path from "node:path";
import { HERE, exportReport, startServer } from "./lib.mjs";

const argv = process.argv.slice(2);
const opt = (k, d) => { const i = argv.indexOf("--" + k); return i >= 0 && argv[i + 1] && !argv[i + 1].startsWith("--") ? argv[i + 1] : d; };
const outDir = path.resolve(opt("out", path.join(HERE, "..", "out")));
const server = await startServer({ outDir });
try {
  const files = await exportReport({
    outDir, mode: opt("mode", "cards"), fps: +opt("fps", 30), speed: +opt("speed", 1), baseUrl: `http://127.0.0.1:${server.address().port}`,
    bgm: argv.includes("--no-bgm") ? null : opt("bgm", undefined),
    frames: opt("frames") ? opt("frames").split(",").map(Number) : undefined,
    onProgress: p => process.stdout.write(`\r${Math.round(p * 100)}%`),
  });
  process.stdout.write("\n" + files.join("\n") + "\n");
} finally {
  server.close();
}
