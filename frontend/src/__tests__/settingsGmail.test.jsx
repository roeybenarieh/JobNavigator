// MT-19 · Settings › Email classification › Gmail row: connect with an address and an app password,
// show what Google refused in words, disconnect after a confirmation. The API is mocked.
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react'

vi.mock('../api', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
  authFailure: () => null,
}))
globalThis.__APP_VERSION__ = 'test'
const api = (await import('../api')).default
const { GmailRow } = await import('../screens/Settings')

const setup = (gmail) => {
  const setGmail = vi.fn()
  const flash = vi.fn()
  const ask = vi.fn(() => Promise.resolve(true))
  render(<GmailRow gmail={gmail} setGmail={setGmail} flash={flash} ask={ask} />)
  return { setGmail, flash, ask }
}

const fill = (address, password) => {
  fireEvent.change(screen.getByLabelText('Gmail address'), { target: { value: address } })
  fireEvent.change(screen.getByLabelText('Gmail app password'), { target: { value: password } })
}

beforeEach(() => {
  vi.clearAllMocks()
  cleanup()
})

describe('Gmail row', () => {
  it('asks for an address and an app password when nothing is connected', () => {
    setup({ status: 'none', address: null })
    expect(screen.getByText('Not connected')).toBeTruthy()
    expect(screen.getByLabelText('Gmail app password').getAttribute('type')).toBe('password')
    expect(screen.getByLabelText('Connect')).toBeTruthy()
  })

  it('posts the address and the app password, then reports the connected account', async () => {
    api.post.mockResolvedValue({ data: { status: 'connected', address: 'me@gmail.com' } })
    const { setGmail, flash } = setup({ status: 'none', address: null })
    fill('me@gmail.com', 'abcd efgh ijkl mnop')
    fireEvent.click(screen.getByLabelText('Connect'))
    await waitFor(() => expect(setGmail).toHaveBeenCalledWith({ status: 'connected', address: 'me@gmail.com' }))
    expect(api.post).toHaveBeenCalledWith('/gmail/connect', { address: 'me@gmail.com', app_password: 'abcd efgh ijkl mnop' })
    expect(flash).toHaveBeenCalledWith('Gmail connected')
  })

  it('says in words what Google refused, and keeps the form', async () => {
    api.post.mockRejectedValue({ response: { status: 400, data: { detail: 'login_rejected', message: '[AUTHENTICATIONFAILED]' } } })
    const { setGmail, flash } = setup({ status: 'none', address: null })
    fill('me@gmail.com', 'wrong')
    fireEvent.click(screen.getByLabelText('Connect'))
    await waitFor(() => expect(flash).toHaveBeenCalledWith(expect.stringMatching(/Google refused/), true))
    expect(setGmail).not.toHaveBeenCalled()
    expect(screen.getByLabelText('Gmail address').value).toBe('me@gmail.com')
  })

  it('shows the connected address with Disconnect, and confirms before disconnecting', async () => {
    api.post.mockResolvedValue({ data: { status: 'none', address: null } })
    const { setGmail, ask } = setup({ status: 'connected', address: 'me@gmail.com' })
    expect(screen.getByText('Connected as me@gmail.com')).toBeTruthy()
    expect(screen.queryByLabelText('Gmail app password')).toBeNull()
    fireEvent.click(screen.getByLabelText('Disconnect'))
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/gmail/disconnect'))
    expect(ask).toHaveBeenCalledWith(expect.objectContaining({ danger: true }))
    expect(setGmail).toHaveBeenCalledWith({ status: 'none', address: null })
  })

  it('a refused password is shown as expired, with the form to connect a new one', () => {
    setup({ status: 'expired', address: 'me@gmail.com' })
    expect(screen.getByText(/Expired — Google refused the app password/)).toBeTruthy()
    expect(screen.getByLabelText('Gmail app password')).toBeTruthy()
  })
})
