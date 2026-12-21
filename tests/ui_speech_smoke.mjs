// 无头浏览器“服务端语音分支”冒烟测试（可选开发工具，不参与 unittest）
// 目的：在没有官方 DeepSeek API key、不产生官方费用的情况下，验证网页端走
//   LLM_PROVIDER=openai-compatible + ASR_PROVIDER=deepseek + TTS_PROVIDER=deepseek
// 的完整代码路径：点麦录音(PCM→WAV) → POST /api/asr → 文字 → /api/chat → /api/tts → <audio> 播放 → 表情回到 idle。
// 需要先用 tools/fake_upstream.py 起本地假上游（它按真 DeepSeek 工具的协议应答，但内容是固定的假数据）。
//
// 用法：
//   python3 tools/fake_upstream.py --port 8770 --quiet &
//   ./scripts/run_sim.sh --port 3399 --quiet &
//   BRAIN_PORT=8799 ESP32_PORT=3399 LLM_PROVIDER=openai-compatible LLM_API_KEY=fake-key \
//     LLM_BASE_URL=http://127.0.0.1:8770 LLM_MODEL=DeepSeek-V4.1-Flash \
//     ASR_PROVIDER=deepseek TTS_PROVIDER=deepseek BRAIN_DB=/tmp/speech.sqlite3 ./scripts/run_brain.sh &
//   node tests/ui_speech_smoke.mjs http://127.0.0.1:8799/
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
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'agent-robot-speech-'));
  const child = spawn(EDGE, [
    '--headless=new', '--no-sandbox', '--disable-gpu', '--disable-software-rasterizer',
    '--no-first-run', '--hide-scrollbars', '--mute-audio',
    '--remote-debugging-port=' + cdpPort, '--remote-allow-origins=*', '--user-data-dir=' + profile,
    '--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream',
    ...(process.env.FAKE_AUDIO_FILE ? ['--use-file-for-fake-audio-capture=' + process.env.FAKE_AUDIO_FILE] : []),
    ...(process.env.EDGE_EXTRA_FLAGS ? process.env.EDGE_EXTRA_FLAGS.split(' ').filter(Boolean) : []),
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
    const waitFor = async (desc, expression, timeout = 10000) => {
      const end = Date.now() + timeout; let last;
      while (Date.now() < end) {
        try { last = await evaluate(expression); } catch (e) { last = undefined; }
        if (last) return last;
        await sleep(120);
      }
      throw new Error('等待超时: ' + desc + '（最后值: ' + JSON.stringify(last) + '）');
    };
    const results = [];
    const check = (name, ok, detail) => { results.push({ name, ok: !!ok, detail }); if (!ok) throw new Error('检查失败: ' + name + ' ' + (detail || '')); };

    // 1) 状态栏：真实模型名（非模拟）+ 服务端语音标识
    const conn = await waitFor('状态栏在线', `document.getElementById('connText').textContent`, 8000);
    check('状态栏在线', conn === '在线', conn);
    const mode = await evaluate(`document.getElementById('modeBadge').textContent`);
    check('大脑显示真实模型而非模拟模式', !mode.includes('模拟') && mode.includes('DeepSeek'), mode);
    const speech = await waitFor('语音提示为 DeepSeek 服务端', `(() => { const t = document.getElementById('speechHint').textContent; return t.includes('DeepSeek 语音 / DeepSeek 语音') ? t : ''; })()`, 6000);
    check('语音走 DeepSeek 服务端分支', speech.includes('DeepSeek 语音'), speech);

    // 本机无头 Edge 的 getUserMedia({audio:true}) 会一直挂起（环境限制，非页面代码问题）。
    // 测试里只替换“麦克风硬件”这一层：用 WebAudio 振荡器 + MediaStreamDestination 造一个真实 MediaStream，
    // 页面里的 PCM 采集、重采样、WAV 编码、上传 /api/asr 等代码路径仍全部真实执行。
    const audioState = await evaluate(`(async () => { const C = window.AudioContext || window.webkitAudioContext; const ctx = new C(); const before = ctx.state; try { await Promise.race([ctx.resume(), new Promise(r => setTimeout(r, 1500))]); } catch (e) {} const after = ctx.state; ctx.close().catch(()=>{}); return before + '→' + after; })()`);
    if (process.env.UI_DEBUG) console.log('DIAG AudioContext state:', audioState);
    await evaluate(`(() => {
      const md = navigator.mediaDevices;
      const orig = md.getUserMedia ? md.getUserMedia.bind(md) : null;
      md.getUserMedia = async (constraints) => {
        if (constraints && constraints.audio) {
          const C = window.AudioContext || window.webkitAudioContext;
          const ctx = new C(); ctx.resume().catch(() => {});
          const osc = ctx.createOscillator(); osc.frequency.value = 440;
          const gain = ctx.createGain(); gain.gain.value = 0.25;
          const dest = ctx.createMediaStreamDestination();
          osc.connect(gain); gain.connect(dest); osc.start();
          window.__fakeAudio = { ctx: ctx, osc: osc };
          return dest.stream;
        }
        if (orig) return orig(constraints);
        throw new Error('mediaDevices unavailable');
      };
      return true;
    })()`);

    // 2) 点击麦克风开始 PCM 录音 → 再点结束 → /api/asr → 自动提问 → 回复 → /api/tts 播放 → 表情回 idle
    await evaluate(`document.getElementById('micBtn').click()`);
    await sleep(1500);
    const diag1 = await evaluate(`JSON.stringify({mic: document.getElementById('micBtn').textContent, disabled: document.getElementById('micBtn').disabled, caption: document.getElementById('caption').textContent.slice(0, 60), reply: document.getElementById('replyBox').textContent.slice(0, 80), expr: document.getElementById('face').dataset.expr, speech: window.__agentState && window.__agentState.health && window.__agentState.health.speech, listening: window.__agentState && window.__agentState.listening, hasRecorder: !!(window.__agentState && window.__agentState.recorder), busy: window.__agentState && window.__agentState.busy})`);
    if (process.env.UI_DEBUG) console.log('DIAG after mic click:', diag1);
    const listening = await waitFor('进入录音状态', `(() => { const b = document.getElementById('micBtn'); return b.classList.contains('listening') && document.getElementById('face').dataset.expr === 'listening'; })()`, 5000);
    check('点击后进入录音状态（表情 listening）', listening === true, String(listening));
    await sleep(1500); // 让假麦克风产生足够多 PCM 帧（>0.1s）
    await evaluate(`document.getElementById('micBtn').click()`);
    const reply = await waitFor('ASR → 对话 → TTS 完成并显示回复', `(() => { const t = document.getElementById('replyBox').textContent; return t.includes('假上游') ? t : ''; })()`, 15000);
    check('录音→ASR→对话→回复', reply.includes('给我看看你左边有什么'), reply);
    const idleAgain = await waitFor('TTS 播放结束后表情回到 idle', `document.getElementById('face').dataset.expr === 'idle'`, 6000);
    check('TTS 播放完回到 idle', idleAgain === true, String(idleAgain));
    const micBack = await evaluate(`document.getElementById('micBtn').textContent + '|' + document.getElementById('micBtn').classList.contains('listening')`);
    check('录音按钮复位', micBack.includes('说话') && micBack.endsWith('false'), micBack);

    // 3) 服务端事件证据：ASR 来源、TTS 合成
    const heardMeta = await evaluate(`fetch('/api/events?limit=100&kind=heard').then(r => r.json()).then(d => d.events.map(e => ({c: e.content, s: e.meta && e.meta.source})))`);
    check('事件中有 asr_deepseek 来源的 heard', heardMeta.some((e) => e.s === 'asr_deepseek' && e.c === '给我看看你左边有什么'), JSON.stringify(heardMeta).slice(0, 160));
    const ttsCount1 = await evaluate(`fetch('/api/events?limit=200&kind=tts_spoken').then(r => r.json()).then(d => d.events.length)`);
    check('服务端记录了 TTS 合成事件', ttsCount1 >= 1, 'tts_spoken=' + ttsCount1);

    // 4) 摄像头 → 看一眼：视觉分支 + TTS（服务端）也走通
    await evaluate(`document.getElementById('camBtn').click()`);
    await waitFor('假摄像头出帧', `(() => { const v = document.getElementById('cam'); return v && v.videoWidth > 0 && getComputedStyle(v).display !== 'none'; })()`, 8000);
    await evaluate(`document.getElementById('lookBtn').click()`);
    const looked = await waitFor('看一眼返回视觉描述', `(() => { const t = document.getElementById('replyBox').textContent; return t.startsWith('我看到：') && t.includes('假上游视觉') ? t : ''; })()`, 12000);
    check('看一眼（deepseek 视觉分支）', looked.includes('假上游视觉'), looked);
    const ttsCount2 = await waitFor('看一眼后 TTS 合成事件增加', `fetch('/api/events?limit=200&kind=tts_spoken').then(r => r.json()).then(d => d.events.length >= ${ttsCount1 + 1} ? d.events.length : 0)`, 8000);
    check('看一眼触发服务端 TTS', ttsCount2 >= ttsCount1 + 1, `before=${ttsCount1} after=${ttsCount2}`);
    await evaluate(`document.getElementById('camBtn').click()`);

    check('无页面未捕获异常', errors.length === 0, errors.join(' | '));
    console.log('UI_SPEECH_SMOKE_OK');
    for (const r of results) console.log('  ✓ ' + r.name + (r.detail ? ' — ' + String(r.detail).slice(0, 90) : ''));
  } finally {
    try { if (ws) ws.close(); } catch (e) {}
    try { child.kill('SIGKILL'); } catch (e) {}
    await sleep(200);
    try { fs.rmSync(profile, { recursive: true, force: true }); } catch (e) {}
  }
}

main().catch((e) => { console.error('UI_SPEECH_SMOKE_FAIL:', e.message); process.exit(1); });
