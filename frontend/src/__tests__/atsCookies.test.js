// The rules behind "Clear ATS cookies" (extension/lib/ats_cookies.js). They are tested here because
// the frontend suite is the one CI runs.
import { describe, expect, it } from 'vitest'
import '../../../extension/lib/ats_cookies.js'

const { cookiePlan, cookieUrl, COMEET_EMBED_COOKIE } = globalThis.JN_ATS || window.JN_ATS

const DREAMGROUP = 'https://dreamgroup.com/comeet-positions/senior-backend-engineer-detection-0336d'

describe('cookiePlan', () => {
  it('clears every cookie of a hosted applicant system, by its domain', () => {
    expect(cookiePlan('https://www.comeet.com/jobs/blockaid/69.00B')).toMatchObject({
      kind: 'vendor',
      host: 'www.comeet.com',
      domains: ['comeet.com', 'comeet.co'],
      guard: ['comeet.com', 'comeet.co'],
    })
  })

  it('covers every Workday tenant through the Workday domains', () => {
    const plan = cookiePlan('https://paloaltonetworks.wd5.myworkdayjobs.com/panwexternalcareers/job/x/apply')
    expect(plan.kind).toBe('vendor')
    expect(plan.domains).toEqual(['myworkdayjobs.com', 'myworkdaysite.com'])
  })

  it('does not take a lookalike domain for an applicant system', () => {
    expect(cookiePlan('https://comeet.com.evil.example/jobs/1')).toBeNull()
    expect(cookiePlan('https://evil-greenhouse.io/job/1')).toBeNull()
  })

  it('clears the Comeet referral cookies on a company page only when the link was a Comeet one', () => {
    expect(cookiePlan(DREAMGROUP)).toBeNull()
    expect(cookiePlan(DREAMGROUP, ['workday'])).toBeNull()
    expect(cookiePlan(DREAMGROUP + '?language=en', ['comeet'])).toMatchObject({
      kind: 'embedded',
      host: 'dreamgroup.com',
      url: DREAMGROUP,
      guard: ['dreamgroup.com'],
    })
  })

  it('leaves links that are not web pages alone', () => {
    expect(cookiePlan('mailto:jobs@example.com', ['comeet'])).toBeNull()
    expect(cookiePlan('not a url', ['comeet'])).toBeNull()
  })
})

describe('the Comeet cookies a company page can read', () => {
  it.each(['referrer12', 'referral_11.111AA', 'utm_session_4', 'cookie_9_queryStringParams', 'comeet_user_session_1'])(
    'matches %s',
    (name) => {
      expect(COMEET_EMBED_COOKIE.test(name)).toBe(true)
    },
  )

  it.each(['incap_ses_123', 'visid_incap_9', '_ga', 'nlbi_4'])('leaves %s alone', (name) => {
    expect(COMEET_EMBED_COOKIE.test(name)).toBe(false)
  })
})

describe('cookieUrl', () => {
  it('builds the URL chrome.cookies.remove needs for a cookie', () => {
    expect(cookieUrl({ domain: '.comeet.com', path: '/jobs', secure: true })).toBe('https://comeet.com/jobs')
    expect(cookieUrl({ domain: 'dreamgroup.com', path: '/', secure: false })).toBe('http://dreamgroup.com/')
  })
})
