// Dashboard side of "Clear ATS cookies" (background.js). It runs on every page but acts only on the
// dashboard's own host (serverUrl): there it marks the page with data-jn-ats-clear while the option is
// on, and relays the dashboard's clear requests to the service worker. No other site gets an answer.
(() => {
  let dashboard = null;
  let on = false;

  const here = () => location.hostname.toLowerCase();

  const apply = () => {
    if (on && dashboard === here()) document.documentElement.setAttribute('data-jn-ats-clear', 'on');
    else document.documentElement.removeAttribute('data-jn-ats-clear');
  };

  const readSettings = (s) => {
    try { dashboard = new URL(s.serverUrl || 'http://localhost').hostname.toLowerCase(); } catch (_) { dashboard = 'localhost'; }
    on = s.atsCookieClear === true;
    apply();
  };

  chrome.storage.sync.get(['serverUrl', 'atsCookieClear'], readSettings);
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area === 'sync' && (changes.serverUrl || changes.atsCookieClear)) {
      chrome.storage.sync.get(['serverUrl', 'atsCookieClear'], readSettings);
    }
  });

  window.addEventListener('jn-ats-clear', (event) => {
    if (!on || dashboard !== here()) return;
    let request;
    try { request = JSON.parse(event.detail); } catch (_) { return; }
    if (!request || typeof request.id !== 'string' || typeof request.url !== 'string') return;
    const answer = (result) => window.dispatchEvent(new CustomEvent('jn-ats-cleared', {
      detail: JSON.stringify({ id: request.id, ...result }),
    }));
    try {
      chrome.runtime.sendMessage(
        { type: 'ats_clear_cookies', url: request.url, tracking: Array.isArray(request.tracking) ? request.tracking : [] },
        (response) => {
          if (chrome.runtime.lastError) answer({ status: 'error', error: chrome.runtime.lastError.message });
          else answer(response || { status: 'error', error: 'no answer' });
        },
      );
    } catch (e) {
      answer({ status: 'error', error: String((e && e.message) || e) });
    }
  });
})();
