// A Persona tailor has no parent_id, so the editor has no base to diff against. Its suggested
// bullets still need a decision: computeChanges must keep them rather than return nothing.
import { describe, it, expect } from 'vitest'
import { computeChanges } from '../screens/ResumeEditor'

const copy = {
  summary: 'Tailored summary',
  experience: [{ company: 'Acme', bullets: ['Built APIs'], suggested_bullets: ['Led the on-call rotation'] }],
  skills: { Languages: 'Go' },
}

describe('computeChanges without a base', () => {
  it('keeps the suggested bullets and reports no base diffs', () => {
    const changes = computeChanges(null, copy)
    expect(changes).toHaveLength(1)
    expect(changes[0]).toMatchObject({ kind: 'suggested', expIdx: 0, text: 'Led the on-call rotation' })
  })

  it('still diffs against a base when there is one', () => {
    const base = { summary: 'Base summary', experience: [{ company: 'Acme', bullets: ['Built APIs'] }], skills: {} }
    const kinds = computeChanges(base, copy).map((c) => c.kind)
    expect(kinds).toContain('modified')
    expect(kinds).toContain('suggested')
  })

  it('has nothing to review without a copy', () => {
    expect(computeChanges(null, null)).toEqual([])
  })
})
