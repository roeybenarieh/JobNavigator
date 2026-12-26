// Opening a job posting from the dashboard. When the Navigator extension's "Clear ATS cookies"
// option is on, the extension clears the cookies of the job's applicant system before the posting
// opens, so the company cannot read the source tag an earlier visit left behind. The extension marks
// this page with data-jn-ats-clear="on" while the option is on (extension/content_ats.js). Without
// that mark nothing waits: the posting opens at once.

const REQUEST = 'jn-ats-clear'
const RESULT = 'jn-ats-cleared'
// The extension answers in well under a second. Past this the posting opens anyway.
const WAIT_MS = 5000
const OPEN = 'noopener,noreferrer'

let seq = 0

const hostOf = (url) => {
  try { return new URL(url).hostname.replace(/^www\./, '') } catch { return url || '' }
}

export const atsCookiesOn = () => typeof document !== 'undefined'
  && document.documentElement.getAttribute('data-jn-ats-clear') === 'on'

// The referral parameters of a posting link, as urls.referral_params finds them on the server: a name that
// means a referral (coref, referral, referrer), or any parameter whose value says so. Empty for other links.
const REFERRAL_NAMES = new Set(['coref', 'referral', 'referrer'])
export function referralParams(url) {
  let parts
  try { parts = new URL(url) } catch { return [] }
  if (parts.protocol !== 'https:' && parts.protocol !== 'http:') return []
  const found = []
  for (const [key, value] of parts.searchParams) {
    const name = key.toLowerCase()
    if (REFERRAL_NAMES.has(name) || value.toLowerCase().includes('referr')) found.push(name)
  }
  return [...new Set(found)]
}

// Asks the extension to clear the cookies for `url`; `tracking` is the job's source tags (link_tracking
// from the API). Resolves with the extension's answer, {status: 'cleared' | 'skipped' | 'not-ats' |
// 'denied' | 'error' | 'kept', ...}, or {status: 'timeout'} after WAIT_MS. Never rejects. A referral is
// what the candidate came with, so its cookies are kept and the extension is not asked (`referral` says the
// job's own link is one, for the link the candidate chose instead).
export function clearAtsCookies(url, tracking = [], { referral = false } = {}) {
  const id = `${Date.now().toString(36)}-${++seq}`
  const params = referralParams(url)
  if (referral || params.length) return Promise.resolve({ id, status: 'kept', host: hostOf(url), params })
  return new Promise((resolve) => {
    let timer = null
    const finish = (answer) => {
      window.removeEventListener(RESULT, onResult)
      clearTimeout(timer)
      resolve(answer)
    }
    const onResult = (event) => {
      let answer = null
      try { answer = JSON.parse(event.detail) } catch { return }
      if (answer && answer.id === id) finish(answer)
    }
    window.addEventListener(RESULT, onResult)
    timer = setTimeout(() => finish({ id, status: 'timeout' }), WAIT_MS)
    window.dispatchEvent(new CustomEvent(REQUEST, { detail: JSON.stringify({ id, url, tracking }) }))
  })
}

// The toast for a clear that did not happen; null when there is nothing to say (it cleared, or the
// link is not an applicant system the extension knows).
export function atsToast(answer, url) {
  const host = hostOf(url)
  if (answer && answer.status === 'kept') {
    return { kind: 'progress', spin: false, msg: `Kept ${host} cookies to protect possible referral tracking.`, ttl: 6000 }
  }
  let msg = null
  switch (answer && answer.status) {
    case 'skipped': msg = `Cookies for ${host} were kept: a tab on ${answer.host || host} is open.`; break
    case 'timeout': msg = `The extension did not answer, so ${host} cookies were not cleared.`; break
    case 'error': msg = `Could not clear ${host} cookies${answer.error ? `: ${answer.error}` : '.'}`; break
    case 'denied': msg = `The extension refused to clear ${host} cookies.`; break
    default: break
  }
  return msg ? { kind: 'error', msg, ttl: 6000 } : null
}

// Opens a posting in a new tab. With the cookie step on, the tab opens once the extension has answered;
// `toast` (a useToasts push) gets anything that did not clear. Without the step, or when `cleared` says the
// extension already cleared this posting for the preview the user is in, the tab opens at once.
export function openPosting(url, { tracking = [], toast, cleared = false, referral = false } = {}) {
  if (!url) return
  if (cleared || !atsCookiesOn()) { window.open(url, '_blank', OPEN); return }
  clearAtsCookies(url, tracking, { referral }).then((answer) => {
    const notice = atsToast(answer, url)
    if (notice && toast) toast(notice)
    window.open(url, '_blank', OPEN)
  })
}

// onClick for a link to a posting. A plain left click takes the same path as openPosting; a modified
// click (⌘, Ctrl, Shift, Alt) keeps the browser's own handling, and so does every click while the
// cookie step is off or the posting was already cleared (`cleared`).
export function openPostingFromClick(event, url, options = {}) {
  if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  if (options.cleared || !atsCookiesOn()) return
  event.preventDefault()
  openPosting(url, options)
}
