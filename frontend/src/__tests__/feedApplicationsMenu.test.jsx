// Jobs feed: the Applications menu hides the jobs at companies with an application in the ticked stages.
import { describe, it, expect, beforeEach, vi } from 'vitest'
import { render, screen, fireEvent, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import V2JobFeed from '../screens/JobFeed'

vi.mock('../api', () => ({
  default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() },
}))
const api = (await import('../api')).default

const FACETS = {
  companies: [], sources: [], h1b_verdicts: [], statuses: [], locations: [], arrangements: [],
  score_bands: [], open_states: [], link_kinds: [],
  application_statuses: [
    { name: 'applied', count: 1 }, { name: 'interview', count: 0 },
    { name: 'offer', count: 2 }, { name: 'rejected', count: 4 },
  ],
}

const mockApi = () => {
  api.get.mockImplementation((path) => {
    if (path === '/jobs') return Promise.resolve({ data: { total: 0, jobs: [] } })
    if (path === '/jobs/facets') return Promise.resolve({ data: FACETS })
    if (path === '/jobs/feed-stats') return Promise.resolve({ data: { arrived_today: 0, unscored: 0 } })
    return Promise.resolve({ data: [] })
  })
  api.post.mockResolvedValue({ data: {} })
  api.patch.mockResolvedValue({ data: {} })
  api.delete.mockResolvedValue({ data: {} })
}

const renderFeed = () => render(<MemoryRouter><V2JobFeed /></MemoryRouter>)
const trigger = () => screen.getByRole('button', { name: /^(Applications|Hide ·)/ })
const item = (label) => screen.getByRole('menuitem', { name: new RegExp(label) })
const paramsOf = (path) => api.get.mock.calls.filter(([p]) => p === path).map(([, cfg]) => cfg.params)

describe('Jobs feed · Applications menu', () => {
  beforeEach(() => { vi.clearAllMocks(); localStorage.clear(); sessionStorage.clear() })

  it('lists each application stage with its count and says what it does', async () => {
    mockApi()
    renderFeed()
    fireEvent.click(await screen.findByRole('button', { name: /Applications/ }))
    await waitFor(() => expect(within(item('Rejected')).getByText('4')).toBeTruthy())
    expect(within(item('Applied')).getByText('1')).toBeTruthy()
    expect(within(item('Interview')).getByText('0')).toBeTruthy()
    expect(within(item('Offer')).getByText('2')).toBeTruthy()
    expect(screen.getByText(/Hides jobs at companies with an application/)).toBeTruthy()
  })

  it('hides the ticked stages in the list and facet requests, and clears them', async () => {
    mockApi()
    renderFeed()
    fireEvent.click(await screen.findByRole('button', { name: /Applications/ }))
    fireEvent.click(item('Offer'))
    fireEvent.click(item('Applied'))
    await waitFor(() => expect(paramsOf('/jobs').at(-1)).toEqual(
      expect.objectContaining({ exclude_application_status: 'offer,applied' })))
    await waitFor(() => expect(paramsOf('/jobs/facets').at(-1)).toEqual(
      expect.objectContaining({ exclude_application_status: 'offer,applied' })))
    expect(trigger().textContent).toContain('Hide · Applied, Offer')

    fireEvent.click(within(trigger()).getByTitle('Clear'))
    await waitFor(() => expect(paramsOf('/jobs').at(-1)).not.toHaveProperty('exclude_application_status'))
    expect(trigger().textContent).not.toContain('Hide')
  })
})
