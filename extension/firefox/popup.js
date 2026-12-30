const wsInput = document.getElementById('wsUrl');
const overlayInput = document.getElementById('overlay');
const pwBtn = document.getElementById('pwBtn');
const webBtn = document.getElementById('webBtn');
const statusEl = document.getElementById('status');
const errorEl = document.getElementById('error');

function renderState(state) {
  const rec = state.recordingState === 'recording';
  pwBtn.textContent = rec ? 'Parar Tradução' : 'Capturar via PipeWire (Linux)';
  pwBtn.className = rec ? 'stop' : 'start';
  statusEl.textContent = 'Status: ' + (rec ? 'capturando via PipeWire' : state.recordingState);
  errorEl.textContent = state.lastError || '';
}

async function init() {
  const saved = await browser.storage.local.get(['wsUrl', 'overlayEnabled']);
  if (saved.wsUrl) wsInput.value = saved.wsUrl;
  overlayInput.checked = saved.overlayEnabled !== false;

  const state = await browser.runtime.sendMessage({ type: 'GET_STATE' });
  renderState(state);
}

overlayInput.addEventListener('change', async () => {
  await browser.storage.local.set({ overlayEnabled: overlayInput.checked });
});

wsInput.addEventListener('change', async () => {
  await browser.storage.local.set({ wsUrl: wsInput.value.trim() });
});

pwBtn.addEventListener('click', async () => {
  errorEl.textContent = '';
  const state = await browser.runtime.sendMessage({ type: 'GET_STATE' });
  if (state.recordingState === 'recording') {
    await browser.runtime.sendMessage({ type: 'STOP_CAPTURE' });
    const next = await browser.runtime.sendMessage({ type: 'GET_STATE' });
    renderState(next);
    return;
  }

  const wsUrl = wsInput.value.trim() || 'ws://127.0.0.1:8080/ws';
  await browser.storage.local.set({ wsUrl });
  const tabs = await browser.tabs.query({ active: true, currentWindow: true });
  const tabId = tabs[0] ? tabs[0].id : null;

  const res = await browser.runtime.sendMessage({
    type: 'START_PIPEWIRE',
    tabId,
    wsUrl
  });
  if (!res || !res.ok) {
    errorEl.textContent = (res && res.error) || 'Erro ao iniciar.';
  }
  const next = await browser.runtime.sendMessage({ type: 'GET_STATE' });
  renderState(next);
});

webBtn.addEventListener('click', async () => {
  const wsUrl = wsInput.value.trim() || 'ws://127.0.0.1:8080/ws';
  await browser.storage.local.set({ wsUrl });
  const tabs = await browser.tabs.query({ active: true, currentWindow: true });
  const tabId = tabs[0] ? tabs[0].id : null;
  await browser.runtime.sendMessage({ type: 'OPEN_DISPLAY_CAPTURE', tabId });
  window.close();
});

init();
