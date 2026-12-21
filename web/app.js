/* 变形金刚 · 第一阶段 手机端“脸与感官”
 * 浏览器负责：摄像头取景 / 麦克风拾音 / 喇叭播放 / 屏幕表情；
 * 电脑端大脑负责：理解、回答、决策。所有重活都在 /api/* 后面。
 */
(function () {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const el = {
    connDot: $('connDot'), connText: $('connText'), modeBadge: $('modeBadge'), robotBadge: $('robotBadge'),
    face: $('face'), caption: $('caption'), cam: $('cam'), camHint: $('camHint'), snap: $('snap'),
    replyBox: $('replyBox'), micBtn: $('micBtn'), lookBtn: $('lookBtn'), tourBtn: $('tourBtn'), stopBtn: $('stopBtn'),
    camBtn: $('camBtn'), wakeBtn: $('wakeBtn'), viewLabel: $('viewLabel'), speechHint: $('speechHint'),
    textForm: $('textForm'), textInput: $('textInput')
  };
  const VIEW_LABEL = { front: '正前方', left: '左边', back: '身后', right: '右边' };
  const VIEW_ORDER = ['front', 'left', 'back', 'right'];

  const state = {
    health: null, online: false, busy: false, expr: 'idle', exprTimer: null,
    camReady: false, stream: null, yaw: 0, view: 'front',
    wakeLock: null, wakeWanted: false,
    touring: false, tourAbort: false,
    listening: false, recognition: null, recorder: null,
    ttsAudio: null, speaking: false
  };

  // ---------- 小工具 ----------
  function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

  function setExpr(name, revertMs) {
    state.expr = name;
    el.face.dataset.expr = name;
    if (state.exprTimer) { clearTimeout(state.exprTimer); state.exprTimer = null; }
    if (revertMs) {
      state.exprTimer = setTimeout(() => {
        if (!state.speaking && state.expr === name) setExpr('idle');
      }, revertMs);
    }
  }

  function showReply(text) {
    el.replyBox.textContent = text;
    el.caption.textContent = text;
  }

  function showError(msg) {
    el.replyBox.textContent = '⚠ ' + msg;
    el.caption.textContent = msg;
  }

  function showHeard(text) {
    el.replyBox.textContent = '你：' + text;
    el.caption.textContent = '「' + text + '」';
  }

  async function api(path, opts) {
    opts = opts || {};
    const init = { method: opts.method || 'GET', headers: Object.assign({}, opts.headers || {}) };
    if (opts.json !== undefined) {
      init.method = 'POST';
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.json);
    }
    if (opts.body !== undefined) { init.method = opts.method || 'POST'; init.body = opts.body; }
    let resp;
    try { resp = await fetch(path, init); }
    catch (e) { throw new Error('连不上大脑（' + e.message + '）'); }
    const ct = resp.headers.get('content-type') || '';
    let data = null;
    if (ct.indexOf('application/json') >= 0) { data = await resp.json(); } else { data = await resp.blob(); }
    if (!resp.ok) {
      const msg = (data && data.error) ? data.error : ('HTTP ' + resp.status);
      const err = new Error(msg); err.status = resp.status; err.kind = data && data.kind;
      throw err;
    }
    return data;
  }

  function updateControls() {
    // state.busy 表示“有一次提问/看一眼请求正在进行”；state.touring 表示“环顾流程进行中”。
    // 两者分开，否则环顾自己的 ask() 会被自己设置的 busy 挡掉。
    const lock = state.busy || state.touring;
    [el.micBtn, el.lookBtn].forEach((b) => { b.disabled = lock; });
    // 环顾进行中，“环顾四周/结束环顾”按钮保持可点，方便中途结束；其余时候随 busy 禁用。
    el.tourBtn.disabled = state.busy && !state.touring;
    document.querySelectorAll('#dpad [data-move]').forEach((b) => {
      if (b.dataset.move !== 'stop') b.disabled = lock;
    });
  }

  function setBusy(busy) {
    state.busy = busy;
    updateControls();
  }

  // ---------- 健康检查 / 状态栏 ----------
  let healthTimer = null;
  async function refreshHealth() {
    try {
      const h = await api('/api/health');
      state.health = h; state.online = true;
      el.connDot.className = 'dot online'; el.connText.textContent = '在线';
      el.modeBadge.textContent = h.llm.mock ? '大脑：模拟模式' : ('大脑：' + h.llm.model);
      const r = h.robot || {}, t = r.telemetry || {};
      if (r.connected) {
        let s = '底盘：在线';
        if (t.distance_cm !== null && t.distance_cm !== undefined) s += ' · ' + Math.round(t.distance_cm) + 'cm';
        if (t.battery !== null && t.battery !== undefined) s += ' · ' + Math.round(t.battery) + '%';
        if (t.moving) s += ' · 移动中';
        el.robotBadge.textContent = s;
      } else {
        el.robotBadge.textContent = '底盘：未连接';
      }
      const map = { browser: '浏览器语音', deepseek: 'DeepSeek 语音' };
      el.speechHint.textContent = '听/说：' + (map[h.speech.asr] || h.speech.asr) + ' / ' + (map[h.speech.tts] || h.speech.tts);
    } catch (e) {
      state.online = false;
      el.connDot.className = 'dot error'; el.connText.textContent = '大脑离线';
      el.modeBadge.textContent = '大脑：—'; el.robotBadge.textContent = '底盘：—';
      el.speechHint.textContent = '';
    }
  }

  // ---------- 说话（TTS） ----------
  async function speak(text) {
    if (!text) return;
    if (state.ttsAudio) { try { state.ttsAudio.pause(); } catch (e) {} state.ttsAudio = null; }
    try { if (window.speechSynthesis) window.speechSynthesis.cancel(); } catch (e) {}
    const speech = state.health && state.health.speech;
    if (speech && speech.tts === 'deepseek') {
      state.speaking = true; setExpr('speaking');
      let url = '';
      try {
        const blob = await api('/api/tts', { json: { text: text } });
        url = URL.createObjectURL(blob);
        const audio = new Audio(url);
        state.ttsAudio = audio;
        await new Promise((resolve) => {
          let done = false;
          const finish = () => {
            if (done) return; done = true;
            state.speaking = false;
            URL.revokeObjectURL(url);
            if (state.ttsAudio === audio) state.ttsAudio = null;
            if (!state.listening && state.expr === 'speaking') setExpr('idle');
            resolve();
          };
          audio.onended = finish; audio.onerror = finish;
          audio.play().catch(finish);
        });
      } catch (e) {
        if (url) URL.revokeObjectURL(url);
        state.speaking = false; setExpr('idle');
        el.replyBox.textContent += '\n⚠ 语音合成失败：' + e.message;
      }
      return;
    }
    if ('speechSynthesis' in window) {
      try {
        const synth = window.speechSynthesis;
        const u = new SpeechSynthesisUtterance(text);
        u.lang = 'zh-CN'; u.rate = 1.05;
        const voices = synth.getVoices() || [];
        const zh = voices.find((v) => /zh[-_]CN|zh-Hans|Chinese/i.test((v.lang || '') + ' ' + (v.name || '')));
        if (zh) u.voice = zh;
        u.onstart = () => { state.speaking = true; setExpr('speaking'); };
        u.onend = () => { state.speaking = false; if (!state.listening && state.expr === 'speaking') setExpr('idle'); };
        u.onerror = () => { state.speaking = false; if (!state.listening && state.expr === 'speaking') setExpr('idle'); };
        synth.cancel(); synth.speak(u);
      } catch (e) { /* 忽略：文字仍已显示 */ }
    }
  }

  async function waitSpeechSettled(timeoutMs) {
    const t0 = Date.now();
    await sleep(200);
    while (Date.now() - t0 < timeoutMs &&
           (state.speaking || (window.speechSynthesis && window.speechSynthesis.speaking))) {
      await sleep(150);
    }
  }

  // ---------- 摄像头（眼） ----------
  async function ensureCamera() {
    if (state.camReady) return true;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      showError('这个浏览器不支持摄像头。手机在局域网使用时需要 https（见 README 的自签证书步骤）。');
      return false;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: 'environment' }, width: { ideal: 640 }, height: { ideal: 480 } },
        audio: false
      });
      state.stream = stream;
      el.cam.srcObject = stream;
      try { await el.cam.play(); } catch (e) {}
      state.camReady = true;
      el.cam.style.display = 'block';
      el.camHint.style.display = 'none';
      el.camBtn.textContent = '📷 关摄像头';
      el.camBtn.classList.add('active');
      return true;
    } catch (e) {
      showError('打不开摄像头：' + e.message);
      return false;
    }
  }

  function stopCamera() {
    if (state.stream) { try { state.stream.getTracks().forEach((t) => t.stop()); } catch (e) {} }
    state.stream = null; state.camReady = false;
    el.cam.srcObject = null; el.cam.style.display = 'none';
    el.camHint.style.display = 'block';
    el.camBtn.textContent = '📷 开摄像头';
    el.camBtn.classList.remove('active');
  }

  function captureFrame() {
    const v = el.cam, c = el.snap, w = 640, h = 480;
    c.width = w; c.height = h;
    const ctx = c.getContext('2d');
    const vw = v.videoWidth || 640, vh = v.videoHeight || 480;
    const scale = Math.max(w / vw, h / vh);
    const sw = w / scale, sh = h / scale;
    ctx.drawImage(v, (vw - sw) / 2, (vh - sh) / 2, sw, sh, 0, 0, w, h);
    const dataUrl = c.toDataURL('image/jpeg', 0.72);
    return dataUrl.indexOf(',') >= 0 ? dataUrl.split(',')[1] : '';
  }

  // ---------- 屏幕常亮（旧手机当脸时需要；Wake Lock API 需要 HTTPS 或 localhost） ----------
  async function acquireWakeLock() {
    if (!('wakeLock' in navigator)) throw new Error('这个浏览器不支持屏幕常亮（需要 HTTPS 或 localhost）');
    state.wakeLock = await navigator.wakeLock.request('screen');
    state.wakeWanted = true;
    el.wakeBtn.textContent = '☀ 常亮：开';
    el.wakeBtn.classList.add('active');
    const lock = state.wakeLock;
    lock.addEventListener('release', () => {
      if (state.wakeLock === lock) state.wakeLock = null;
      if (!state.wakeWanted) {
        el.wakeBtn.textContent = '☀ 常亮';
        el.wakeBtn.classList.remove('active');
      }
    });
  }

  async function toggleWakeLock() {
    if (state.wakeWanted || state.wakeLock) {
      state.wakeWanted = false;
      const lock = state.wakeLock;
      state.wakeLock = null;
      if (lock) { try { await lock.release(); } catch (e) {} }
      el.wakeBtn.textContent = '☀ 常亮';
      el.wakeBtn.classList.remove('active');
      return;
    }
    try { await acquireWakeLock(); }
    catch (e) { state.wakeWanted = false; showError('无法保持常亮：' + e.message); }
  }

  // ---------- 提问（听 + 看 → 电脑思考 → 说 + 表情） ----------
  async function ask(question) {
    if (state.busy) return;
    state.busy = true; setBusy(true);
    try {
      const payload = { text: question || '', view: state.view };
      if (state.camReady) {
        if (!el.cam.videoWidth) await sleep(300);
        const b64 = captureFrame();
        if (b64) payload.image = b64;
      }
      if (!payload.text && !payload.image) { showError('说点什么，或先打开摄像头。'); setExpr('idle'); return false; }
      setExpr('thinking'); el.caption.textContent = '…';
      const res = await api('/api/chat', { json: payload });
      showReply(res.reply);
      setExpr('happy', 900);
      speak(res.reply);
      return true;
    } catch (e) {
      setExpr('error', 2500); showError(e.message);
      return false;
    } finally {
      state.busy = false; setBusy(false);
    }
  }

  // ---------- 看一眼（纯视觉描述） ----------
  async function lookOnce() {
    if (state.busy) return;
    if (!(await ensureCamera())) return;
    state.busy = true; setBusy(true);
    try {
      if (!el.cam.videoWidth) await sleep(300);
      const b64 = captureFrame();
      setExpr('curious');
      const res = await api('/api/vision/describe', { json: { image: b64, view: state.view } });
      showReply('我看到：' + res.description);
      speak(res.description);
    } catch (e) {
      setExpr('error', 2500); showError(e.message);
    } finally {
      state.busy = false; setBusy(false);
    }
  }

  // ---------- 轮子（手脚） ----------
  function updateView(delta) {
    state.yaw = ((state.yaw + delta) % 4 + 4) % 4;
    state.view = VIEW_ORDER[state.yaw];
    el.viewLabel.textContent = '当前朝向：' + VIEW_LABEL[state.view];
  }

  async function moveTo(linear, angular, duration_ms) {
    const res = await api('/api/robot/move', { json: { linear: linear, angular: angular, duration_ms: duration_ms } });
    if (res.command !== 'STOP') setExpr('moving', duration_ms + 250);
    return res;
  }

  async function stopAll() {
    state.tourAbort = true;
    try { await api('/api/robot/stop', { json: {} }); }
    catch (e) { showError('停止指令发送失败：' + e.message); }
    try { if (window.speechSynthesis) window.speechSynthesis.cancel(); } catch (e) {}
    if (state.ttsAudio) { try { state.ttsAudio.pause(); } catch (e) {} state.ttsAudio = null; }
    state.speaking = false;
    if (!state.listening) setExpr('idle');
    el.replyBox.textContent = '已发送停止（STOP）。';
  }

  // ---------- 环顾四周：移动 → 停下 → 取景 → 理解 → 回答（1C） ----------
  async function tour() {
    if (state.touring) { state.tourAbort = true; return; }
    if (state.busy) return;
    if (!(await ensureCamera())) return;
    const h = state.health;
    if (!h || !h.robot || !h.robot.connected) {
      showError('底盘未连接：环顾四周需要轮子。请先启动模拟器（tools/sim_esp32.py）或连接 ESP32。');
      setExpr('error', 2500);
      return;
    }
    state.touring = true; state.tourAbort = false;
    // 以当前朝向作为本轮“正前方”的基准，重新计数四分之一圈，避免手动转过之后标签错位。
    state.yaw = 0; state.view = 'front';
    el.viewLabel.textContent = '当前朝向：正前方';
    el.tourBtn.textContent = '⏹ 结束环顾';
    updateControls();
    try {
      await tourStep('看看你正前方看到了什么？');
      if (await tourTurn(+1)) await tourStep('你已经转到左边了。看看你左边看到了什么？');
      if (await tourTurn(-2)) await tourStep('你已经转到右边了。看看你右边看到了什么？');
      await tourTurn(+1); // 回到正前方
      if (!state.tourAbort) { el.replyBox.textContent = '环顾结束，已回到正前方。'; el.caption.textContent = '环顾结束，回到正前方。'; }
    } catch (e) {
      showError('环顾中断：' + e.message);
    } finally {
      state.touring = false;
      el.tourBtn.textContent = '🔄 环顾四周';
      updateControls();
      try { await api('/api/robot/stop', { json: {} }); } catch (e) {}
    }
  }

  async function tourStep(question) {
    if (state.tourAbort) throw new Error('已手动停止');
    const ok = await ask(question);
    if (!ok) throw new Error('提问失败');
    if (state.tourAbort) throw new Error('已手动停止');
    await waitSpeechSettled(5000);
  }

  async function tourTurn(turns) {
    if (state.tourAbort) return false;
    const dir = turns > 0 ? 1 : -1;
    for (let i = 0; i < Math.abs(turns); i++) {
      if (state.tourAbort) return false;
      await moveTo(0, 0.25 * dir, 600);
      updateView(dir);
      await sleep(900);
    }
    return !state.tourAbort;
  }

  // ---------- 麦克风：DeepSeek ASR（服务端，PCM→WAV）或浏览器识别 ----------
  function mergeFloat32(chunks) {
    const len = chunks.reduce((a, c) => a + c.length, 0);
    const out = new Float32Array(len);
    let off = 0;
    for (const c of chunks) { out.set(c, off); off += c.length; }
    return out;
  }

  function resampleTo16k(input, inRate) {
    if (inRate === 16000) return input;
    const ratio = inRate / 16000;
    const outLen = Math.max(1, Math.round(input.length / ratio));
    const out = new Float32Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const pos = i * ratio;
      const i0 = Math.floor(pos);
      const i1 = Math.min(input.length - 1, i0 + 1);
      const frac = pos - i0;
      out[i] = (input[i0] || 0) * (1 - frac) + (input[i1] || 0) * frac;
    }
    return out;
  }

  function encodeWav16k(samples) {
    const rate = 16000;
    const buf = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buf);
    const writeStr = (off, s) => { for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i)); };
    writeStr(0, 'RIFF'); view.setUint32(4, 36 + samples.length * 2, true); writeStr(8, 'WAVE');
    writeStr(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
    writeStr(36, 'data'); view.setUint32(40, samples.length * 2, true);
    for (let i = 0; i < samples.length; i++) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
    }
    return new Blob([view], { type: 'audio/wav' });
  }

  async function startPcmRecording() {
    try {
      el.caption.textContent = '正在打开麦克风…';
      const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true }, video: false });
      const AC = window.AudioContext || window.webkitAudioContext;
      const ctx = new AC();
      // 移动端浏览器（尤其 iOS/Safari）常把新建的 AudioContext 挂起，需要在用户手势内恢复，否则收不到音频帧。
      // 不 await：个别环境（如无头/无音频输出设备）resume() 可能长期不 settle，不能因此卡住录音状态机。
      try { if (ctx.state === 'suspended') { ctx.resume().catch(() => {}); } } catch (e) {}
      const src = ctx.createMediaStreamSource(stream);
      const proc = ctx.createScriptProcessor(4096, 1, 1);
      const chunks = [];
      proc.onaudioprocess = (ev) => { chunks.push(new Float32Array(ev.inputBuffer.getChannelData(0))); };
      src.connect(proc); proc.connect(ctx.destination);
      state.recorder = { stream: stream, ctx: ctx, src: src, proc: proc, chunks: chunks, sampleRate: ctx.sampleRate };
      state.listening = true;
      el.micBtn.classList.add('listening'); el.micBtn.textContent = '🎙 正在录音…（点一下发送）';
      setExpr('listening');
    } catch (e) {
      showError('打不开麦克风：' + e.message);
    }
  }

  async function stopPcmRecording() {
    const r = state.recorder; if (!r) return;
    state.recorder = null;
    try { r.proc.disconnect(); r.src.disconnect(); r.stream.getTracks().forEach((t) => t.stop()); } catch (e) {}
    try { await r.ctx.close(); } catch (e) {}
    state.listening = false;
    el.micBtn.classList.remove('listening'); el.micBtn.textContent = '🎤 说话';
    const pcm = resampleTo16k(mergeFloat32(r.chunks), r.sampleRate);
    if (pcm.length < 1600) { el.replyBox.textContent = '录音太短了，再说一次吧。'; setExpr('idle'); return; }
    const wav = encodeWav16k(pcm);
    setExpr('thinking'); el.caption.textContent = '识别中…';
    try {
      const res = await api('/api/asr', { method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: wav });
      const text = (res.text || '').trim();
      if (!text) { el.replyBox.textContent = '没听清，再说一次吧。'; setExpr('idle'); return; }
      showHeard(text);
      await ask(text);
    } catch (e) {
      setExpr('error', 2500); showError('语音识别失败：' + e.message);
    }
  }

  async function onMic() {
    if (state.listening) {
      if (state.recorder) { await stopPcmRecording(); }
      else if (state.recognition) { try { state.recognition.stop(); } catch (e) {} }
      return;
    }
    if (state.touring) { showError('正在环顾，先停一下。'); return; }
    const h = state.health;
    if (!h) { showError('大脑离线，无法语音输入。'); return; }
    if (h.speech.asr === 'deepseek') { await startPcmRecording(); return; }
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      el.replyBox.textContent = '这个浏览器不支持语音识别。请直接输入文字，或换用 Chrome / Safari（DeepSeek ASR 模式不依赖浏览器识别）。';
      return;
    }
    const rec = new SR();
    state.recognition = rec;
    rec.lang = 'zh-CN'; rec.interimResults = false; rec.maxAlternatives = 1; rec.continuous = false;
    rec.onstart = () => {
      state.listening = true;
      el.micBtn.classList.add('listening'); el.micBtn.textContent = '🎙 在听…（点一下结束）';
      setExpr('listening');
    };
    rec.onresult = (ev) => {
      let text = '';
      for (let i = ev.resultIndex; i < ev.results.length; i++) text += ev.results[i][0].transcript;
      text = text.trim();
      if (text) { showHeard(text); ask(text); }
    };
    rec.onerror = (ev) => {
      if (ev.error === 'aborted') return;
      const hints = {
        'not-allowed': '麦克风权限被拒绝：请在浏览器地址栏允许麦克风后重试',
        'service-not-allowed': '浏览器拒绝了语音识别服务：请检查麦克风权限，或直接输入文字',
        'no-speech': '没有听到声音，再说一次吧',
        'audio-capture': '没有找到可用的麦克风',
        'network': '浏览器语音识别需要网络；当前不可用，可直接输入文字，或改用服务端语音',
        'language-not-supported': '这个浏览器不支持中文语音识别'
      };
      showError(hints[ev.error] || ('语音识别出错：' + ev.error));
    };
    rec.onend = () => {
      if (state.recognition !== rec) return;
      state.listening = false; state.recognition = null;
      el.micBtn.classList.remove('listening'); el.micBtn.textContent = '🎤 说话';
      if (state.expr === 'listening') setExpr('idle');
    };
    try { rec.start(); } catch (e) { showError('无法启动语音识别：' + e.message); }
  }

  // ---------- 事件绑定 ----------
  el.micBtn.addEventListener('click', onMic);
  el.lookBtn.addEventListener('click', lookOnce);
  el.tourBtn.addEventListener('click', tour);
  el.stopBtn.addEventListener('click', stopAll);
  el.camBtn.addEventListener('click', async () => { if (state.camReady) stopCamera(); else await ensureCamera(); });
  el.wakeBtn.addEventListener('click', toggleWakeLock);
  el.textForm.addEventListener('submit', (ev) => {
    ev.preventDefault();
    const t = el.textInput.value.trim();
    if (!t) return;
    el.textInput.value = '';
    showHeard(t);
    ask(t);
  });
  document.querySelectorAll('#dpad [data-move]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const kind = btn.dataset.move;
      if (kind === 'stop') { stopAll(); return; }
      if (state.touring || state.busy) return;
      try {
        if (kind === 'left') { await moveTo(0, 0.25, 700); updateView(+1); }
        else if (kind === 'right') { await moveTo(0, -0.25, 700); updateView(-1); }
        else if (kind === 'forward') await moveTo(0.15, 0, 800);
        else if (kind === 'backward') await moveTo(-0.12, 0, 800);
      } catch (e) { setExpr('error', 2000); showError('移动失败：' + e.message); }
    });
  });
  window.addEventListener('beforeunload', () => {
    if (state.stream) { try { state.stream.getTracks().forEach((t) => t.stop()); } catch (e) {} }
    if (state.wakeLock) { try { state.wakeLock.release(); } catch (e) {} }
  });
  document.addEventListener('visibilitychange', () => {
    // 切回前台时若用户已打开“常亮”，Wake Lock 可能已被系统释放，需要重新申请。
    if (document.visibilityState === 'visible' && state.wakeWanted && !state.wakeLock) {
      acquireWakeLock().catch(() => {});
    }
  });

  // ---------- 启动 ----------
  window.__agentState = state; // 调试/自动化冒烟用的只读观察口（不参与业务逻辑）
  setExpr('idle');
  refreshHealth();
  healthTimer = setInterval(refreshHealth, 2000);
  try { if (window.speechSynthesis) window.speechSynthesis.getVoices(); } catch (e) {}
})();
