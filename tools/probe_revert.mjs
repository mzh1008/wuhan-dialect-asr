// 回退验收：改 → 保存 → 回退 → 应恢复成模型原答案
import fs from "node:fs";
const CDP = process.env.CDP || "http://127.0.0.1:9226";
const PORT = process.env.PORT || "8012";
const sleep = ms => new Promise(r => setTimeout(r, ms));

const list = await (await fetch(`${CDP}/json/list`)).json();
const page = list.find(t => t.type === "page" && t.url.includes(PORT));
const ws = new WebSocket(page.webSocketDebuggerUrl);
let id = 0; const pending = new Map(); const errs = [];
ws.addEventListener("message", ev => {
  const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errs.push(JSON.stringify(m.params.exceptionDetails).slice(0, 200));
});
await new Promise(r => ws.addEventListener("open", r));
const send = (m, p = {}) => new Promise(res => { const my = ++id; pending.set(my, res); ws.send(JSON.stringify({ id: my, method: m, params: p })); });
const ev = async e => (await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true })).result?.result?.value;
const shot = async f => { const s = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync("reports/web_shots/" + f, Buffer.from(s.result.data, "base64")); };

await send("Runtime.enable"); await send("Page.enable"); await send("DOM.enable");
await ev("localStorage.clear(); window.confirm = function(){return true}; 1");
await send("Page.reload", { ignoreCache: true });
await sleep(1800);
await ev("window.confirm = function(){return true}; 1");

const doc = await send("DOM.getDocument", {});
const q = await send("DOM.querySelector", { nodeId: doc.result.root.nodeId, selector: "#file" });
await send("DOM.setFileInputFiles", { nodeId: q.result.nodeId, files: [process.cwd().replace(/\\/g, "/") + "/Wuhan_Dialect_Scripted_Speech_Corpus/WAV/G0580/G0580_1_S0003.wav"] });
await sleep(300);
await ev("document.getElementById('go').click(); 1");
for (let i = 0; i < 40; i++) { await sleep(700); if (await ev("document.querySelectorAll('.card').length") >= 3) break; }

const before = await ev("document.querySelector('.card.m .big').textContent");
console.log("模型原答案:", before);

// 改一下并保存
await ev("document.querySelector('#fix').click(); 1"); await sleep(400);
await ev("document.getElementById('ed-d').value='我改成了别的内容'; 1");
await ev("document.getElementById('save').click(); 1"); await sleep(1400);
console.log("保存后:", await ev("document.querySelector('.card.m .big').textContent"), "| badge:", await ev("(document.querySelector('.badge')||{}).textContent||''"));
console.log("有回退按钮:", await ev("!!document.querySelector('#revert')"));
await shot("app_revert_before.png");

await ev("document.querySelector('#revert').click(); 1"); await sleep(1500);
console.log("回退后:", await ev("document.querySelector('.card.m .big').textContent"),
            "| badge:", await ev("(document.querySelector('.badge')||{}).textContent||''"),
            "| toast:", await ev("(document.querySelector('.err')||{}).textContent||''"));
console.log("恢复是否等于原答案:", (await ev("document.querySelector('.card.m .big').textContent")) === before);
await shot("app_revert_after.png");

// 服务端 fix.json 是否真的没了
console.log("ERRORS", errs.length ? errs : "none");
ws.close();
