let hostEl = null;
let timeEl = null;
let ptEl = null;
let enEl = null;
let hideTimer = null;

function ensureOverlay() {
  if (hostEl || window !== window.top) return;

  hostEl = document.createElement('div');
  hostEl.id = 's2s-tradutor-overlay-root';
  hostEl.style.cssText =
    'position:fixed;left:50%;bottom:28px;transform:translateX(-50%);z-index:2147483647;max-width:780px;width:90%;pointer-events:none;';

  const shadow = hostEl.attachShadow({ mode: 'open' });
  const box = document.createElement('div');
  box.style.cssText =
    'background:rgba(15,23,42,0.88);color:#f8fafc;padding:12px 18px;border-radius:10px;border:1px solid rgba(56,189,248,0.4);font-family:system-ui,sans-serif;text-align:center;box-shadow:0 8px 24px rgba(0,0,0,0.45);transition:opacity 0.2s;';

  timeEl = document.createElement('div');
  timeEl.style.cssText = 'font-size:11px;font-weight:700;color:#38bdf8;margin-bottom:4px;letter-spacing:0.04em;';

  ptEl = document.createElement('div');
  ptEl.style.cssText = 'font-size:18px;font-weight:600;line-height:1.35;color:#ffffff;';

  enEl = document.createElement('div');
  enEl.style.cssText = 'font-size:13px;color:#94a3b8;margin-top:4px;';

  box.appendChild(timeEl);
  box.appendChild(ptEl);
  box.appendChild(enEl);
  shadow.appendChild(box);
  document.documentElement.appendChild(hostEl);
}

let lastSentAt = 0;
function watchVideoTime() {
  const sendNow = (video, force, extra = {}) => {
    const now = Date.now();
    if (!force && now - lastSentAt < 1800) return;
    if (Number.isFinite(video.currentTime)) {
      lastSentAt = now;
      try {
        chrome.runtime.sendMessage({
          type: 'VIDEO_TIME',
          time: video.currentTime,
          paused: video.paused,
          ...extra
        });
      } catch (_) {}
    }
  };

  const attach = (video) => {
    if (video.dataset.s2sWatched) return;
    video.dataset.s2sWatched = '1';
    video.addEventListener('play', () => sendNow(video, true, { clear: false }));
    video.addEventListener('pause', () => sendNow(video, true, { paused: true }));
    video.addEventListener('ended', () => sendNow(video, true, { paused: true, clear: true }));
    video.addEventListener('seeked', () => sendNow(video, true, { clear: true }));
    video.addEventListener('timeupdate', () => {
      if (!video.paused) sendNow(video, false);
    });
  };

  document.querySelectorAll('video').forEach(attach);
  const obs = new MutationObserver(() => {
    document.querySelectorAll('video').forEach(attach);
  });
  obs.observe(document.documentElement, { childList: true, subtree: true });
}

watchVideoTime();

chrome.runtime.onMessage.addListener((message) => {
  if (message.type !== 'SHOW_SUBTITLE' || !message.data || window !== window.top) return;
  ensureOverlay();
  hostEl.style.display = 'block';
  timeEl.textContent = message.data.time || '00:00';
  ptEl.textContent = message.data.pt || '';
  enEl.textContent = message.data.en || '';

  if (hideTimer) clearTimeout(hideTimer);
  hideTimer = setTimeout(() => {
    if (hostEl) hostEl.style.display = 'none';
  }, 12000);
});
