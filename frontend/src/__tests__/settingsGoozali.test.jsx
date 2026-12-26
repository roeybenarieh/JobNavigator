import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

vi.mock('../api', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  authFailure: () => null,
}))
globalThis.__APP_VERSION__ = 'test'
const api = (await import('../api')).default
const { default: Settings } = await import('../screens/Settings')
const OWNER = { id: 'o1', name: 'Jordan', color: '#2f6fed', role: 'owner', has_pin: false }

beforeEach(() => {
  vi.clearAllMocks()
  api.get.mockImplementation((path) => Promise.resolve({ data: {
    '/auth/me': { account: OWNER, accounts_count: 1, owner_has_pin: false },
    '/accounts': { accounts: [{ ...OWNER, is_self: true }], max_accounts: 5, self_id: 'o1' },
    '/resumes': [],
    '/settings': { cover_letter_voice_presets: [], autofill_field_patterns: {}, autofill_option_synonyms: {} },
    '/gmail/status': { status: 'none', address: null },
  }[path] ?? {} }))
  api.post.mockResolvedValue({ data: { ok: true, mapped_jobs: 100, unmapped_jobs: 3 } })
  api.patch.mockResolvedValue({ data: {} })
})
afterEach(cleanup)

describe('Settings › Goozali', () => {
  it('checks the website and reports incomplete map coverage', async () => {
    render(<MemoryRouter initialEntries={['/settings']}><Settings /></MemoryRouter>)
    fireEvent.click(await waitFor(() => screen.getByText('Check Goozali')))
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/settings/goozali/check'))
    expect(await screen.findByText(/100 mapped.*3 unmapped/i)).toBeTruthy()
  })
})
