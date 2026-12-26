// A tailored copy's changes are compared with its base. Approving them must leave them visible,
// and a copy whose base link is missing must be offered a way to link it.
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter, Routes, Route } from 'react-router-dom'

vi.mock('../api', async (importOriginal) => {
  const actual = await importOriginal()
  return { ...actual, default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } }
})
import api from '../api'
import ResumeEditor from '../screens/ResumeEditor'

const BASE_JSON = {
  header: { name: 'Ada', title: 'Engineer', contact_items: [] },
  summary: 'Backend engineer with five years of experience.',
  experience: [
    { company: 'Acme', title: 'Engineer', date: '2020', bullets: ['Built REST APIs in Python', 'Wrote unit tests'] },
    { company: 'Beta', title: 'Dev', date: '2018', bullets: ['Maintained the billing service'] },
  ],
  skills: { Languages: 'Python, Go' },
}
const COPY_JSON = {
  ...BASE_JSON,
  summary: 'Backend engineer building scalable REST APIs with five years of experience.',
  experience: [
    { company: 'Acme', title: 'Engineer', date: '2020', bullets: ['Built scalable REST APIs in Python', 'Wrote unit tests'], suggested_bullets: ['Led on-call rotation for the API team'] },
    { company: 'Beta', title: 'Dev', date: '2018', bullets: ['Maintained the billing service'] },
  ],
  skills: { Languages: 'Python, Go' },
}
const BASE = { id: 'base1', name: 'Base CV', is_base: true, parent_id: null, job_id: null, template: 'modern', page_format: 'letter', updated_at: null, json_data: BASE_JSON }
const JOB = { id: 'job1', company: 'Acme', title: 'Engineer', status: 'new', cv_scores: {} }

const tailoringMarks = () => document.querySelectorAll('[title="Changed by tailoring"], [title="Added by tailoring"]').length

function mockApi(id, parentId) {
  const COPY = { id, name: 'Base CV → Acme — Engineer', is_base: false, parent_id: parentId, job_id: 'job1', template: 'modern', page_format: 'letter', updated_at: null, json_data: COPY_JSON }
  api.get.mockImplementation(async (url) => {
    if (url === `/resumes/${id}`) return { data: COPY }
    if (url === '/resumes/base1') return { data: BASE }
    if (url === '/resumes') return { data: [BASE] }
    if (url === '/resumes/templates') return { data: [] }
    if (url === '/settings') return { data: {} }
    if (url === '/jobs/job1') return { data: JOB }
    if (url === '/cover-letters') return { data: [] }
    if (url === `/resumes/${id}/tracer-stats`) return { data: [] }
    throw new Error(`not mocked: ${url}`)
  })
  api.patch.mockResolvedValue({ data: {} })
  api.post.mockResolvedValue({ data: {} })
}

const openEditor = (id) => render(
  <MemoryRouter initialEntries={[`/resumes/${id}`]}>
    <Routes><Route path="/resumes/:id" element={<ResumeEditor />} /></Routes>
  </MemoryRouter>
)

const approveReview = async (label) => {
  fireEvent.click(await screen.findByRole('button', { name: label }, { timeout: 5000 }))
  fireEvent.click(screen.getByRole('button', { name: 'Done reviewing' }))
  await waitFor(() => expect(screen.queryByRole('button', { name: 'Done reviewing' })).toBeNull())
}

describe('tailored copy changes after approval', () => {
  beforeEach(() => {
    localStorage.clear()
    api.get.mockReset()
    api.patch.mockReset()
    api.post.mockReset()
  })

  it('keeps the applied changes visible when the copy is linked to its base', async () => {
    mockApi('copyA', 'base1')
    openEditor('copyA')
    await approveReview('Review 3 changes')
    expect(tailoringMarks()).toBeGreaterThanOrEqual(2)
    fireEvent.click(screen.getByTitle('More'))
    expect(screen.getByText('Review changes')).toBeTruthy()
    expect(screen.getByText(/3 applied/)).toBeTruthy()
  })

  it('links a copy with no base, then shows its changes', async () => {
    mockApi('copyB', null)
    openEditor('copyB')
    await approveReview('Review 1 change')
    expect(tailoringMarks()).toBe(0)

    fireEvent.click(screen.getByText(/not linked to a base/))
    fireEvent.click(await screen.findByText('Base CV'))
    fireEvent.click(screen.getByRole('button', { name: 'Link base' }))

    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/resumes/copyB', { parent_id: 'base1' }))
    await waitFor(() => expect(tailoringMarks()).toBeGreaterThanOrEqual(2))
    expect(screen.queryByText(/not linked to a base/)).toBeNull()
  })
})
