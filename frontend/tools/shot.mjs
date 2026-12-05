/**
 * 精确视口截图（Chrome DevTools Protocol）。
 *
 * ## 为什么不用 `chrome --screenshot --window-size=430,900`
 *
 * Chrome 的**窗口**有最小宽度（Windows 上约 500px），`--window-size` 会被夹住，
 * 于是页面拿到的是 512 而不是 430；而我们的 App 是 `max-w-[430px] mx-auto` 居中的，
 * 截图就会左右各露出一截，看起来像布局溢出。
 *
 * CDP 的 `Emulation.setDeviceMetricsOverride` 绕开窗口，直接改**视口**，
 * 还能顺便把 deviceScaleFactor 调到 2 拿到高清图。
 *
 * ## 用法
 *
 *   node tools/shot.mjs <url> <输出png> [宽] [高] [dpr] [截图前执行的JS]
 *
 * 例：
 *   node tools/shot.mjs http://127.0.0.1:5180/ ../.tmp_tests/chat.png 430 932 2
 *   node tools/shot.mjs http://127.0.0.1:5180/ out.png 430 932 2 "document.querySelectorAll('button')[3].click()"
 */
import { spawn } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import os from "node:os";

const CHROME =
  process.env.CHROME_PATH ?? "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";

const [url, out, w = "430", h = "932", dpr = "2", evalJs = ""] = process.argv.slice(2);
if (!url || !out) {
  console.error("用法: node tools/shot.mjs <url> <输出png> [宽] [高] [dpr]");
  process.exit(1);
}

const PORT = 9333 + Math.floor(Math.random() * 400);
const profile = path.join(os.tmpdir(), `tc-shot-${process.pid}`);

const chrome = spawn(
  CHROME,
  [
    "--headless=new",
    "--disable-gpu",
    "--no-sandbox",
    "--hide-scrollbars",
    "--mute-audio",
    "--no-first-run",
    "--no-default-browser-check",
    `--remote-debugging-port=${PORT}`,
    `--user-data-dir=${profile}`,
    "about:blank",
  ],
  { stdio: "ignore" },
);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitForDevtools() {
  for (let i = 0; i < 100; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const list = await res.json();
      const page = list.find((t) => t.type === "page");
      if (page?.webSocketDebuggerUrl) return page.webSocketDebuggerUrl;
    } catch {
      /* 还没起来。 */
    }
    await sleep(100);
  }
  throw new Error("Chrome 调试端口没起来");
}

/** 极简 CDP 客户端。 */
function cdp(ws) {
  let id = 0;
  const pending = new Map();
  const waiters = [];

  ws.addEventListener("message", (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.id != null && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      msg.error ? reject(new Error(JSON.stringify(msg.error))) : resolve(msg.result);
    } else if (msg.method) {
      for (const w of waiters.splice(0)) w(msg);
    }
  });

  return {
    send(method, params = {}) {
      const mid = ++id;
      ws.send(JSON.stringify({ id: mid, method, params }));
      return new Promise((resolve, reject) => pending.set(mid, { resolve, reject }));
    },
    once(method) {
      return new Promise((resolve) => {
        waiters.push((msg) => {
          if (msg.method === method) resolve(msg.params);
        });
      });
    },
  };
}

let ws;
try {
  const wsUrl = await waitForDevtools();
  ws = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener("open", resolve, { once: true });
    ws.addEventListener("error", reject, { once: true });
  });

  const c = cdp(ws);
  await c.send("Page.enable");
  await c.send("Runtime.enable");
  await c.send("Emulation.setDeviceMetricsOverride", {
    width: Number(w),
    height: Number(h),
    deviceScaleFactor: Number(dpr),
    mobile: true,
  });

  const loaded = c.once("Page.loadEventFired");
  await c.send("Page.navigate", { url });
  await Promise.race([loaded, sleep(15000)]);

  // 等字体和动画稳定下来
  await c.send("Runtime.evaluate", {
    expression: "document.fonts && document.fonts.ready ? document.fonts.ready.then(()=>1) : 1",
    awaitPromise: true,
  });
  await sleep(1200);

  // 截图前先执行一段 JS（点按钮、展开面板之类）
  if (evalJs) {
    await c.send("Runtime.evaluate", { expression: evalJs, awaitPromise: true });
    await sleep(900);
  }

  const shot = await c.send("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: false,
  });
  mkdirSync(path.dirname(path.resolve(out)), { recursive: true });
  writeFileSync(path.resolve(out), Buffer.from(shot.data, "base64"));
  console.log(`已保存 ${out}（${w}x${h} @${dpr}x）`);
} finally {
  try {
    ws?.close();
  } catch {
    /* 忽略。 */
  }
  chrome.kill();
}
