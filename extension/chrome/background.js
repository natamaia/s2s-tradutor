const DEFAULT_WS_URL = 'ws://127.0.0.1:8080/ws';

async function ensureOffscreenDocument() {
  const contexts = await chrome.runtime.getContexts({
    contextTypes: ['OFFSCREEN_DOCUMENT']
  });
  if (contexts.length > 0) return;

  await chrome.offscreen.createDocument({
    url: 'offscreen.html',
    reasons: ['USER_MEDIA'],
    justification: 'Capturar áudio da aba e enviar PCM em tempo real via WebSocket local.'
  });
}

async function getCaptureState() {
  const data = await chrome.storage.session.get([
    'recordingState',
    'targetTabId',
    'lastError'
  ]);
  return {
    recordingState: data.recordingState || 'idle',
    targetTabId: data.targetTabId || null,
    lastError: data.lastError || ''
  };
}

async function setBadgeRecording(active) {
  await chrome.action.setBadgeText({ text: active ? 'REC' : '' });
  if (active) {
    await chrome.action.setBadgeBackgroundColor({ color: '#ef4444' });
  }
}

async function handleStart(tabId, wsUrl, volume) {
  const state = await getCaptureState();
  if (state.recordingState !== 'idle') {
    return { ok: false, error: 'Captura já está em estado: ' + state.recordingState };
  }

  await chrome.storage.session.set({
    recordingState: 'starting',
    targetTabId: tabId,
    lastError: ''
  });

  try {
    const streamId = await new Promise((resolve, reject) => {
      chrome.tabCapture.getMediaStreamId({ targetTabId: tabId }, (id) => {
        if (chrome.runtime.lastError) {
          reject(new Error(chrome.runtime.lastError.message));
          return;
        }
        resolve(id);
      });
    });

    await ensureOffscreenDocument();
    const res = await chrome.runtime.sendMessage({
      type: 'OFFSCREEN_START',
      streamId,
      wsUrl: wsUrl || DEFAULT_WS_URL,
      volume
    });

    if (!res || !res.ok) {
      throw new Error((res && res.error) || 'Falha ao iniciar captura offscreen');
    }

    await chrome.storage.session.set({ recordingState: 'recording', targetTabId: tabId });
    await setBadgeRecording(true);
    return { ok: true };
  } catch (err) {
    await chrome.storage.session.set({
      recordingState: 'idle',
      targetTabId: null,
      lastError: err.message
    });
    await setBadgeRecording(false);
    return { ok: false, error: err.message };
  }
}

async function handleStop() {
  const state = await getCaptureState();
  if (state.recordingState === 'idle' || state.recordingState === 'stopping') {
    return { ok: true };
  }

  await chrome.storage.session.set({ recordingState: 'stopping' });
  try {
    const contexts = await chrome.runtime.getContexts({
      contextTypes: ['OFFSCREEN_DOCUMENT']
    });
    if (contexts.length > 0) {
      await chrome.runtime.sendMessage({ type: 'OFFSCREEN_STOP' });
      await chrome.offscreen.closeDocument();
    }
  } finally {
    await chrome.storage.session.set({
      recordingState: 'idle',
      targetTabId: null
    });
    await setBadgeRecording(false);
  }
  return { ok: true };
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  (async () => {
    if (message.type === 'START_CAPTURE') {
      const res = await handleStart(message.tabId, message.wsUrl, message.volume);
      sendResponse(res);
      return;
    }
    if (message.type === 'STOP_CAPTURE') {
      const res = await handleStop();
      sendResponse(res);
      return;
    }
    if (message.type === 'GET_STATE') {
      const state = await getCaptureState();
      sendResponse(state);
      return;
    }
    if (message.type === 'SET_VOLUME') {
      const contexts = await chrome.runtime.getContexts({
        contextTypes: ['OFFSCREEN_DOCUMENT']
      });
      if (contexts.length > 0) {
        await chrome.runtime.sendMessage({
          type: 'OFFSCREEN_VOLUME',
          volume: message.volume
        });
      }
      sendResponse({ ok: true });
      return;
    }
    if (message.type === 'VIDEO_TIME') {
      const contexts = await chrome.runtime.getContexts({
        contextTypes: ['OFFSCREEN_DOCUMENT']
      });
      if (contexts.length > 0) {
        await chrome.runtime.sendMessage({
          type: 'OFFSCREEN_SYNC_TIME',
          time: message.time,
          paused: message.paused,
          clear: message.clear
        });
      }
      return;
    }
    if (message.type === 'SUBTITLE_EVENT') {
      const { overlayEnabled = true } = await chrome.storage.local.get('overlayEnabled');
      if (!overlayEnabled) return;
      const { targetTabId } = await getCaptureState();
      if (targetTabId) {
        try {
          await chrome.tabs.sendMessage(targetTabId, {
            type: 'SHOW_SUBTITLE',
            data: message.data
          });
        } catch (_) {}
      }
      return;
    }
    if (message.type === 'WS_CLOSED' || message.type === 'CAPTURE_ERROR') {
      if (message.message) {
        await chrome.storage.session.set({ lastError: message.message });
      }
      await handleStop();
    }
  })();
  return true;
});
