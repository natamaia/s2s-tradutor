const DEFAULT_WS_URL = 'ws://127.0.0.1:8080/ws';

let ws = null;
let state = {
  recordingState: 'idle',
  mode: 'pipewire',
  targetTabId: null,
  lastError: ''
};

async function setBadge(active) {
  await browser.action.setBadgeText({ text: active ? 'REC' : '' });
  if (active) {
    await browser.action.setBadgeBackgroundColor({ color: '#ef4444' });
  }
}

async function forwardSubtitle(data) {
  const { overlayEnabled = true } = await browser.storage.local.get('overlayEnabled');
  if (!overlayEnabled) return;

  let tabId = state.targetTabId;
  if (!tabId) {
    const tabs = await browser.tabs.query({ active: true, currentWindow: true });
    if (tabs[0]) tabId = tabs[0].id;
  }
  if (tabId) {
    try {
      await browser.tabs.sendMessage(tabId, { type: 'SHOW_SUBTITLE', data });
    } catch (_) {}
  }
}

async function startPipeWire(tabId, wsUrl) {
  await stopAll();
  state = { recordingState: 'starting', mode: 'pipewire', targetTabId: tabId, lastError: '' };

  try {
    ws = new WebSocket(wsUrl || DEFAULT_WS_URL);
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Timeout conectando ao WebSocket local')), 4000);
      ws.onopen = () => {
        clearTimeout(timer);
        resolve();
      };
      ws.onerror = () => {
        clearTimeout(timer);
        reject(new Error('Falha ao conectar em ' + (wsUrl || DEFAULT_WS_URL)));
      };
    });

    ws.onmessage = async (event) => {
      if (typeof event.data !== 'string') return;
      try {
        const msg = JSON.parse(event.data);
        if (msg.type === 'subtitle') {
          await forwardSubtitle(msg);
        } else if (msg.type === 'error') {
          state.lastError = msg.message || 'Erro no servidor';
          await stopAll();
        }
      } catch (_) {}
    };

    ws.onclose = async () => {
      if (state.recordingState !== 'idle') {
        state.recordingState = 'idle';
        await setBadge(false);
      }
    };

    ws.send(JSON.stringify({ cmd: 'start_pipewire' }));
    state.recordingState = 'recording';
    await setBadge(true);
    return { ok: true };
  } catch (err) {
    state.lastError = err.message;
    await stopAll();
    return { ok: false, error: err.message };
  }
}

async function stopAll() {
  if (ws) {
    try {
      if (ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ cmd: 'stop_pipewire' }));
      }
      ws.close();
    } catch (_) {}
    ws = null;
  }
  state.recordingState = 'idle';
  state.targetTabId = null;
  await setBadge(false);
  return { ok: true };
}

browser.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  (async () => {
    if (message.type === 'GET_STATE') {
      sendResponse(state);
      return;
    }
    if (message.type === 'START_PIPEWIRE') {
      const res = await startPipeWire(message.tabId, message.wsUrl);
      sendResponse(res);
      return;
    }
    if (message.type === 'STOP_CAPTURE') {
      const res = await stopAll();
      sendResponse(res);
      return;
    }
    if (message.type === 'OPEN_DISPLAY_CAPTURE') {
      state.targetTabId = message.tabId || null;
      await browser.tabs.create({ url: browser.runtime.getURL('capture.html') });
      sendResponse({ ok: true });
      return;
    }
    if (message.type === 'VIDEO_TIME') {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({
          cmd: 'sync_time',
          time: message.time,
          paused: message.paused,
          clear: Boolean(message.clear)
        }));
      }
      return;
    }
    if (message.type === 'SUBTITLE_EVENT') {
      await forwardSubtitle(message.data);
      sendResponse({ ok: true });
    }
  })();
  return true;
});
