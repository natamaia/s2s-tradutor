let ws = null;
let audioCtx = null;
let mediaStream = null;
let gainNode = null;
let workletNode = null;

async function stopCapture() {
  if (workletNode) {
    try { workletNode.disconnect(); } catch (_) {}
    workletNode = null;
  }
  if (gainNode) {
    try { gainNode.disconnect(); } catch (_) {}
    gainNode = null;
  }
  if (mediaStream) {
    for (const track of mediaStream.getTracks()) {
      track.stop();
    }
    mediaStream = null;
  }
  if (audioCtx) {
    try { await audioCtx.close(); } catch (_) {}
    audioCtx = null;
  }
  if (ws) {
    try {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ cmd: 'stop' }));
      }
      ws.close();
    } catch (_) {}
    ws = null;
  }
}

async function startCapture({ streamId, wsUrl, volume }) {
  await stopCapture();

  ws = new WebSocket(wsUrl);
  ws.binaryType = 'arraybuffer';

  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('Timeout conectando ao WebSocket local')), 4000);
    ws.onopen = () => {
      clearTimeout(timer);
      resolve();
    };
    ws.onerror = () => {
      clearTimeout(timer);
      reject(new Error('Falha ao conectar em ' + wsUrl + ' (o binário Go está rodando?)'));
    };
  });

  ws.onmessage = (event) => {
    if (typeof event.data !== 'string') return;
    try {
      const msg = JSON.parse(event.data);
      if (msg.type === 'subtitle') {
        chrome.runtime.sendMessage({ type: 'SUBTITLE_EVENT', data: msg });
      } else if (msg.type === 'error') {
        chrome.runtime.sendMessage({ type: 'CAPTURE_ERROR', message: msg.message });
      }
    } catch (_) {}
  };

  ws.onclose = () => {
    chrome.runtime.sendMessage({ type: 'WS_CLOSED' });
  };

  mediaStream = await navigator.mediaDevices.getUserMedia({
    audio: {
      mandatory: {
        chromeMediaSource: 'tab',
        chromeMediaSourceId: streamId
      }
    },
    video: false
  });

  audioCtx = new AudioContext({ sampleRate: 16000 });
  await audioCtx.audioWorklet.addModule('worklet.js');

  const source = audioCtx.createMediaStreamSource(mediaStream);
  workletNode = new AudioWorkletNode(audioCtx, 'pcm-processor');
  gainNode = audioCtx.createGain();
  gainNode.gain.value = typeof volume === 'number' ? volume : 0.0;

  workletNode.port.onmessage = (ev) => {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(ev.data);
    }
  };

  source.connect(workletNode);
  source.connect(gainNode);
  gainNode.connect(audioCtx.destination);
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  (async () => {
    if (message.type === 'OFFSCREEN_START') {
      try {
        await startCapture(message);
        sendResponse({ ok: true });
      } catch (err) {
        await stopCapture();
        sendResponse({ ok: false, error: err.message });
      }
      return;
    }
    if (message.type === 'OFFSCREEN_STOP') {
      await stopCapture();
      sendResponse({ ok: true });
      return;
    }
    if (message.type === 'OFFSCREEN_VOLUME') {
      if (gainNode && audioCtx) {
        gainNode.gain.setValueAtTime(message.volume, audioCtx.currentTime);
      }
      sendResponse({ ok: true });
      return;
    }
    if (message.type === 'OFFSCREEN_SYNC_TIME') {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({
          cmd: 'sync_time',
          time: message.time,
          paused: message.paused,
          clear: Boolean(message.clear)
        }));
      }
      sendResponse({ ok: true });
    }
  })();
  return true;
});
