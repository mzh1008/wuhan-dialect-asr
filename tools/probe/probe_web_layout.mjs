// 前端布局验收探针（T5/T6）：驱动无头 Edge 检查 新建 / 切换 / 删除 / 刷新持久化
//
// 前置：
//   1) 起一个免口令实例： python tools/serve_web.py --no-auth --port 8011 --backend replay
//   2) 起无头 Edge（CDP 9222）：
//      msedge.exe --headless=new --remote-debugging-port=9222 --disable-gpu \
//        --window-size=1440,900 --user-data-dir=<临时目录> http://127.0.0.1:8011/app
// 用法：
//   node tools/probe/probe_web_layout.mjs
// 输出：控制台打印各步骤状态；截图写到 reports/web_shots/app_layout.png
import fs from "node:fs";
import path from "node:path";

const BASE = process.env.WH_BASE || "http://127.0.0.1:8011";
const CDP = process.env.WH_CDP || "http://127.0.0.1:9222";
const WAV = "Wuhan_Dialect_Scripted_Speech_Corpus/WAV/G0580/G0580_1_S0001.wav";
const OUT = "reports/web_shots/app_layout.png";

const sleep = ms => new Promise(r => setTimeout(r, ms));

// 1) 拿一条真实响应（回放后端即可，结果与音频无关但字段齐全）
const buf = fs.readFileSync(WAV);
const fd = new FormData();
fd.append("audio", new Blob([buf], { type: "audio/wav" }), "probe.wav");
const resp = await (await fetch(`${BASE}/api/transcribe`, { method: "POST", body: fd })).json();
if (!resp.syllables) { console.error("transcribe failed:", resp); process.exit(1); }

const now = Date.now();
const sessions = [
  { id: "s_probe1", ts: now - 60000, doneAt: now - 58000, title: (resp.text_dialect || "").slice(0, 16),
    audio: { name: "probe.wav", size: buf.length, sec: resp.audio_sec }, result: resp },
  { id: "s_probe2", ts: now - 600000, doneAt: now - 598000, title: "第二个会话示例",
    audio: { name: "probe.webm", size: 20161, sec: 4.578 },
    result: { ...resp, job_id: "probe-second", elapsed_ms: 512, demo: false, warnings: [] } },
];
const seedValue = JSON.stringify({ sessions, activeId: "s_probe1" });

// 2) 连 CDP
const list = await (await fetch(`${CDP}/json/list`)).json();
const page = list.find(t => t.type === "page" && t.url.includes(new URL(BASE).port));
if (!page) { console.error("没找到目标页面，先让 Edge 打开", BASE + "/app"); process.exit(1); }

const ws = new WebSocket(page.webSocketDebuggerUrl);
let id = 0; const pending = new Map(); const errs = [];
ws.addEventListener("message", ev => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errs.push(JSON.stringify(m.params.exceptionDetails).slice(0, 200));
});
await new Promise(r => ws.addEventListener("open", r));
const send = (method, params = {}) => new Promise(res => { const my = ++id; pending.set(my, res);
  ws.send(JSON.stringify({ id: my, method, params })); });
const ev = async expr => (await send("Runtime.evaluate", { expression: expr, returnByValue: true })).result?.result?.value;

await send("Runtime.enable"); await send("Page.enable");
await ev(`localStorage.setItem("wh_sessions_v1", ${JSON.stringify(seedValue)}); 1`);
await send("Page.reload", { ignoreCache: true }); await sleep(1800);

const snap = `JSON.stringify({items:document.querySelectorAll('.item').length,
  active:document.querySelector('.item.on .tt')?.textContent||null,
  cards:document.querySelectorAll('.card').length,
  rows:document.querySelectorAll('.table .tr').length,
  hello:!!document.querySelector('.hello'),
  ls:JSON.parse(localStorage.getItem('wh_sessions_v1')||'{}').sessions?.length||0})`;

const rows = [];
rows.push(["A 初始", await ev(snap)]);
await ev(`document.getElementById('newbtn').click(); 1`); await sleep(400);
rows.push(["B 新建后", await ev(snap)]);
await ev(`document.querySelectorAll('.item')[1].click(); 1`); await sleep(500);
rows.push(["C 切换第2条", await ev(snap)]);
await ev(`document.querySelectorAll('.item')[1].querySelector('.del').click(); 1`); await sleep(400);
rows.push(["D 删除后", await ev(snap)]);
await send("Page.reload", { ignoreCache: true }); await sleep(1600);
rows.push(["E 刷新后", await ev(snap)]);

const shot = await send("Page.captureScreenshot", { format: "png" });
fs.mkdirSync(path.dirname(OUT), { recursive: true });
fs.writeFileSync(OUT, Buffer.from(shot.result.data, "base64"));

for (const [k, v] of rows) console.log(k.padEnd(12), v);
console.log("SHOT", OUT, fs.statSync(OUT).size + " bytes");
console.log("ERRORS", errs.length ? errs : "none");

// 判定
const A = JSON.parse(rows[0][1]), B = JSON.parse(rows[1][1]), C = JSON.parse(rows[2][1]);
const D = JSON.parse(rows[3][1]), E = JSON.parse(rows[4][1]);
const pass = A.items === 2 && A.cards === 3 && B.hello && B.cards === 0 && B.items === 2 &&
  C.active === "第二个会话示例" && D.items === 1 && D.ls === 1 && E.items === 1 && E.cards === 3 && !errs.length;
console.log(pass ? "RESULT PASS" : "RESULT FAIL");
ws.close();
process.exit(pass ? 0 : 1);
