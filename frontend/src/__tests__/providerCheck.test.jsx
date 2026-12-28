import React from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

vi.mock('../api', () => ({ default: { post: vi.fn() } }))
const api = (await import('../api')).default
const { default: ProviderCheck } = await import('../screens/ProviderCheck')

beforeEach(() => vi.clearAllMocks())
afterEach(cleanup)

describe('provider connection check', () => {
  it.each([['codex_cli', 'Codex CLI'], ['claude_code', 'Claude Code']])(
    'tests %s and reports the actual saved model', async (provider, label) => {
      let resolve
      api.post.mockReturnValue(new Promise((done) => { resolve = done }))
      render(<ProviderCheck provider={provider} label={label} accountId="owner" />)
      fireEvent.click(screen.getByRole('button', { name: `Test ${label} connection` }))
      expect(api.post).toHaveBeenCalledWith(`/llm/providers/${provider}/check`)
      expect(screen.getByRole('button', { name: `Test ${label} connection` }).disabled).toBe(true)
      resolve({ data: { ok: true, slot: 'Primary', model: 'saved-model', message: 'Connection successful.' } })
      expect(await screen.findByText(/Connection successful.*Primary.*saved-model/)).toBeTruthy()
    },
  )

  it('shows a useful failure without claiming success', async () => {
    api.post.mockResolvedValue({ data: { ok: false, model: 'my-model', slot: 'Scoring',
      message: 'The subscription login or token was rejected.' } })
    render(<ProviderCheck provider="codex_cli" label="Codex CLI" accountId="owner" />)
    fireEvent.click(screen.getByRole('button', { name: 'Test Codex CLI connection' }))
    expect(await screen.findByText(/subscription login or token was rejected/i)).toBeTruthy()
    expect(screen.queryByText(/Connection successful/)).toBeNull()
  })

  it('reports a network failure and does not retry', async () => {
    api.post.mockRejectedValue(new Error('Network error'))
    render(<ProviderCheck provider="claude_code" label="Claude Code" accountId="owner" />)
    fireEvent.click(screen.getByRole('button', { name: 'Test Claude Code connection' }))
    expect(await screen.findByText(/could not complete the check/i)).toBeTruthy()
    expect(api.post).toHaveBeenCalledTimes(1)
  })

  it('does not start a check while settings are being saved', () => {
    render(<ProviderCheck provider="codex_cli" label="Codex CLI" accountId="owner" saving />)
    const button = screen.getByRole('button', { name: 'Test Codex CLI connection' })
    expect(button.disabled).toBe(true)
    fireEvent.click(button)
    expect(api.post).not.toHaveBeenCalled()
  })

  it('discards an old result when the account or saved settings change', async () => {
    let resolve
    api.post.mockReturnValue(new Promise((done) => { resolve = done }))
    const { rerender } = render(<ProviderCheck provider="codex_cli" label="Codex CLI" accountId="a" revision="one" />)
    fireEvent.click(screen.getByRole('button', { name: 'Test Codex CLI connection' }))
    rerender(<ProviderCheck provider="codex_cli" label="Codex CLI" accountId="b" revision="two" />)
    resolve({ data: { ok: true, slot: 'Primary', model: 'old-model', message: 'Connection successful.' } })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Test Codex CLI connection' }).disabled).toBe(false))
    expect(screen.queryByText(/old-model/)).toBeNull()
  })
})
