const wsInput = document.getElementById('wsUrl');
const volInput = document.getElementById('volume');
const volVal = document.getElementById('volVal');
const overlayInput = document.getElementById('overlay');
const toggleBtn = document.getElementById('toggleBtn');
const statusEl = document.getElementById('status');
const errorEl = document.getElementById('error');

function renderState(state) {
  const rec = state.recordingState === 'recording';
  const busy = state.recordingState === 'starting' || state.recordingState === 'stopping';
  toggleBtn.disabled = busy;
  toggleBtn.textContent = rec ? 'Parar Tradução' : 'Capturar e Traduzir Aba';
  toggleBtn.className = rec ? 'stop' : 'start';
  statusEl.textContent = 'Status: ' + (rec ? 'capturando e traduzindo' : state.recordingState);
  errorEl.textContent = state.lastError || '';
}

async function init() {
  const saved = await chrome.storage.local.get(['wsUrl', 'volume', 'overlayEnabled']);
  if (saved.wsUrl) wsInput.value = saved.wsUrl;
  const volPct = typeof saved.volume === 'number' ? Math.round(saved.volume * 100) : 0;
  volInput.value = String(volPct);
  volVal.textContent = volPct + '%';
  overlayInput.checked = saved.overlayEnabled !== false;

  const state = await chrome.runtime.sendMessage({ type: 'GET_STATE' });
  renderState(state);
}

volInput.addEventListener('input', async () => {
  const pct = Number(volInput.value);
  volVal.textContent = pct + '%';
  const volume = pct / 100;
  await chrome.storage.local.set({ volume });
  await chrome.runtime.sendMessage({ type: 'SET_VOLUME', volume });
});

overlayInput.addEventListener('change', async () => {
  await chrome.storage.local.set({ overlayEnabled: overlayInput.checked });
});

wsInput.addEventListener('change', async () => {
  await chrome.storage.local.set({ wsUrl: wsInput.value.trim() });
});

toggleBtn.addEventListener('click', async () => {
  errorEl.textContent = '';
  const state = await chrome.runtime.sendMessage({ type: 'GET_STATE' });
  if (state.recordingState === 'recording') {
    await chrome.runtime.sendMessage({ type: 'STOP_CAPTURE' });
    const next = await chrome.runtime.sendMessage({ type: 'GET_STATE' });
    renderState(next);
    return;
  }

  const wsUrl = wsInput.value.trim() || 'ws://127.0.0.1:8080/ws';
  const volume = Number(volInput.value) / 100;
  await chrome.storage.local.set({ wsUrl, volume });

  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || !tab.id) {
    errorEl.textContent = 'Nenhuma aba ativa encontrada.';
    return;
  }

  const res = await chrome.runtime.sendMessage({
    type: 'START_CAPTURE',
    tabId: tab.id,
    wsUrl,
    volume
  });
  if (!res || !res.ok) {
    errorEl.textContent = (res && res.error) || 'Erro ao iniciar captura.';
  }
  const next = await chrome.runtime.sendMessage({ type: 'GET_STATE' });
  renderState(next);
});

init();
