// 验收：调类(下拉) + 备注 也能改，保存后表格与 fix.json 都要有
import fs from "node:fs";
const CDP = process.env.CDP || "http://127.0.0.1:9227";
const PORT = process.env.PORT || "8012";
const sleep = ms => new Promise(r => setTimeout(r, ms));
const list = await (await fetch(`${CDP}/json/list`)).json();
const page = list.find(t => t.type === "page" && t.url.includes(PORT));
const ws = new WebSocket(page.webSocketDebuggerUrl);
let id = 0; const pending = new Map(); const errs = [];
ws.addEventListener("message", ev => { const m = JSON.parse(ev.data);
  if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); }
  if (m.method === "Runtime.exceptionThrown") errs.push(JSON.stringify(m.params.exceptionDetails).slice(0, 200)); });
await new Promise(r => ws.addEventListener("open", r));
const send = (m, p = {}) => new Promise(res => { const my = ++id; pending.set(my, res); ws.send(JSON.stringify({ id: my, method: m, params: p })); });
const ev = async e => (await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true })).result?.result?.value;
const shot = async f => { const s = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync("reports/web_shots/" + f, Buffer.from(s.result.data, "base64")); };

await send("Runtime.enable"); await send("Page.enable"); await send("DOM.enable");
await ev("localStorage.clear(); 1");
await send("Page.reload", { ignoreCache: true }); await sleep(1800);

const doc = await send("DOM.getDocument", {});
const q = await send("DOM.querySelector", { nodeId: doc.result.root.nodeId, selector: "#file" });
await send("DOM.setFileInputFiles", { nodeId: q.result.nodeId,
  files: [process.cwd().replace(/\\/g, "/") + "/Wuhan_Dialect_Scripted_Speech_Corpus/WAV/G0580/G0580_1_S0004.wav"] });
await sleep(300);
await ev("document.getElementById('go').click(); 1");
for (let i = 0; i < 40; i++) { await sleep(700); if (await ev("document.querySelectorAll('.card').length") >= 3) break; }

await ev("document.querySelector('#fix').click(); 1"); await sleep(500);
console.log("下拉框数:", await ev("document.querySelectorAll('.edit select[data-k=cls]').length"),
            "| 备注输入框:", await ev("document.querySelectorAll('.edit input[data-k=note]').length"));
await shot("app_edit_cls.png");

// 改第一个音节的调类 → 应自动带出调值；再改备注
const before = await ev("document.querySelectorAll('.edit input[data-k=tone]')[0].value");
await ev(`(function(){var s=document.querySelectorAll('.edit select[data-k=cls]')[0];
  s.value='去声'; s.dispatchEvent(new Event('change')); return 1})()`);
const after = await ev("document.querySelectorAll('.edit input[data-k=tone]')[0].value");
console.log("调类改去声 → 调值", before, "→", after);

await ev(`(function(){var n=document.querySelectorAll('.edit input[data-k=note]');
  n[0].value='用户备注A'; n[0].dispatchEvent(new Event('input'));
  n[1].value='入声归阳平'; n[1].dispatchEvent(new Event('input')); return 1})()`);
await shot("app_edit_cls2.png");
await ev("document.getElementById('save').click(); 1"); await sleep(1600);

console.log("保存后表格:", JSON.parse(await ev(`(function(){
  var tr=document.querySelector('.table .tr');
  return JSON.stringify({cells:[].map.call(tr.children,function(c){return c.textContent.trim()})});
})()`)));
await shot("app_edit_cls_saved.png");
console.log("ERRORS", errs.length ? errs : "none");
ws.close();
