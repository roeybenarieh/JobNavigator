// InfoHover: the info glyph shows its help while it is hovered or focused, after a tap, and Escape
// dismisses it. The glyph is named by its label and described by the help bubble while it is open.
import { describe, it, expect, afterEach } from 'vitest'
import { render, screen, fireEvent, act, cleanup } from '@testing-library/react'
import { InfoHover } from '../ui'

const renderHelp = () => render(
  <InfoHover label="How to connect Gmail" width={300}>
    <div>Turn on 2-Step Verification</div>
  </InfoHover>
)

afterEach(cleanup)

describe('InfoHover', () => {
  it('shows its help while the glyph is hovered and hides it when the pointer leaves', () => {
    renderHelp()
    const glyph = screen.getByLabelText('How to connect Gmail')
    expect(screen.queryByRole('tooltip')).toBeNull()
    fireEvent.mouseEnter(glyph)
    expect(screen.getByRole('tooltip').textContent).toContain('Turn on 2-Step Verification')
    fireEvent.mouseLeave(glyph)
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('shows its help on keyboard focus and hides it on blur', () => {
    renderHelp()
    const glyph = screen.getByLabelText('How to connect Gmail')
    act(() => glyph.focus())
    expect(screen.getByRole('tooltip')).toBeTruthy()
    act(() => glyph.blur())
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('opens on a tap and closes on the next tap', () => {
    renderHelp()
    const glyph = screen.getByLabelText('How to connect Gmail')
    fireEvent.click(glyph)
    expect(screen.getByRole('tooltip')).toBeTruthy()
    fireEvent.click(glyph)
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('Escape dismisses the help, and hovering again brings it back', () => {
    renderHelp()
    const glyph = screen.getByLabelText('How to connect Gmail')
    act(() => glyph.focus())
    fireEvent.keyDown(glyph, { key: 'Escape' })
    expect(screen.queryByRole('tooltip')).toBeNull()
    fireEvent.mouseEnter(glyph)
    expect(screen.getByRole('tooltip')).toBeTruthy()
  })

  it('keeps the help open when focus moves from the glyph into a link inside it', () => {
    render(
      <InfoHover label="How to connect Gmail" width={300}>
        <a href="https://example.com">Open the page</a>
      </InfoHover>
    )
    const glyph = screen.getByLabelText('How to connect Gmail')
    act(() => glyph.focus())
    const link = screen.getByRole('link', { name: 'Open the page' })
    act(() => link.focus())
    expect(screen.getByRole('tooltip')).toBeTruthy()
    expect(document.activeElement).toBe(link)
  })

  it('describes the glyph with the help bubble only while the bubble is open', () => {
    renderHelp()
    const glyph = screen.getByLabelText('How to connect Gmail')
    expect(glyph.getAttribute('aria-describedby')).toBeNull()
    expect(glyph.getAttribute('aria-expanded')).toBe('false')
    fireEvent.mouseEnter(glyph)
    expect(glyph.getAttribute('aria-describedby')).toBe(screen.getByRole('tooltip').id)
    expect(glyph.getAttribute('aria-expanded')).toBe('true')
  })
})
