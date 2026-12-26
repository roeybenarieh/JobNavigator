// Cookie rules for "Clear ATS cookies" (background.js clears them before a job opens). Pure: no
// chrome.* calls, so frontend/src/__tests__/atsCookies.test.js can check them. The service worker
// loads this with importScripts; it sets the global JN_ATS.
(function (root) {
  // Applicant systems on their own domains. Everything a candidate's visit leaves there is cleared,
  // sessions and source tags alike, so these are cleared by domain.
  const VENDOR_DOMAINS = [
    ['comeet.com', 'comeet.co'],
    ['myworkdayjobs.com', 'myworkdaysite.com'],
    ['greenhouse.io'],
    ['lever.co'],
    ['ashbyhq.com'],
    ['smartrecruiters.com'],
    ['icims.com'],
    ['recruitee.com'],
    ['workable.com'],
    ['jobvite.com'],
    ['teamtailor.com'],
  ];
  // Comeet's careers widget, embedded on a company's own site, keeps the referral in these cookies
  // (its cookie policy lists referrer#, referral#, utm_session_#, and the query-string and employee
  // session cookies). On a company site only these are cleared, never the rest of its cookies.
  const COMEET_EMBED_COOKIE = /^(referrer|referral|utm_session|cookie_.*queryStringParams|comeet_user_session)/i;

  const hostIs = (host, domain) => host === domain || host.endsWith('.' + domain);

  // What to clear for a job's URL, or null. `tracking` is the job's source tags (the API's
  // link_tracking). `guard` lists the hosts whose open tabs keep their cookies (background.js).
  //   vendor:   { kind, host, domains, guard }      every cookie on the applicant system's domains
  //   embedded: { kind, host, url, pattern, guard } the Comeet cookies the company page can read
  function cookiePlan(urlText, tracking) {
    let url;
    try { url = new URL(urlText); } catch (_) { return null; }
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
    const host = url.hostname.toLowerCase();
    const domains = VENDOR_DOMAINS.find((list) => list.some((d) => hostIs(host, d)));
    if (domains) return { kind: 'vendor', host, domains, guard: domains };
    if (Array.isArray(tracking) && tracking.includes('comeet')) {
      return { kind: 'embedded', host, url: url.origin + url.pathname, pattern: COMEET_EMBED_COOKIE, guard: [host] };
    }
    return null;
  }

  // The URL chrome.cookies.remove needs to address a cookie.
  function cookieUrl(cookie) {
    return `${cookie.secure ? 'https' : 'http'}://${cookie.domain.replace(/^\./, '')}${cookie.path}`;
  }

  root.JN_ATS = { VENDOR_DOMAINS, COMEET_EMBED_COOKIE, cookiePlan, cookieUrl };
})(typeof self !== 'undefined' ? self : globalThis);
