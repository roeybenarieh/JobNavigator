// Opening a posting waits for the Navigator extension's cookie step when the dashboard marks it on
// (atsEntry.js). A listener on the same events stands in for extension/content_ats.js.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { atsCookiesOn, atsToast, openPosting, openPostingFromClick, referralParams } from '../atsEntry'

const POSTING = 'https://dreamgroup.com/comeet-positions/senior-backend-engineer-detection-0336d'
const OPEN = 'noopener,noreferrer'

let stops = []
let open

// Answers each clear request with `answer`, `delay` ms later. Records the requests it saw.
function fakeExtension(answer, delay = 0) {
  const seen = []
  const onRequest = (event) => {
    const request = JSON.parse(event.detail)
    seen.push(request)
    setTimeout(() => {
      window.dispatchEvent(new CustomEvent('jn-ats-cleared', { detail: JSON.stringify({ id: request.id, ...answer }) }))
    }, delay)
  }
  window.addEventListener('jn-ats-clear', onRequest)
  stops.push(() => window.removeEventListener('jn-ats-clear', onRequest))
  return { seen }
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 20))

const click = (overrides = {}) => ({
  button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false,
  defaultPrevented: false, preventDefault: vi.fn(), ...overrides,
})

beforeEach(() => {
  document.documentElement.removeAttribute('data-jn-ats-clear')
  open = vi.spyOn(window, 'open').mockImplementation(() => null)
})

afterEach(() => {
  stops.forEach((stop) => stop())
  stops = []
  vi.useRealTimers()
  vi.restoreAllMocks()
})

describe('openPosting', () => {
  it('the cookie step is on only once the extension marks the page', () => {
    expect(atsCookiesOn()).toBe(false)
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    expect(atsCookiesOn()).toBe(true)
  })

  it('opens at once when the extension has not marked the page', () => {
    openPosting(POSTING)
    expect(open).toHaveBeenCalledWith(POSTING, '_blank', OPEN)
  })

  it('waits for the extension to clear the cookies before it opens the posting', async () => {
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    fakeExtension({ status: 'cleared', removed: 3 }, 10)
    openPosting(POSTING)
    expect(open).not.toHaveBeenCalled()
    await flush()
    expect(open).toHaveBeenCalledWith(POSTING, '_blank', OPEN)
  })

  it('sends the job’s source tags with the request', async () => {
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    const ext = fakeExtension({ status: 'cleared', removed: 0 })
    openPosting(POSTING, { tracking: ['comeet'] })
    await flush()
    expect(ext.seen[0]).toMatchObject({ url: POSTING, tracking: ['comeet'] })
  })

  it('opens the posting anyway when the extension does not answer in time', async () => {
    vi.useFakeTimers()
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    openPosting(POSTING)
    await vi.advanceTimersByTimeAsync(4000)
    expect(open).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(1100)
    expect(open).toHaveBeenCalledWith(POSTING, '_blank', OPEN)
  })

  it('reports a clear that was skipped, and says nothing when it cleared', async () => {
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    const toast = vi.fn()
    fakeExtension({ status: 'skipped', host: 'careers.dreamgroup.com' })
    openPosting(POSTING, { toast })
    await flush()
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ kind: 'error', msg: expect.stringContaining('careers.dreamgroup.com') }))
    expect(open).toHaveBeenCalledTimes(1)
  })

  it('says nothing for a clear that cleared', async () => {
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    const toast = vi.fn()
    fakeExtension({ status: 'cleared', removed: 2 })
    openPosting(POSTING, { toast })
    await flush()
    expect(toast).not.toHaveBeenCalled()
  })

  it('opens without a second clear when the extension already cleared this posting', () => {
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    const ext = fakeExtension({ status: 'cleared', removed: 1 })
    openPosting(POSTING, { cleared: true })
    expect(open).toHaveBeenCalledWith(POSTING, '_blank', OPEN)
    expect(ext.seen).toHaveLength(0)
  })
})

describe('openPostingFromClick', () => {
  it('leaves the click to the browser when the extension already cleared this posting', () => {
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    const event = click()
    openPostingFromClick(event, POSTING, { cleared: true })
    expect(event.preventDefault).not.toHaveBeenCalled()
  })

  it('leaves a click alone while the cookie step is off', () => {
    const event = click()
    openPostingFromClick(event, POSTING)
    expect(event.preventDefault).not.toHaveBeenCalled()
    expect(open).not.toHaveBeenCalled()
  })

  it('takes a plain click over while the cookie step is on, and opens after the answer', async () => {
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    fakeExtension({ status: 'cleared', removed: 1 })
    const event = click()
    openPostingFromClick(event, POSTING)
    expect(event.preventDefault).toHaveBeenCalledTimes(1)
    expect(open).not.toHaveBeenCalled()
    await flush()
    expect(open).toHaveBeenCalledWith(POSTING, '_blank', OPEN)
  })

  it.each([
    ['⌘', { metaKey: true }],
    ['Ctrl', { ctrlKey: true }],
    ['Shift', { shiftKey: true }],
    ['middle', { button: 1 }],
  ])('keeps the browser’s handling of a %s click', (_name, overrides) => {
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    const event = click(overrides)
    openPostingFromClick(event, POSTING)
    expect(event.preventDefault).not.toHaveBeenCalled()
    expect(open).not.toHaveBeenCalled()
  })
})

describe('atsToast', () => {
  it.each([
    [{ status: 'cleared', removed: 4 }],
    [{ status: 'not-ats' }],
    [undefined],
  ])('says nothing for %j', (answer) => {
    expect(atsToast(answer, POSTING)).toBeNull()
  })

  it('names the site that kept its cookies and the open tab that kept them', () => {
    expect(atsToast({ status: 'skipped', host: 'careers.dreamgroup.com' }, POSTING)).toEqual({
      kind: 'error',
      msg: 'Cookies for dreamgroup.com were kept: a tab on careers.dreamgroup.com is open.',
      ttl: 6000,
    })
  })

  it('says when the extension did not answer, refused, or failed', () => {
    expect(atsToast({ status: 'timeout' }, POSTING).msg).toMatch(/did not answer/)
    expect(atsToast({ status: 'denied' }, POSTING).msg).toMatch(/refused/)
    expect(atsToast({ status: 'error', error: 'no answer' }, POSTING).msg)
      .toBe('Could not clear dreamgroup.com cookies: no answer')
  })
})

describe('referrals', () => {
  const REFERRAL = POSTING + '?coref=1.11.pCE_1911'

  it.each([
    [REFERRAL, ['coref']],
    ['https://careers.example.com/job/7?utm_source=employee_referral', ['utm_source']],
    ['https://careers.example.com/job/7?utm_source=li', []],
    ['https://boards.greenhouse.io/acme/jobs/1?gh_src=abc', []],
    ['mailto:jobs@example.com?subject=referral', []],
    [POSTING, []],
  ])('finds the referral parameters of %s', (url, names) => {
    expect(referralParams(url)).toEqual(names)
  })

  it('keeps a referral’s cookies: the extension is not asked, and the candidate is told why', async () => {
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    const ext = fakeExtension({ status: 'cleared', removed: 9 })
    const toast = vi.fn()
    openPosting(REFERRAL, { tracking: ['comeet'], toast })
    expect(open).not.toHaveBeenCalled()
    await flush()
    expect(ext.seen).toHaveLength(0)
    expect(open).toHaveBeenCalledWith(REFERRAL, '_blank', OPEN)
    expect(toast).toHaveBeenCalledWith(expect.objectContaining({ kind: 'progress', msg: expect.stringContaining('possible referral') }))
  })

  it('keeps the cookies for a job whose own link is a referral, whichever link the candidate opens', async () => {
    document.documentElement.setAttribute('data-jn-ats-clear', 'on')
    const ext = fakeExtension({ status: 'cleared', removed: 1 })
    openPosting(POSTING, { referral: true })
    await flush()
    expect(ext.seen).toHaveLength(0)
    expect(open).toHaveBeenCalledWith(POSTING, '_blank', OPEN)
  })

  it('reads the kept answer as a notice, not an error', () => {
    expect(atsToast({ status: 'kept', host: 'dreamgroup.com', params: ['coref'] }, REFERRAL)).toEqual({
      kind: 'progress',
      spin: false,
      msg: 'Kept dreamgroup.com cookies to protect possible referral tracking.',
      ttl: 6000,
    })
  })
})
