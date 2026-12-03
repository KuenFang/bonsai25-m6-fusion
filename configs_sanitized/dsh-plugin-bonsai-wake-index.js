// dsh-plugin-bonsai-wake (updated 2026-12-03: M6 Fusion & Dynamic LoRA Gateway on 127.0.0.1:8079)
// Ensures both:
//   1) NInfer server on 127.0.0.1:8080 (start-bonsai.ps1 -KvMode Q8 -ThinkingBudget 32768)
//   2) M6 Fusion & Dynamic LoRA Gateway on 127.0.0.1:8079 (default LoRA=1.0 on bonsai2.5-27b;
//      subagents can pick bonsai2.5-27b-nolora / direct-nolora or pass explicit lora / X-Bonsai-Lora)
import { spawn, execFile } from "node:child_process";
import { appendFileSync, existsSync, mkdirSync } from "node:fs";
import { join } from "node:path";

export const name = "bonsai-wake";

const DEFAULTS = {
  provider: "bonsai",
  root: "C:\\llm\\ninfer-bonsai",
  upstream: "http://127.0.0.1:8080",
  gatewayPort: 8079,
  startTimeoutSeconds: 240,
  loraId: 0,
  loraScale: 1.0,
};

let pendingServer = null;
let pendingGateway = null;

function log(root, msg) {
  try {
    mkdirSync(join(root, "logs"), { recursive: true });
    const d = new Date();
    const p = (n) => String(n).padStart(2, "0");
    const stamp = `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
    appendFileSync(join(root, "logs", "bonsai-wake.log"), `${stamp} ${msg}\n`, "utf8");
  } catch { /* logging must never break a request */ }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function isUp(upstream) {
  try {
    const res = await fetch(`${upstream}/v1/models`, { signal: AbortSignal.timeout(3000) });
    if (!res.ok) return false;
    const body = await res.json();
    return Array.isArray(body?.data) && body.data.length > 0;
  } catch {
    return false;
  }
}

async function isGatewayUp(port) {
  try {
    const res = await fetch(`http://127.0.0.1:${port}/__m6-gateway-health`, { signal: AbortSignal.timeout(2000) });
    if (!res.ok) return false;
    const body = await res.json();
    return body?.ok === true;
  } catch {
    return false;
  }
}

function serverRunning() {
  return new Promise((resolve) => {
    execFile("tasklist", ["/FI", "IMAGENAME eq ninfer-serve.exe", "/NH"], { windowsHide: true },
      (err, stdout) => resolve(!err && /ninfer-serve\.exe/i.test(String(stdout))));
  });
}

function startServer(root) {
  const child = spawn("powershell.exe", [
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
    "-File", join(root, "start-bonsai.ps1"), "-KvMode", "Q8", "-Background",
  ], { stdio: "ignore", windowsHide: true });
  child.on("error", (e) => log(root, `ERROR start-bonsai.ps1 could not run: ${e.message}`));
  child.unref();
}

function startGateway(cfg) {
  const script = join(cfg.root, "proxy", "m6_fusion_gateway.py");
  if (!existsSync(script)) {
    throw new Error(`找不到 M6 Fusion 閘道器腳本：${script}`);
  }
  const child = spawn("python", [
    script,
    "--host", "127.0.0.1",
    "--port", String(cfg.gatewayPort),
    "--upstream", cfg.upstream,
    "--default-lora-scale", String(cfg.loraScale),
  ], { cwd: join(cfg.root, "proxy"), stdio: "ignore", windowsHide: true });
  child.on("error", (e) => log(cfg.root, `ERROR m6_fusion_gateway.py could not run: ${e.message}`));
  child.unref();
}

function withAbort(promise, signal) {
  if (!signal) return promise;
  signal.throwIfAborted?.();
  return new Promise((resolve, reject) => {
    const onAbort = () => reject(signal.reason ?? new Error("aborted"));
    signal.addEventListener("abort", onAbort, { once: true });
    promise.then(resolve, reject).finally(() => signal.removeEventListener("abort", onAbort));
  });
}

async function bringUpGateway(cfg) {
  const t0 = Date.now();
  log(cfg.root, `START m6_fusion_gateway on 127.0.0.1:${cfg.gatewayPort} (default LoRA=${cfg.loraScale})`);
  startGateway(cfg);
  while (Date.now() - t0 < 25000) {
    await sleep(600);
    if (await isGatewayUp(cfg.gatewayPort)) {
      log(cfg.root, `READY m6_fusion_gateway answered after ${Math.round((Date.now() - t0) / 1000)}s`);
      return;
    }
  }
  throw new Error(`M6 Fusion 閘道器（127.0.0.1:${cfg.gatewayPort}）未在 25 秒內就緒，請檢查 Python / FastAPI / uvicorn 環境。`);
}

async function bringUpServer(cfg) {
  const t0 = Date.now();
  if (!(await serverRunning())) {
    log(cfg.root, "START model server not running; starting it for a dsh request");
    startServer(cfg.root);
  } else {
    log(cfg.root, "WAIT  model server process exists but is not answering yet; waiting");
  }
  while (Date.now() - t0 < cfg.startTimeoutSeconds * 1000) {
    await sleep(2000);
    if (await isUp(cfg.upstream)) {
      log(cfg.root, `READY model server answered after ${Math.round((Date.now() - t0) / 1000)}s`);
      return;
    }
  }
  log(cfg.root, `FAIL  model server not up within ${cfg.startTimeoutSeconds}s`);
  throw new Error(`本機 Bonsai 2.5 在 ${cfg.startTimeoutSeconds} 秒內沒啟動起來，可能顯示記憶體被佔住。請看 ${cfg.root}\\logs 最新的 server-*.err.log，或改用其他模型。`);
}

export async function ensureGateway(cfg, signal) {
  if (await isGatewayUp(cfg.gatewayPort)) return;
  if (!pendingGateway) pendingGateway = bringUpGateway(cfg).finally(() => { pendingGateway = null; });
  await withAbort(pendingGateway, signal);
}

export async function ensureUp(cfg, signal) {
  if (await isUp(cfg.upstream)) return;
  if (existsSync(join(cfg.root, "game-mode.flag"))) {
    log(cfg.root, "SKIP  game mode: not starting the model server");
    throw new Error("遊戲模式中：顯示記憶體已讓給遊戲，本機 Bonsai 2.5 不會自動啟動。遊戲關掉約 1 分鐘後模型會自己開回來，到時再傳一次，或先改用其他模型。");
  }
  if (!pendingServer) pendingServer = bringUpServer(cfg).finally(() => { pendingServer = null; });
  await withAbort(pendingServer, signal);
}

export function apply(ctx, config = {}) {
  const cfg = { ...DEFAULTS, ...(config ?? {}) };
  ensureGateway(cfg).catch(() => {});
  ctx.on("agent/request", async (arg, next) => {
    const proposed = await next();
    if (proposed?.provider === cfg.provider) {
      await ensureGateway(cfg, arg?.signal);
      await ensureUp(cfg, arg?.signal);
    }
    return proposed;
  });
}
