const startBtn = document.getElementById('startBtn');
const stopBtn = document.getElementById('stopBtn');
const infoEl = document.getElementById('info');

let ws = null;
let audioCtx = null;
let mediaStream = null;
let workletNode = null;

async function stopCapture() {
  if (workletNode) {
    try { workletNode.disconnect(); } catch (_) {}
    workletNode = null;
  }
  if (mediaStream) {
    for (const t of mediaStream.getTracks()) t.stop();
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
  startBtn.disabled = false;
  stopBtn.disabled = true;
}

startBtn.addEventListener('click', async () => {
  await stopCapture();
  try {
    const saved = await browser.storage.local.get('wsUrl');
    const wsUrl = saved.wsUrl || 'ws://127.0.0.1:8080/ws';

    mediaStream = await navigator.mediaDevices.getDisplayMedia({ audio: true, video: true });
    for (const vt of mediaStream.getVideoTracks()) {
      vt.stop();
      mediaStream.removeTrack(vt);
    }
    if (mediaStream.getAudioTracks().length === 0) {
      throw new Error('O Firefox/Portal Linux não forneceu faixa de áudio. Use o modo PipeWire no popup da extensão.');
    }

    ws = new WebSocket(wsUrl);
    ws.binaryType = 'arraybuffer';
    await new Promise((resolve, reject) => {
      ws.onopen = resolve;
      ws.onerror = () => reject(new Error('Falha ao conectar em ' + wsUrl));
    });

    ws.onmessage = async (event) => {
      if (typeof event.data !== 'string') return;
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'subtitle') {
          await browser.runtime.sendMessage({ type: 'SUBTITLE_EVENT', data: msg });
        }
      } catch (_) {}
    };

    audioCtx = new AudioContext({ sampleRate: 16000 });
    await audioCtx.audioWorklet.addModule('worklet.js');

    const source = audioCtx.createMediaStreamSource(mediaStream);
    workletNode = new AudioWorkletNode(audioCtx, 'pcm-processor');
    workletNode.port.onmessage = (ev) => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(ev.data);
      }
    };
    source.connect(workletNode);

    startBtn.disabled = true;
    stopBtn.disabled = false;
    infoEl.textContent = 'Capturando e enviando PCM para ' + wsUrl;
  } catch (err) {
    infoEl.textContent = 'Erro: ' + err.message;
    await stopCapture();
  }
});

stopBtn.addEventListener('click', async () => {
  await stopCapture();
  infoEl.textContent = 'Captura encerrada.';
});
