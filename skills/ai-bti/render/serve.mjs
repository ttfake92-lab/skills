#!/usr/bin/env node
// Open the interactive annual AI report locally. The page has export buttons (images / video) at the end.
//
//   node render/serve.mjs [--out out] [--port 0] [--no-open]
import { spawn } from "node:child_process";
import path from "node:path";
import { HERE, startServer } from "./lib.mjs";

const argv = process.argv.slice(2);
const opt = (k, d) => { const i = argv.indexOf("--" + k); return i >= 0 && argv[i + 1] && !argv[i + 1].startsWith("--") ? argv[i + 1] : d; };
const outDir = path.resolve(opt("out", path.join(HERE, "..", "out")));
const server = await startServer({ outDir, port: +opt("port", 0) });
const url = `http://127.0.0.1:${server.address().port}/`;
console.log(`年度 AI 报告已在本机打开：${url}\n（只监听 127.0.0.1，数据不出这台电脑。按 Ctrl+C 关闭。）`);
if (!argv.includes("--no-open")) {
  const cmd = process.platform === "darwin" ? "open" : process.platform === "win32" ? "cmd" : "xdg-open";
  const args = process.platform === "win32" ? ["/c", "start", "", url] : [url];
  spawn(cmd, args, { stdio: "ignore", detached: true }).unref();
}
