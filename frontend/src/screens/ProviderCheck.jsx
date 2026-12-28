import React, { useEffect, useRef, useState } from 'react'
import api from '../api'
import { Button, Helper } from '../ui'

export default function ProviderCheck({ provider, label, accountId, revision, saving }) {
  const [pending, setPending] = useState(false)
  const [result, setResult] = useState(null)
  const generation = useRef(0)
  const mounted = useRef(false)

  useEffect(() => {
    mounted.current = true
    return () => { mounted.current = false }
  }, [])
  useEffect(() => {
    generation.current += 1
    setResult(null)
  }, [provider, accountId, revision])

  async function check() {
    if (pending || saving) return
    const current = generation.current
    setPending(true)
    setResult(null)
    try {
      const { data } = await api.post(`/llm/providers/${provider}/check`)
      if (mounted.current && current === generation.current) setResult(data)
    } catch {
      if (mounted.current && current === generation.current) {
        setResult({ ok: false, message: 'Could not complete the check; the request may have used quota. Check the backend connection before retrying.' })
      }
    } finally {
      if (mounted.current) setPending(false)
    }
  }

  return (
    <div style={{ display: 'grid', gap: 6, minWidth: 0 }}>
      <Button as="button" variant="secondary" size="sm" busy={pending} disabled={saving}
        ariaLabel={`Test ${label} connection`} onClick={check} style={{ justifySelf: 'start' }}>
        {pending ? 'Testing…' : 'Test connection'}
      </Button>
      <div role="status" aria-live="polite">
        {result && <Helper style={{ color: result.ok ? 'var(--accent)' : 'var(--bad)', overflowWrap: 'anywhere' }}>
          {result.message}{result.slot ? ` ${result.slot} · ${result.model || 'provider default model'}` : ''}
        </Helper>}
      </div>
    </div>
  )
}
