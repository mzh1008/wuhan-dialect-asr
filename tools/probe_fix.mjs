// 播放 + 修正流程验收：失败样本补录、成功样本改音段/调值
import fs from "node:fs";
const CDP = process.env.CDP || "http://127.0.0.1:9225";
const PORT = process.env.PORT || "8012";
const SHOT = "reports/web_shots/";
const sleep = ms => new Promise(r => setTimeout(r, ms));

const list = await (await fetch(`${CDP}/json/list`)).json();
const page = list.find(t => t.type === "page" && t.url.includes(PORT));
if (!page) { console.error("没找到页面"); process.exit(1); }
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
const ev = async e => {
  const r = await send("Runtime.evaluate", { expression: e, returnByValue: true, awaitPromise: true });
  if (r.result?.exceptionDetails) return "EXC:" + r.result.exceptionDetails.text;
  return r.result?.result?.value;
};
const shot = async f => {
  const s = await send("Page.captureScreenshot", { format: "png" });
  fs.writeFileSync(SHOT + f, Buffer.from(s.result.data, "base64"));
  console.log("SHOT", SHOT + f, fs.statSync(SHOT + f).size);
};

await send("Runtime.enable"); await send("Page.enable"); await send("DOM.enable");
await ev("localStorage.clear(); 1");
await send("Page.reload", { ignoreCache: true });
await sleep(1800);

async function pickAndParse(rel) {
  const doc = await send("DOM.getDocument", {});
  const q = await send("DOM.querySelector", { nodeId: doc.result.root.nodeId, selector: "#file" });
  const abs = process.cwd().replace(/\\/g, "/") + "/" + rel;
  await send("DOM.setFileInputFiles", { nodeId: q.result.nodeId, files: [abs] });
  await sleep(300);
  await ev("document.getElementById('go').click(); 1");
  for (let i = 0; i < 40; i++) {
    await sleep(700);
    const st = JSON.parse(await ev("(function(){var e=document.querySelector('.err');return JSON.stringify({cards:document.querySelectorAll('.card').length,err:(e&&e.classList.contains('on'))?e.textContent:'',who:document.querySelectorAll('.msg .who').length});})()"));
    if (st.cards >= 3 || st.err) return st;
  }
  return { cards: 0, err: "(超时)" };
}

// ---------- A. 失败样本：补录 ----------
console.log("A 上传静音:", JSON.stringify(await pickAndParse("data/test_audio/silence_3s.wav")));
await sleep(600);
console.log("  go 是否禁用:", await ev("document.getElementById('go').disabled"));
console.log("  有播放按钮:", await ev("!!document.querySelector('.playbtn')"));
console.log("  有补录按钮:", await ev("!!document.querySelector('#fix')"));
await shot("app_failed_player.png");

await ev("document.querySelector('#fix').click(); 1"); await sleep(500);
console.log("  进入编辑态:", await ev("!!document.querySelector('#ed-d')"));
await shot("app_edit_failed.png");

await ev(`(function(){document.getElementById('ed-d').value='这是人工补录的测试句';
  document.getElementById('ed-p').value='这是人工补录的测试句';return 1})()`);
await ev("document.getElementById('save').click(); 1");
await sleep(1500);
console.log("  保存后:", JSON.parse(await ev("(function(){return JSON.stringify({cards:document.querySelectorAll('.card').length,title:document.querySelector('.card.m .big')?.textContent,badge:document.querySelector('.badge')?.textContent||'',toast:(document.querySelector('.err')||{}).textContent||''})})()")));
await shot("app_fixed.png");

// ---------- B. 成功样本：改音段/调值 ----------
const st2 = await pickAndParse("Wuhan_Dialect_Scripted_Speech_Corpus/WAV/G0580/G0580_1_S0002.wav");
console.log("B 上传真语音:", JSON.stringify(st2));
await sleep(600);
await ev("document.querySelector('#fix').click(); 1"); await sleep(500);
const n = await ev("document.querySelectorAll('.edit .in').length");
console.log("  可编辑输入框数:", n);
await ev(`(function(){var s=document.querySelectorAll('.edit .in');
  s[0].value='ZZZ'; s[0].dispatchEvent(new Event('input'));
  s[1].value='55';  s[1].dispatchEvent(new Event('input')); return 1})()`);
await ev("document.getElementById('ed-d').value='做装饰类的生意在哪里拿货（已核对）'; 1");
await shot("app_edit_ok.png");
await ev("document.getElementById('save').click(); 1"); await sleep(1500);
console.log("  保存后:", JSON.parse(await ev("(function(){return JSON.stringify({m:document.querySelector('.card.m .big')?.textContent,ipa:document.querySelector('.card.i .big')?.textContent?.slice(0,30),badge:document.querySelector('.badge')?.textContent||''})})()")));
await shot("app_fixed_ok.png");

console.log("ERRORS", errs.length ? errs : "none");
ws.close();
