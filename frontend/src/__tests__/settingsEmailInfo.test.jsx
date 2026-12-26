// Settings › Email classification: the Gmail info glyph sits in the section header and its hover
// text gives the steps; the Gmail row beneath it takes the address and app password.
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('../api', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  authFailure: () => null,
}))
globalThis.__APP_VERSION__ = 'test'
const api = (await import('../api')).default
const { default: Settings } = await import('../screens/Settings')

const OWNER = { id: 'o1', name: 'Jordan', color: '#2f6fed', role: 'owner', has_pin: false }
const BASE = {
  cover_letter_voice_presets: [], autofill_field_patterns: {}, autofill_option_synonyms: {},
  llm_provider: 'lmstudio', llm_model: 'qwen', lmstudio_base_url: '', ollama_base_url: '',
  email_llm_provider: 'ollama', email_llm_model: 'llama3',
}

beforeEach(() => {
  vi.clearAllMocks()
  api.get.mockImplementation((path) => Promise.resolve({ data: {
    '/auth/me': { account: OWNER, accounts_count: 1, owner_has_pin: false },
    '/accounts': { accounts: [{ ...OWNER, is_self: true }], max_accounts: 5, self_id: 'o1' },
    '/resumes': [],
    '/settings': BASE,
    '/gmail/status': { status: 'none', address: null },
  }[path] ?? {} }))
  api.post.mockResolvedValue({ data: {} })
  api.patch.mockResolvedValue({ data: {} })
})

afterEach(cleanup)

describe('Settings › Email classification', () => {
  it('puts the Gmail info glyph in the section header, with the steps on hover', async () => {
    render(<MemoryRouter initialEntries={['/settings']}><Settings /></MemoryRouter>)
    const glyph = await waitFor(() => screen.getByLabelText('How to connect Gmail'))
    fireEvent.mouseEnter(glyph)
    const help = screen.getByRole('tooltip').textContent
    expect(help).toMatch(/2-Step Verification/)
    expect(help).toMatch(/Create an app password named JobNavigator and copy the 16 letters/)
    expect(help).toMatch(/Forwarding and POP\/IMAP, turn on IMAP access, and save changes/)
    expect(help).toMatch(/Back here, enter your Gmail address and the app password/)
    expect(help).toMatch(/Nothing goes in \.env, and no restart is needed/)
  })

  it('links the Google and Gmail pages from the steps, opening in a new tab', async () => {
    render(<MemoryRouter initialEntries={['/settings']}><Settings /></MemoryRouter>)
    fireEvent.mouseEnter(await waitFor(() => screen.getByLabelText('How to connect Gmail')))
    const apppasswords = screen.getByRole('link', { name: 'myaccount.google.com/apppasswords' })
    expect(apppasswords.getAttribute('href')).toBe('https://myaccount.google.com/apppasswords')
    expect(apppasswords.getAttribute('target')).toBe('_blank')
    expect(screen.getByRole('link', { name: 'Gmail settings' }).getAttribute('href'))
      .toBe('https://mail.google.com/mail/u/0/#settings/fwdandpop')
  })

  it('the Gmail row takes the address and app password once the status has loaded', async () => {
    render(<MemoryRouter initialEntries={['/settings']}><Settings /></MemoryRouter>)
    expect(await waitFor(() => screen.getByLabelText('Gmail address'))).toBeTruthy()
    expect(screen.getByLabelText('Gmail app password')).toBeTruthy()
  })
})
