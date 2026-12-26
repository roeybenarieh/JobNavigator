import React from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, waitFor } from '@testing-library/react'

vi.mock('../api', () => ({ default: { get: vi.fn() } }))
import api from '../api'
import ReviewBeforeApply from '../screens/ReviewBeforeApply'

const RESUME = {
  id: 'r1',
  name: 'Base CV',
  json_data: {
    header: { name: 'Dana Okonkwo', title: 'Product Manager' },
    summary: 'Product leader.',
    experience: [{ title: 'PM', company: 'Acme', date: '2020 - 2024', bullets: ['**Shipped** payments'] }],
  },
}
const PERSONA = {
  contact: { linkedin: 'linkedin.com/in/dana', github: '', portfolio: 'dana.dev' },
  qa_bank: [
    { question: 'Why this company?', answer: 'Mission.' },
    { question: 'Strengths?', answer: 'I am a team player.' },
  ],
}
const PARSE = {
  details: 3,
  note: 'A local check of the files this app exports.',
  pdf: { found: 2, total: 3, missing: [{ kind: 'Company', text: 'Acme' }], warnings: [], header_only: [] },
  docx: { found: 3, total: 3, missing: [], warnings: [], header_only: [] },
}

function answers() {
  api.get.mockImplementation((path) => {
    if (path === '/persona') return Promise.resolve({ data: PERSONA })
    if (path === '/resumes') return Promise.resolve({ data: [{ id: 'r1', name: 'Base CV' }] })
    if (path === '/resumes/r1') return Promise.resolve({ data: RESUME })
    if (path === '/resumes/r1/parse-check') return Promise.resolve({ data: PARSE })
    return Promise.reject(new Error(`unexpected request ${path}`))
  })
}

beforeEach(() => {
  api.get.mockReset()
  answers()
})

describe('ReviewBeforeApply', () => {
  it('shows the first screen, the links on the profile, and the answers to review', async () => {
    const { findByText, getByText } = render(
      <ReviewBeforeApply job={{ id: 'j1', title: 'Backend engineer', company: 'Acme', tailored_resume_id: null }} onClose={() => {}} />,
    )
    expect(await findByText(/Dana Okonkwo/)).toBeTruthy()
    expect(getByText(/Shipped payments/)).toBeTruthy()
    expect(getByText('linkedin.com/in/dana')).toBeTruthy()
    expect(getByText('Not on your profile')).toBeTruthy()
    expect(getByText(/Stock phrase/)).toBeTruthy()
    expect(getByText('2 saved · 2 to review')).toBeTruthy()
  })

  it('reads the files only when asked, and says which details are missing', async () => {
    const { findByText, getByText } = render(
      <ReviewBeforeApply job={{ id: 'j1', title: 'Backend engineer', company: 'Acme', tailored_resume_id: null }} onClose={() => {}} />,
    )
    await findByText(/Dana Okonkwo/)
    fireEvent.click(getByText('Check the PDF and Word files'))
    expect(await findByText('PDF: 2 of 3 details found')).toBeTruthy()
    expect(getByText('Not found: company “Acme”')).toBeTruthy()
    expect(getByText('Word: 3 of 3 details found')).toBeTruthy()
    expect(api.get).toHaveBeenCalledWith('/resumes/r1/parse-check')
  })

  it('uses the tailored copy for this job rather than listing base résumés', async () => {
    render(<ReviewBeforeApply job={{ id: 'j1', title: 'Backend engineer', company: 'Acme', tailored_resume_id: 'r1' }} onClose={() => {}} />)
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('/resumes/r1'))
    expect(api.get).not.toHaveBeenCalledWith('/resumes', expect.anything())
  })

  it('shows the rendered résumé and lets the user review a job-specific answer without saving it', async () => {
    const { findByTitle, getByLabelText, getByText } = render(
      <ReviewBeforeApply job={{ id: 'j1', title: 'Engineer', company: 'Acme', tailored_resume_id: 'r1' }} onClose={() => {}} />,
    )
    expect((await findByTitle('Résumé preview')).getAttribute('src')).toBe('/api/resumes/r1/preview')
    fireEvent.change(getByLabelText('Application question'), { target: { value: 'Why Acme?' } })
    fireEvent.change(getByLabelText('Your answer'), { target: { value: 'I built payment systems.' } })
    expect(getByText('Why Acme?')).toBeTruthy()
    expect(getByText('I built payment systems.', { selector: 'span' })).toBeTruthy()
  })
})
