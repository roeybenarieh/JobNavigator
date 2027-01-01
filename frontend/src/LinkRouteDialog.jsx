import React, { useState } from 'react'
import { Band, Button, ChoiceModal, Helper, Input, Tag } from './ui'
import { routeCopy, routeWarning, routeWhere } from './linkRoutes'

// Chooses which link Open takes for a job that has more than one (the job's link_options). The default is the
// link Open already takes; a choice that removes a referral asks first, and keeping the referral is the easy way out.
export default function LinkRouteDialog({ job, onOpen, onClose }) {
  const [pending, setPending] = useState(null)
  const [referralLink, setReferralLink] = useState('')
  const [invalid, setInvalid] = useState(false)
  const options = job.link_options || []
  const choose = (option) => (option.strips_referral
    ? setPending(option)
    : onOpen(option.url, { referral: option.key === 'saved' }))
  const sub = [job.title, job.company].filter(Boolean).join(' · ')

  if (pending) {
    return (
      <ChoiceModal width={520} title="Remove the referral?" sub={sub} onClose={onClose} bodyGap={12}>
        <Helper>{routeWarning(pending)}</Helper>
        <div style={{ display: 'flex', gap: 9, justifyContent: 'flex-end' }}>
          <Button variant="secondary" size="sm" onClick={() => setPending(null)}>Keep the referral</Button>
          <Button size="sm" onClick={() => onOpen(pending.url)}>Open without it</Button>
        </div>
      </ChoiceModal>
    )
  }

  return (
    <ChoiceModal width={520} title="Open this posting" sub={sub} cancel="Close" onClose={onClose} bodyGap={10}>
      {options.map((option) => {
        const copy = routeCopy(option, job)
        return (
          <Band key={option.key} onClick={() => choose(option)} title={routeWhere(option.url)} ariaLabel={copy.label}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 13, fontWeight: 500 }}>{copy.label}</span>
                {option.default && <Tag tone="accent">Default</Tag>}
                {option.strips_referral && <Tag tone="warn">Removes referral</Tag>}
              </div>
              <Helper>{copy.detail}</Helper>
              <Helper>{routeWhere(option.url)}</Helper>
            </div>
          </Band>
        )
      })}
      <LabelledReferral value={referralLink} onChange={(value) => { setReferralLink(value); setInvalid(false) }} />
      {invalid && <Helper>Enter a complete http or https link.</Helper>}
      <Button variant="secondary" size="sm" onClick={() => {
        try {
          const parsed = new URL(referralLink.trim())
          if (!['https:', 'http:'].includes(parsed.protocol)) throw new Error('Unsupported link')
          onOpen(referralLink.trim(), { referral: true })
        } catch { setInvalid(true) }
      }}>Open referral link</Button>
    </ChoiceModal>
  )
}

function LabelledReferral({ value, onChange }) {
  return <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
    <Helper>Have a referral link? Paste it here to keep its parameters and cookies, even if its source code is opaque.</Helper>
    <Input ariaLabel="Referral link" placeholder="https://…" value={value} onChange={onChange} />
  </div>
}
