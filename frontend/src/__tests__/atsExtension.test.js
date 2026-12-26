// The extension's half of "Clear ATS cookies", run against a stubbed chrome.* so the wiring is tested and
// not only the rules (atsCookies.test.js). background.js: the cookie removal, the open-tab guard, the option
// and sender checks. content_ats.js: the page marker and the relay between the dashboard and the worker.
import { afterEach, describe, expect, it, vi } from 'vitest'
import fs from 'node:fs'
import { fileURLToPath } from 'node:url'
import '../../../extension/lib/ats_cookies.js'

const read = (rel) => fs.readFileSync(fileURLToPath(new URL(rel, import.meta.url)), 'utf8')
const WORKER = read('../../../extension/background.js')
const BRIDGE = read('../../../extension/content_ats.js')
const JN_ATS = globalThis.JN_ATS || window.JN_ATS

const WORKDAY = 'https://paloaltonetworks.wd5.myworkdayjobs.com/panwexternalcareers/job/Office/Senior-Engineer_JR-1/apply'
const COMEET_EMBED = 'https://dreamgroup.com/comeet-positions/senior-backend-engineer-detection-0336d'
const DASHBOARD = { id: 'ext-id', tab: { id: 1 }, url: 'http://localhost/feed' }

// What chrome.cookies.getAll returns for the two filters the worker uses: a domain, or a URL.
function cookiesFor(all, filter) {
  return all.filter((c) => {
    const cd = c.domain.replace(/^\./, '')
    if (filter.domain) return cd === filter.domain || cd.endsWith('.' + filter.domain)
    const host = new URL(filter.url).hostname
    return host === cd || host.endsWith('.' + cd)
  })
}

// Loads the service worker against stubs. `ask` sends it a message and resolves with its answer.
function loadWorker({ settings = { serverUrl: 'http://localhost', atsCookieClear: true }, cookies = [], tabs = [] } = {}) {
  let onMessage = null
  const removed = []
  const chrome = {
    runtime: {
      id: 'ext-id',
      onInstalled: { addListener() {} },
      onStartup: { addListener() {} },
      onConnect: { addListener() {} },
      onMessage: { addListener(fn) { onMessage = fn } },
    },
    storage: {
      sync: { get(_keys, cb) { cb(settings) } },
      session: { get(_key, cb) { cb({}) }, set() {} },
      local: { get: async () => ({}), set: async () => {}, remove: async () => {} },
      onChanged: { addListener() {} },
    },
    declarativeNetRequest: {
      ResourceType: { SUB_FRAME: 'sub_frame' },
      RuleActionType: { MODIFY_HEADERS: 'modifyHeaders' },
      HeaderOperation: { REMOVE: 'remove', SET: 'set' },
      updateSessionRules(_opts, cb) { if (cb) cb() },
    },
    action: { setBadgeText() {}, setBadgeBackgroundColor() {} },
    cookies: {
      getAll: vi.fn(async (filter) => cookiesFor(cookies, filter)),
      remove: vi.fn(async (details) => { removed.push(details); return details }),
    },
    tabs: { query: vi.fn(async () => tabs) },
  }
  new Function('chrome', 'importScripts', 'JN_ATS', WORKER)(chrome, () => {}, JN_ATS)
  const ask = (msg, sender = DASHBOARD) => new Promise((resolve) => onMessage(msg, sender, resolve))
  return { ask, chrome, removed }
}

// Loads the page bridge on this page (jsdom's http://localhost:3000/, so the dashboard host is localhost).
// Records the listeners it adds so a test can remove them again.
function loadBridge({ serverUrl = 'http://localhost', atsCookieClear = true, answer = { status: 'cleared', removed: 1 }, lastError } = {}) {
  const settings = { serverUrl, atsCookieClear }
  const sent = []
  let onStorageChange = null
  const added = []
  const realAdd = window.addEventListener
  window.addEventListener = function (type, fn, opts) {
    if (type === 'jn-ats-clear') added.push(fn)
    return realAdd.call(this, type, fn, opts)
  }
  const chrome = {
    runtime: {
      lastError: undefined,
      sendMessage(msg, cb) {
        sent.push(msg)
        if (lastError) chrome.runtime.lastError = { message: lastError }
        cb(lastError ? undefined : answer)
        chrome.runtime.lastError = undefined
      },
    },
    storage: {
      sync: { get(_keys, cb) { cb(settings) } },
      onChanged: { addListener(fn) { onStorageChange = fn } },
    },
  }
  try {
    new Function('chrome', BRIDGE)(chrome)
  } finally {
    window.addEventListener = realAdd
  }
  return {
    sent,
    settings,
    changed: () => onStorageChange({ atsCookieClear: { newValue: settings.atsCookieClear } }, 'sync'),
    dispose: () => added.forEach((fn) => window.removeEventListener('jn-ats-clear', fn)),
  }
}

afterEach(() => {
  document.documentElement.removeAttribute('data-jn-ats-clear')
})

describe('service worker: clear ATS cookies', () => {
  it('removes the applicant system cookies on its domains and leaves the rest', async () => {
    const cookies = [
      { name: 'PLAY_SESSION', domain: '.myworkdayjobs.com', path: '/', secure: true, storeId: '0' },
      { name: 'wday_vps_cookie', domain: 'paloaltonetworks.wd5.myworkdayjobs.com', path: '/', secure: true, storeId: '0' },
      { name: 'session', domain: 'example.com', path: '/', secure: false, storeId: '0' },
    ]
    const { ask, removed } = loadWorker({ cookies })
    const answer = await ask({ type: 'ats_clear_cookies', url: WORKDAY, tracking: ['workday'] })
    expect(answer).toEqual({ status: 'cleared', host: 'paloaltonetworks.wd5.myworkdayjobs.com', removed: 2 })
    expect(removed.map((d) => d.name).sort()).toEqual(['PLAY_SESSION', 'wday_vps_cookie'])
    expect(removed.find((d) => d.name === 'PLAY_SESSION').url).toBe('https://myworkdayjobs.com/')
    expect(removed.find((d) => d.name === 'wday_vps_cookie').url).toBe('https://paloaltonetworks.wd5.myworkdayjobs.com/')
  })

  it('keeps the cookies while a tab on the same applicant system is open', async () => {
    const cookies = [{ name: 'PLAY_SESSION', domain: '.myworkdayjobs.com', path: '/', secure: true, storeId: '0' }]
    const tabs = [{ url: 'https://paloaltonetworks.wd5.myworkdayjobs.com/panwexternalcareers/job/1' }]
    const { ask, removed } = loadWorker({ cookies, tabs })
    expect(await ask({ type: 'ats_clear_cookies', url: WORKDAY, tracking: ['workday'] }))
      .toEqual({ status: 'skipped', host: 'paloaltonetworks.wd5.myworkdayjobs.com' })
    expect(removed).toHaveLength(0)
  })

  it('clears only the Comeet referral cookies on a company page that embeds Comeet', async () => {
    const cookies = [
      { name: 'referral_11.111AA', domain: 'dreamgroup.com', path: '/', secure: true, storeId: '0' },
      { name: 'incap_ses_123', domain: 'dreamgroup.com', path: '/', secure: true, storeId: '0' },
      { name: '_ga', domain: '.dreamgroup.com', path: '/', secure: true, storeId: '0' },
    ]
    const { ask, removed } = loadWorker({ cookies })
    expect(await ask({ type: 'ats_clear_cookies', url: COMEET_EMBED, tracking: ['comeet'] }))
      .toEqual({ status: 'cleared', host: 'dreamgroup.com', removed: 1 })
    expect(removed).toEqual([{ url: 'https://dreamgroup.com/', name: 'referral_11.111AA', storeId: '0' }])
  })

  it('refuses unless the option is on and the request comes from the dashboard', async () => {
    const cookies = [{ name: 'PLAY_SESSION', domain: '.myworkdayjobs.com', path: '/', secure: true, storeId: '0' }]
    const off = loadWorker({ cookies, settings: { serverUrl: 'http://localhost', atsCookieClear: false } })
    expect(await off.ask({ type: 'ats_clear_cookies', url: WORKDAY, tracking: [] })).toEqual({ status: 'denied' })
    expect(off.removed).toHaveLength(0)

    const other = loadWorker({ cookies })
    const fromSite = { id: 'ext-id', tab: { id: 2 }, url: 'https://evil.example/page' }
    expect(await other.ask({ type: 'ats_clear_cookies', url: WORKDAY, tracking: [] }, fromSite)).toEqual({ status: 'denied' })
    expect(other.removed).toHaveLength(0)
  })

  it('leaves a link that is not an applicant system alone', async () => {
    const { ask, chrome, removed } = loadWorker()
    expect(await ask({ type: 'ats_clear_cookies', url: 'https://acme.com/jobs/7', tracking: [] })).toEqual({ status: 'not-ats' })
    expect(chrome.cookies.getAll).not.toHaveBeenCalled()
    expect(removed).toHaveLength(0)
  })
})

describe('page bridge: the dashboard side of clear ATS cookies', () => {
  it('marks the dashboard page while the option is on', () => {
    const bridge = loadBridge({ atsCookieClear: true })
    expect(document.documentElement.getAttribute('data-jn-ats-clear')).toBe('on')
    bridge.dispose()
  })

  it('does not mark the page while the option is off', () => {
    const bridge = loadBridge({ atsCookieClear: false })
    expect(document.documentElement.hasAttribute('data-jn-ats-clear')).toBe(false)
    bridge.dispose()
  })

  it('does not mark or answer on a page that is not the dashboard', () => {
    const bridge = loadBridge({ serverUrl: 'https://dashboard.example', atsCookieClear: true })
    expect(document.documentElement.hasAttribute('data-jn-ats-clear')).toBe(false)
    window.dispatchEvent(new CustomEvent('jn-ats-clear', { detail: JSON.stringify({ id: 'x', url: WORKDAY }) }))
    expect(bridge.sent).toHaveLength(0)
    bridge.dispose()
  })

  it('relays a clear request to the worker and answers the page with its result', () => {
    const bridge = loadBridge({ answer: { status: 'cleared', removed: 2 } })
    const answers = []
    const onAnswer = (e) => answers.push(JSON.parse(e.detail))
    window.addEventListener('jn-ats-cleared', onAnswer)
    window.dispatchEvent(new CustomEvent('jn-ats-clear', { detail: JSON.stringify({ id: 'r1', url: WORKDAY, tracking: ['workday'] }) }))
    expect(bridge.sent).toEqual([{ type: 'ats_clear_cookies', url: WORKDAY, tracking: ['workday'] }])
    expect(answers).toEqual([{ id: 'r1', status: 'cleared', removed: 2 }])
    window.removeEventListener('jn-ats-cleared', onAnswer)
    bridge.dispose()
  })

  it('answers with an error when the worker cannot be reached', () => {
    const bridge = loadBridge({ lastError: 'Could not establish connection.' })
    const answers = []
    const onAnswer = (e) => answers.push(JSON.parse(e.detail))
    window.addEventListener('jn-ats-cleared', onAnswer)
    window.dispatchEvent(new CustomEvent('jn-ats-clear', { detail: JSON.stringify({ id: 'r2', url: WORKDAY }) }))
    expect(answers).toEqual([{ id: 'r2', status: 'error', error: 'Could not establish connection.' }])
    window.removeEventListener('jn-ats-cleared', onAnswer)
    bridge.dispose()
  })

  it('takes the marker off when the option is switched off', () => {
    const bridge = loadBridge({ atsCookieClear: true })
    bridge.settings.atsCookieClear = false
    bridge.changed()
    expect(document.documentElement.hasAttribute('data-jn-ats-clear')).toBe(false)
    bridge.dispose()
  })

  it('ignores a request that is not well-formed', () => {
    const bridge = loadBridge({ atsCookieClear: true })
    window.dispatchEvent(new CustomEvent('jn-ats-clear', { detail: 'not json' }))
    window.dispatchEvent(new CustomEvent('jn-ats-clear', { detail: JSON.stringify({ url: WORKDAY }) }))
    expect(bridge.sent).toHaveLength(0)
    bridge.dispose()
  })
})
