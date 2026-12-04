// 真端到端：在页面里选文件 → 点解析 → 等结果 → 截图（连的是 --backend local）
import fs from "node:fs";
const CDP = process.env.CDP || "http://127.0.0.1:9223";
const PORT = process.env.PORT || "8012";
const WAV = process.env.WAV || "Wuhan_Dialect_Scripted_Speech_Corpus/WAV/G0580/G0580_1_S0006.wav";
const OUT = process.env.OUT || "reports/web_shots/app_real_result.png";

const sleep = ms => new Promise(r => setTimeout(r, ms));
const list = await (await fetch(`${CDP}/json/list`)).json();
const page = list.find(t => t.type === "page" && t.url.includes(PORT));
if (!page) { console.error("没找到页面", list.map(t => t.url)); process.exit(1); }

const ws = new WebSocket(page.webSocketDebuggerUrl);
let id = 0; const pending = new Map(); const errs = [];
ws.addEventListener("message", ev => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errs.push(JSON.stringify(m.params.exceptionDetails).slice(0, 300));
});
await new Promise(r => ws.addEventListener("open", r));
const send = (method, params = {}) => new Promise(res => {
  const my = ++id; pending.set(my, res); ws.send(JSON.stringify({ id: my, method, params }));
});
const ev = async e => (await send("Runtime.evaluate", { expression: e, returnByValue: true })).result?.result?.value;

await send("Runtime.enable"); await send("Page.enable"); await send("DOM.enable");
await ev("localStorage.clear(); 1");
await send("Page.reload", { ignoreCache: true });
await sleep(1800);

// 选文件
const doc = await send("DOM.getDocument", {});
const q = await send("DOM.querySelector", { nodeId: doc.result.root.nodeId, selector: "#file" });
if (!q.result.nodeId) { console.error("找不到 #file"); process.exit(1); }
const abs = process.cwd().replace(/\\/g, "/") + "/" + WAV;
await send("DOM.setFileInputFiles", { nodeId: q.result.nodeId, files: [abs] });
await sleep(400);
console.log("hint:", await ev("document.getElementById('hint').textContent"));
console.log("go disabled:", await ev("document.getElementById('go').disabled"));

await ev("document.getElementById('go').click(); 1");
// 轮流记录状态文案
for (let i = 0; i < 20; i++) {
  await sleep(600);
  const st = await ev("(function(){try{var e=document.querySelector('.err');var big=document.querySelector('.card.m .big');return JSON.stringify({steps:[].map.call(document.querySelectorAll('.step'),function(s){return s.textContent}),cards:document.querySelectorAll('.card').length,txt:big?big.textContent:'',err:(e&&e.classList.contains('on'))?e.textContent:''});}catch(x){return 'ERR:'+x.message}})()");
  if (!st || String(st).startsWith("ERR")) { console.log("取状态失败:", st, "| 页面:", await ev("document.body.innerText.slice(0,120)")); break; }
  const o = JSON.parse(st);
  if ((o.cards >= 3 && o.txt) || o.err) { console.log("终态:", st); break; }
  if (i % 4 === 0) console.log("进行中:", st);
}

const info = await ev(`JSON.stringify({
  h1: document.querySelector('.card.m .big')?.textContent,
  p:  document.querySelector('.card.p .big')?.textContent,
  ipa:document.querySelector('.card.i .big')?.textContent,
  rows:document.querySelectorAll('.table .tr').length,
  meta:document.querySelector('.msg .meta')?.textContent,
  items:document.querySelectorAll('.item').length})`);
console.log("页面结果:", info);

const shot = await send("Page.captureScreenshot", { format: "png" });
fs.mkdirSync("reports/web_shots", { recursive: true });
fs.writeFileSync(OUT, Buffer.from(shot.result.data, "base64"));
console.log("SHOT", OUT, fs.statSync(OUT).size, "bytes");
console.log("ERRORS", errs.length ? errs : "none");
ws.close();
