// 无头浏览器“真实模型”端到端冒烟（可选开发工具，不参与 unittest；消耗免费商用模型网关少量额度）
// 与 ui_smoke.mjs 的区别：大脑走真实商用模型（.env 的免费商用模型网关），断言真实回复/真实视觉描述非空且无错误，
// 而不是 mock 的固定文案。摄像头仍是 Chromium 假视频设备（彩条/滚动测试图），不是真实世界的眼睛。
//
// 用法：
//   ./scripts/run_sim.sh --port 3399 --quiet &
//   BRAIN_PORT=8799 ESP32_PORT=3399 BRAIN_DB="$PWD/data/ui_live.sqlite3" ./scripts/run_brain.sh &
//   node tests/ui_live_smoke.mjs http://127.0.0.1:8799/
import { spawn } from 'node:child_process';
import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const BASE = process.argv[2] || 'http://127.0.0.1:8799/';
const EDGE = process.env.EDGE_BIN || '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => { const p = srv.address().port; srv.close(() => resolve(p)); });
  });
}

async function main() {
  const cdpPort = await freePort();
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'agent-robot-live-ui-'));
  const child = spawn(EDGE, [
    '--headless=new', '--no-sandbox', '--disable-gpu', '--disable-software-rasterizer',
    '--no-first-run', '--hide-scrollbars', '--mute-audio',
    '--remote-debugging-port=' + cdpPort, '--remote-allow-origins=*', '--user-data-dir=' + profile,
    '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
    '--autoplay-policy=no-user-gesture-required', '--window-size=390,844', BASE
  ], { stdio: ['ignore', 'ignore', 'ignore'] });

  let ws;
  const errors = [];
  try {
    let target = null;
    const deadline = Date.now() + 15000;
    while (Date.now() < deadline) {
      try {
        const list = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json();
        target = list.find((t) => t.type === 'page' && t.url && t.url.startsWith(BASE.replace(/\/$/, '')));
        if (target) break;
      } catch (e) {}
      await sleep(200);
    }
    if (!target) throw new Error('浏览器页面未就绪');

    ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error('WS 连接失败')); });
    let seq = 0;
    const pending = new Map();
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && pending.has(msg.id)) {
        const { resolve, reject } = pending.get(msg.id); pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message)); else resolve(msg.result);
      } else if (msg.method === 'Runtime.exceptionThrown') {
        errors.push('exception: ' + (msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text));
      } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
        errors.push('console.error: ' + msg.params.args.map((a) => a.value || a.description || '').join(' '));
      }
    };
    const send = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++seq; pending.set(id, { resolve, reject }); ws.send(JSON.stringify({ id, method, params }));
    });
    await send('Runtime.enable'); await send('Page.enable');
    const evaluate = async (expression) => {
      const res = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
      if (res.exceptionDetails) throw new Error('页面内异常: ' + (res.exceptionDetails.exception?.description || res.exceptionDetails.text));
      return res.result.value;
    };
    const waitFor = async (desc, expression, timeout = 30000) => {
      const end = Date.now() + timeout; let last;
      while (Date.now() < end) {
        try { last = await evaluate(expression); } catch (e) { last = undefined; }
        if (last) return last;
        await sleep(150);
      }
      throw new Error('等待超时: ' + desc + '（最后值: ' + JSON.stringify(last) + '）');
    };
    const results = [];
    const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail }); if (!ok) throw new Error('检查失败: ' + name + ' ' + (detail || '')); };
    const replyText = () => evaluate(`document.getElementById('replyBox').textContent`);
    const awaitReplyChange = async (desc, previous, timeout = 45000) => {
      const t0 = Date.now();
      const txt = await waitFor(desc, `(() => { const t = document.getElementById('replyBox').textContent; return (t !== ${JSON.stringify(previous)} && !t.startsWith('你：')) ? t : ''; })()`, timeout);
      return { txt, ms: Date.now() - t0 };
    };

    // 1) 真实模型在线
    const conn = await waitFor('状态栏在线', `document.getElementById('connText').textContent === '在线'`, 8000);
    check('状态栏在线', conn === true, String(conn));
    const mode = await evaluate(`document.getElementById('modeBadge').textContent`);
    check('大脑显示真实模型（非模拟）', !mode.includes('模拟') && mode.includes('DeepSeek'), mode);
    const speech = await evaluate(`document.getElementById('speechHint').textContent`);
    check('语音默认为浏览器自带（免费）', speech.includes('浏览器语音 / 浏览器语音'), speech);
    const robot = await evaluate(`document.getElementById('robotBadge').textContent`);
    check('模拟底盘在线', robot.includes('在线') && robot.includes('cm'), robot);

    // 2) 开假摄像头 → 看一眼 → 真实视觉描述
    await evaluate(`document.getElementById('camBtn').click()`);
    await waitFor('假摄像头出帧', `(() => { const v = document.getElementById('cam'); return v && v.videoWidth > 0 && getComputedStyle(v).display !== 'none'; })()`, 8000);
    const beforeLook = await replyText();
    await evaluate(`document.getElementById('lookBtn').click()`);
    const look = await awaitReplyChange('看一眼真实视觉描述', beforeLook, 45000);
    check('看一眼得到真实描述（非空、无报错）', look.txt.startsWith('我看到：') && look.txt.length > 12 && !look.txt.includes('⚠'), look.txt.slice(0, 140));
    check('看一眼耗时 < 30s', look.ms < 30000, look.ms + 'ms');

    // 3) 左转 → 朝向标签更新
    await sleep(900);
    await evaluate(`document.querySelector('#dpad [data-move="left"]').click()`);
    const viewText = await waitFor('朝向更新为左边', `document.getElementById('viewLabel').textContent.includes('左边') ? document.getElementById('viewLabel').textContent : ''`, 5000);
    check('左转后朝向标签', viewText.includes('左边'), viewText);
    await sleep(1200);

    // 4) 文字提问（摄像头开着 → 带图 + 真实模型回答）
    const beforeChat = await replyText();
    await evaluate(`(() => { const i = document.getElementById('textInput'); i.value = '用一句话说说你现在处于什么阶段、能做什么。'; document.getElementById('textForm').requestSubmit(); return true; })()`);
    const chat = await awaitReplyChange('真实带图问答回复', beforeChat, 60000);
    check('真实问答返回非空且无报错', chat.txt.length > 8 && !chat.txt.includes('⚠'), chat.txt.slice(0, 160));
    check('真实问答耗时 < 45s', chat.ms < 45000, chat.ms + 'ms');

    // 5) 环顾四周：真实模型对三个方向的假摄像头画面分别作答
    const eventsBefore = await evaluate(`Promise.all([fetch('/api/events?limit=500&kind=vision').then(r=>r.json()), fetch('/api/events?limit=500&kind=motion').then(r=>r.json())]).then(([a,b]) => ({v: a.events.length, m: b.events.length}))`);
    await sleep(1000);
    const t0 = Date.now();
    await evaluate(`document.getElementById('tourBtn').click()`);
    const tourDone = await waitFor('环顾四周完成（真实模型）', `(() => { const t = document.getElementById('replyBox').textContent; return t.includes('环顾结束') ? t : ''; })()`, 180000);
    const tourMs = Date.now() - t0;
    check('环顾四周完成', tourDone.includes('环顾结束'), tourDone.slice(0, 100));
    const eventsAfter = await evaluate(`Promise.all([fetch('/api/events?limit=1000&kind=vision').then(r=>r.json()), fetch('/api/events?limit=1000&kind=motion').then(r=>r.json())]).then(([a,b]) => ({v: a.events.length, m: b.events.length}))`);
    check('环顾期间真实视觉调用 +3（正前/左/右）', eventsAfter.v >= eventsBefore.v + 3, `vision ${eventsBefore.v}→${eventsAfter.v}`);
    check('环顾期间底盘收到 4 条 MOVE', eventsAfter.m >= eventsBefore.m + 4, `motion ${eventsBefore.m}→${eventsAfter.m}`);
    const viewBack = await evaluate(`document.getElementById('viewLabel').textContent`);
    check('环顾结束回到正前方', viewBack.includes('正前方'), viewBack);
    const ctrl = await evaluate(`document.getElementById('tourBtn').textContent + '|' + document.getElementById('micBtn').disabled`);
    check('环顾结束按钮恢复', ctrl.includes('环顾四周') && ctrl.endsWith('false'), ctrl);

    // 6) 关摄像头
    await evaluate(`document.getElementById('camBtn').click()`);
    const camOff = await waitFor('摄像头关闭', `document.getElementById('camBtn').textContent.includes('开摄像头')`, 3000);
    check('摄像头可关闭', camOff === true, String(camOff));
    check('无页面未捕获异常', errors.length === 0, errors.join(' | '));

    console.log('UI_LIVE_SMOKE_OK');
    console.log('  · 看一眼耗时 ' + look.ms + 'ms；带图问答耗时 ' + chat.ms + 'ms；环顾四周总耗时 ' + tourMs + 'ms');
    for (const r of results) console.log('  ✓ ' + r.name + (r.detail ? ' — ' + String(r.detail).slice(0, 110) : ''));
  } finally {
    try { if (ws) ws.close(); } catch (e) {}
    try { child.kill('SIGKILL'); } catch (e) {}
    await sleep(200);
    try { fs.rmSync(profile, { recursive: true, force: true }); } catch (e) {}
  }
}

main().catch((e) => { console.error('UI_LIVE_SMOKE_FAIL:', e.message); process.exit(1); });
