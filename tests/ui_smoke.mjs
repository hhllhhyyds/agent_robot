// 无头浏览器前端冒烟测试（可选开发工具，不参与 unittest）
// 用法：先启动模拟器(3399)与大脑(8799)，再执行：
//   node tests/ui_smoke.mjs http://127.0.0.1:8799/
// 依赖：本机安装 Microsoft Edge（Chromium）；Node 22+（自带 WebSocket）。
// 使用假摄像头/麦克风，不访问真实设备；只验证网页端脚本在真实 Chromium 中能跑通交互。
import { spawn } from 'node:child_process';
import net from 'node:net';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const BASE = process.argv[2] || 'http://127.0.0.1:8799/';
const EDGE = process.env.EDGE_BIN || '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge';

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const p = srv.address().port;
      srv.close(() => resolve(p));
    });
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function main() {
  const cdpPort = await freePort();
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'agent-robot-ui-'));
  const child = spawn(EDGE, [
    '--headless=new', '--no-sandbox', '--disable-gpu', '--disable-software-rasterizer',
    '--no-first-run', '--hide-scrollbars', '--mute-audio',
    '--remote-debugging-port=' + cdpPort, '--remote-allow-origins=*',
    '--user-data-dir=' + profile,
    '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
    ...(process.env.EDGE_EXTRA_FLAGS ? process.env.EDGE_EXTRA_FLAGS.split(' ').filter(Boolean) : []),
    '--autoplay-policy=no-user-gesture-required',
    '--window-size=390,844', BASE
  ], { stdio: ['ignore', 'ignore', 'ignore'] });

  let ws;
  const errors = [];
  try {
    // 等待 DevTools 端点
    let target = null;
    const deadline = Date.now() + 15000;
    while (Date.now() < deadline) {
      try {
        const list = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json();
        target = list.find((t) => t.type === 'page' && t.url && t.url.startsWith(BASE.replace(/\/$/, '')));
        if (target) break;
      } catch (e) { /* 还没起来 */ }
      await sleep(200);
    }
    if (!target) throw new Error('浏览器页面未就绪（CDP 未发现目标）');

    ws = new WebSocket(target.webSocketDebuggerUrl);
    await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = () => reject(new Error('WS 连接失败')); });
    let seq = 0;
    const pending = new Map();
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && pending.has(msg.id)) {
        const { resolve, reject } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message)); else resolve(msg.result);
      } else if (msg.method === 'Runtime.exceptionThrown') {
        errors.push('exception: ' + JSON.stringify(msg.params.exceptionDetails.exception?.description || msg.params.exceptionDetails.text));
      } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
        errors.push('console.error: ' + msg.params.args.map((a) => a.value || a.description || '').join(' '));
      }
    };
    const send = (method, params = {}) => new Promise((resolve, reject) => {
      const id = ++seq;
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params }));
    });
    await send('Runtime.enable');
    await send('Page.enable');

    const evaluate = async (expression) => {
      const res = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
      if (res.exceptionDetails) {
        throw new Error('页面内异常: ' + (res.exceptionDetails.exception?.description || res.exceptionDetails.text));
      }
      return res.result.value;
    };
    const waitFor = async (desc, expression, timeout = 8000) => {
      const end = Date.now() + timeout;
      let last;
      while (Date.now() < end) {
        try { last = await evaluate(expression); } catch (e) { last = undefined; }
        if (last) return last;
        await sleep(120);
      }
      throw new Error('等待超时: ' + desc + '（最后值: ' + JSON.stringify(last) + '）');
    };

    const results = [];
    const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail }); if (!ok) throw new Error('检查失败: ' + name + ' ' + (detail || '')); };

    // 1) 健康检查把状态栏刷成“在线”
    const conn = await waitFor('状态栏在线', `document.getElementById('connText').textContent`, 8000);
    check('状态栏显示在线', conn === '在线', conn);
    const mode = await evaluate(`document.getElementById('modeBadge').textContent`);
    check('模拟模式标识', mode.includes('模拟'), mode);
    const robot = await evaluate(`document.getElementById('robotBadge').textContent`);
    check('底盘在线遥测', robot.includes('在线') && robot.includes('cm'), robot);

    // 2) 打开假摄像头
    await evaluate(`document.getElementById('camBtn').click()`);
    const camOn = await waitFor('摄像头视频流出帧',
      `(() => { const v = document.getElementById('cam'); return v && v.videoWidth > 0 && getComputedStyle(v).display !== 'none'; })()`, 8000);
    check('摄像头开启并出帧', camOn === true, String(camOn));

    // 3) 看一眼（真实 canvas 取帧 → /api/vision/describe → mock 描述）
    await evaluate(`document.getElementById('lookBtn').click()`);
    const lookText = await waitFor('看一眼返回描述', `document.getElementById('replyBox').textContent.startsWith('我看到：') ? document.getElementById('replyBox').textContent : ''`, 8000);
    check('看一眼得到描述', lookText.includes('正前方'), lookText);
    const cap = await evaluate(`document.getElementById('caption').textContent`);
    check('字幕同步显示', cap.includes('正前方'), cap);

    // 4) 方向键左转 → 朝向标签更新为“左边”
    await evaluate(`document.querySelector('#dpad [data-move="left"]').click()`);
    const viewText = await waitFor('朝向更新为左边', `document.getElementById('viewLabel').textContent.includes('左边') ? document.getElementById('viewLabel').textContent : ''`, 5000);
    check('左转后朝向标签', viewText.includes('左边'), viewText);
    await sleep(1000); // 等 700ms 移动结束

    // 5) 文字提问（摄像头开着，自动带当前画面 + view=left → mock 应描述左侧绿植）
    await evaluate(`(() => { const i = document.getElementById('textInput'); i.value = '看看你左边有什么？'; document.getElementById('textForm').requestSubmit(); return true; })()`);
    const chatText = await waitFor('带图提问得到左侧描述', `document.getElementById('replyBox').textContent.includes('绿植') ? document.getElementById('replyBox').textContent : ''`, 8000);
    check('带图提问（左侧绿植）', chatText.includes('绿植'), chatText);

    // 6) 停止按钮
    await evaluate(`document.getElementById('stopBtn').click()`);
    const stopText = await waitFor('停止提示', `document.getElementById('replyBox').textContent.includes('已发送停止') ? document.getElementById('replyBox').textContent : ''`, 5000);
    check('停止按钮', stopText.includes('已发送停止'), stopText);

    // 7) 环顾四周：正前方 → 左转看左边 → 右转看右边 → 回到正前方（1C 编排，mock+模拟器）
    //    把视角重置回正前方（左转后再右转一次），再启动环顾。
    await sleep(900);
    const motionBefore = await evaluate(`fetch('/api/events?limit=500&kind=motion').then(r => r.json()).then(d => d.events.length)`);
    await evaluate(`document.getElementById('tourBtn').click()`);
    const tourDone = await waitFor('环顾四周完成', `document.getElementById('replyBox').textContent.includes('环顾结束') ? document.getElementById('replyBox').textContent : ''`, 60000);
    check('环顾四周完成', tourDone.includes('环顾结束'), tourDone);
    const motionAfter = await evaluate(`fetch('/api/events?limit=500&kind=motion').then(r => r.json()).then(d => d.events.length)`);
    check('环顾期间底盘确实收到 MOVE 指令', motionAfter >= motionBefore + 4, `before=${motionBefore} after=${motionAfter}`);
    const viewBack = await evaluate(`document.getElementById('viewLabel').textContent`);
    check('环顾结束回到正前方', viewBack.includes('正前方'), viewBack);
    const tourBtnBack = await evaluate(`document.getElementById('tourBtn').textContent + '|' + document.getElementById('micBtn').disabled`);
    check('环顾结束按钮恢复可用', tourBtnBack.includes('环顾四周') && tourBtnBack.endsWith('false'), tourBtnBack);
    await sleep(900);

    // 8) 关摄像头
    await evaluate(`document.getElementById('camBtn').click()`);
    const camOff = await waitFor('摄像头关闭', `document.getElementById('camBtn').textContent.includes('开摄像头')`, 3000);
    check('摄像头可关闭', camOff === true, String(camOff));

    check('无页面未捕获异常', errors.length === 0, errors.join(' | '));
    console.log('UI_SMOKE_OK');
    for (const r of results) console.log('  ✓ ' + r.name + (r.detail ? ' — ' + String(r.detail).slice(0, 80) : ''));
  } finally {
    try { if (ws) ws.close(); } catch (e) {}
    try { child.kill('SIGKILL'); } catch (e) {}
    await sleep(200);
    try { fs.rmSync(profile, { recursive: true, force: true }); } catch (e) {}
  }
}

main().catch((e) => { console.error('UI_SMOKE_FAIL:', e.message); process.exit(1); });
