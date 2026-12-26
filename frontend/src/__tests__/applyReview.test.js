import { describe, expect, it } from 'vitest'
import { answerIssues, firstScreen, linkChecks, qaEntries } from '../applyReview'

describe('qaEntries', () => {
  it('reads canonical pairs, single-key entries, and drops the empty ones', () => {
    expect(qaEntries({ qa_bank: [
      { question: 'Why us?', answer: 'Mission.' },
      { 'Salary?': '120k' },
      { question: '', answer: '' },
      'junk',
    ] })).toEqual([{ question: 'Why us?', answer: 'Mission.' }, { question: 'Salary?', answer: '120k' }])
  })

  it('reads a legacy bank kept as one object', () => {
    expect(qaEntries({ qa_bank: { 'Notice period?': '30 days' } })).toEqual([{ question: 'Notice period?', answer: '30 days' }])
  })

  it('is empty without a bank', () => {
    expect(qaEntries({})).toEqual([])
    expect(qaEntries(null)).toEqual([])
  })
})

describe('answerIssues', () => {
  it('flags a blank answer', () => {
    expect(answerIssues({ question: 'Why?', answer: '   ' })).toEqual([{ kind: 'blank' }])
  })

  it('names the stock phrase it finds', () => {
    expect(answerIssues({ question: 'Strengths?', answer: 'I am a team player who ships software every week.' }))
      .toEqual([{ kind: 'generic', phrase: 'team player' }])
  })

  it('flags a short answer only to an open question', () => {
    expect(answerIssues({ question: 'Why this company?', answer: 'Mission.' })).toEqual([{ kind: 'short' }])
    expect(answerIssues({ question: 'Are you authorized to work here?', answer: 'Yes' })).toEqual([])
  })

  it('passes a specific answer', () => {
    expect(answerIssues({
      question: 'Why this company?',
      answer: 'You run the payments ledger I rebuilt at my last job, and I want to keep working on it.',
    })).toEqual([])
  })
})

describe('linkChecks', () => {
  it('marks each link as present, missing, or in need of a look', () => {
    const checks = linkChecks({ contact: { linkedin: 'linkedin.com/in/dana', github: 'dana', portfolio: 'dana.dev' } })
    expect(checks.map((check) => [check.key, check.status])).toEqual([
      ['linkedin', 'ok'], ['github', 'check'], ['portfolio', 'ok'],
    ])
  })

  it('marks empty fields as missing', () => {
    expect(linkChecks({ contact: {} }).map((check) => check.status)).toEqual(['missing', 'missing', 'missing'])
  })

  it('expects a LinkedIn link to name LinkedIn', () => {
    const [linkedin] = linkChecks({ contact: { linkedin: 'github.com/dana' } })
    expect(linkedin).toMatchObject({ status: 'check', note: 'Expected a LinkedIn address.' })
  })
})

describe('firstScreen', () => {
  it('shows the name, title, summary, and the two latest roles with their first bullets', () => {
    const screen = firstScreen({ json_data: {
      header: { name: 'Dana Okonkwo', title: 'Product Manager' },
      summary: 'Product leader.',
      experience: [
        { title: 'PM', company: 'Acme', date: '2020 - 2024', bullets: ['**Shipped** payments', 'Cut cost 20%', 'Third'] },
        { title: 'Analyst', company: 'Beta', dates: '2018 - 2020', bullets: [] },
        { title: 'Intern', company: 'Gamma', bullets: ['Old'] },
      ],
    } })
    expect(screen).toEqual({
      name: 'Dana Okonkwo',
      title: 'Product Manager',
      summary: 'Product leader.',
      roles: [
        { title: 'PM', company: 'Acme', date: '2020 - 2024', bullets: ['Shipped payments', 'Cut cost 20%'] },
        { title: 'Analyst', company: 'Beta', date: '2018 - 2020', bullets: [] },
      ],
    })
  })

  it('shortens a long summary', () => {
    const { summary } = firstScreen({ json_data: { summary: 'word '.repeat(100) } })
    expect(summary.endsWith('…')).toBe(true)
    expect(summary.length).toBeLessThanOrEqual(221)
  })

  it('copes with no résumé', () => {
    expect(firstScreen(null)).toEqual({ name: '', title: '', summary: '', roles: [] })
  })
})
