import React from 'react'
import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render } from '@testing-library/react'
import LinkRouteDialog from '../LinkRouteDialog'
import { routeCopy, routeWarning, routeWhere } from '../linkRoutes'

const REFERRAL = 'https://dreamgroup.com/comeet-positions/senior-backend-engineer-detection-0336d?coref=1.11.pCE_1911'
const CLEANED = 'https://dreamgroup.com/comeet-positions/senior-backend-engineer-detection-0336d'
const JOB = {
  title: 'Backend engineer',
  company: 'Dream Group',
  link_options: [
    { key: 'saved', url: REFERRAL, removes: [], referral: [], strips_referral: false, default: true },
    { key: 'cleaned', url: CLEANED, removes: ['coref'], referral: ['coref'], strips_referral: true, default: false },
  ],
}

describe('routes', () => {
  it('names a route and says where it goes without the tags', () => {
    expect(routeCopy({ key: 'employer' }).label).toBe('Employer’s career site')
    expect(routeCopy({ key: 'other' }).label).toBe('other')
    expect(routeWhere('https://www.dreamgroup.com/comeet/job?coref=1')).toBe('dreamgroup.com/comeet/job')
    expect(routeWhere('not a link')).toBe('not a link')
  })

  it('distinguishes a Goozali source listing from the employer route', () => {
    const job = { source: 'goozali' }
    expect(routeCopy({ key: 'saved' }, job).label).toBe('Goozali source listing')
    expect(routeCopy({ key: 'employer' }, job).label).toBe('Employer’s career site')
  })

  it('warns by naming the referral parameter it removes', () => {
    const warning = routeWarning({ referral: ['coref'] })
    expect(warning).toContain('coref')
    expect(warning).toContain('may lose the referral')
  })
})

describe('LinkRouteDialog', () => {
  it('shows the default and the choice that removes a referral', () => {
    const { getByText } = render(<LinkRouteDialog job={JOB} onOpen={() => {}} onClose={() => {}} />)
    expect(getByText('As saved')).toBeTruthy()
    expect(getByText('Default')).toBeTruthy()
    expect(getByText('Removes referral')).toBeTruthy()
  })

  it('opens a choice that keeps the link at once', () => {
    const onOpen = vi.fn()
    const { getByText } = render(<LinkRouteDialog job={JOB} onOpen={onOpen} onClose={() => {}} />)
    fireEvent.click(getByText('As saved'))
    expect(onOpen).toHaveBeenCalledWith(REFERRAL, { referral: true })
  })

  it('asks before a choice removes a referral, and keeps the referral if asked to', () => {
    const onOpen = vi.fn()
    const { getByText, queryByText } = render(<LinkRouteDialog job={JOB} onOpen={onOpen} onClose={() => {}} />)
    fireEvent.click(getByText('Source tags removed'))
    expect(onOpen).not.toHaveBeenCalled()
    expect(getByText('Remove the referral?')).toBeTruthy()
    fireEvent.click(getByText('Keep the referral'))
    expect(onOpen).not.toHaveBeenCalled()
    expect(queryByText('Remove the referral?')).toBeNull()
  })

  it('opens the cleaned link once the candidate confirms removing the referral', () => {
    const onOpen = vi.fn()
    const { getByText } = render(<LinkRouteDialog job={JOB} onOpen={onOpen} onClose={() => {}} />)
    fireEvent.click(getByText('Source tags removed'))
    fireEvent.click(getByText('Open without it'))
    expect(onOpen).toHaveBeenCalledWith(CLEANED)
  })

  it('lets the user open an opaque referral link without stripping it', () => {
    const onOpen = vi.fn()
    const { getByLabelText, getByText } = render(<LinkRouteDialog job={JOB} onOpen={onOpen} onClose={() => {}} />)
    fireEvent.change(getByLabelText('Referral link'), { target: { value: 'https://jobs.example.com/role?utm_source=opaque123' } })
    fireEvent.click(getByText('Open referral link'))
    expect(onOpen).toHaveBeenCalledWith('https://jobs.example.com/role?utm_source=opaque123', { referral: true })
  })
})
