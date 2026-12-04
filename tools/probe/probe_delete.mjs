// 验收 T10：登录 → 上传 → 出现「删除这条音频」→ 点击删除 → 会话消失
import fs from "node:fs";
const CDP = process.env.CDP || "http://127.0.0.1:9228";
const BASE = process.env.BASE || "http://127.0.0.1:8010";
const sleep = ms => new Promise(r => setTimeout(r, ms));

const list = await (await fetch(`${CDP}/json/list`)).json();
const page = list.find(t => t.type === "page" && t.url.includes("8010"));
const ws = new WebSocket(page.webSocketDebuggerUrl);
let id = 0; const pending = new Map(); const errs = [];
ws.addEventListener("message", ev => { const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errs.push(JSON.stringify(m.params.exceptionDetails).slice(0, 200)); });
await new Promise(r => ws.addEventListener("open", r));
const send = (m, p = {}) => new Promise(res => { const my = ++id; pending.set(my, res); ws.send(JSON.stringify({ id: my, method: m, params: p })); });
const ev = async e => (await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true })).result?.result?.value;
const shot = async f => { const s = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync("reports/web_shots/" + f, Buffer.from(s.result.data, "base64"));
  console.log("SHOT", f); };

await send("Runtime.enable"); await send("Page.enable"); await send("DOM.enable");
await send("Page.navigate", { url: BASE + "/login" });
await sleep(1500);

// 登录
await ev(`(function(){var p=document.getElementById('pw')||document.querySelector('input[name=password]')||document.querySelector('input');
  if(!p) return 'no input'; p.value='test123';
  var f=p.closest('form'); if(f){f.submit(); return 'submitted'}; return 'no form';})()`);
await sleep(2000);
console.log("登录后 URL:", await ev("location.pathname"));
await ev("localStorage.clear(); 1");

// 上传
const doc = await send("DOM.getDocument", {});
const q = await send("DOM.querySelector", { nodeId: doc.result.root.nodeId, selector: "#file" });
await send("DOM.setFileInputFiles", { nodeId: q.result.nodeId,
  files: [process.cwd().replace(/\\/g, "/") + "/Wuhan_Dialect_Scripted_Speech_Corpus/WAV/G0580/G0580_1_S0009.wav"] });
await sleep(300);
await ev("document.getElementById('go').click(); 1");
for (let i = 0; i < 40; i++) { await sleep(700); if (await ev("document.querySelectorAll('.card').length") >= 3) break; }

console.log("删除按钮存在:", await ev("!!document.querySelector('#del')"));
console.log("按钮文案:", await ev("(document.querySelector('#del')||{}).textContent||''"));
await shot("app_delete_before.png");

// 点删除（confirm 自动确认）
await ev("window.confirm = function(){return true}; 1");
await ev("document.querySelector('#del').click(); 1");
await sleep(2500);
console.log("删除后卡片数:", await ev("document.querySelectorAll('.card').length"));
console.log("侧栏条目数:", await ev("document.querySelectorAll('.item, .sess, [data-id]').length"));
console.log("提示:", await ev("(document.querySelector('.err')||{}).textContent||''"));
await shot("app_delete_after.png");
console.log("ERRORS", errs.length ? errs : "none");
ws.close();
