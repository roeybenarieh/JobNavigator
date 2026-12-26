import React, { useEffect, useMemo, useState } from 'react'
import api from '../api'
import { Button, Chip, ChoiceModal, Helper, Input, Label, Tag, Textarea } from '../ui'
import { PARSE_WARNINGS, answerIssues, firstScreen, linkChecks, qaEntries } from '../applyReview'

// One place to look before applying: the résumé as a recruiter's first screen sees it, whether its PDF and Word files
// read back with every detail (on request), the links on the profile, and the answers saved for autofill.
export default function ReviewBeforeApply({ job, onClose }) {
  const [persona, setPersona] = useState(null)
  const [bases, setBases] = useState([])
  const [resumeId, setResumeId] = useState(job.tailored_resume_id || null)
  const [resume, setResume] = useState(null)
  const [parse, setParse] = useState(null)
  const [failed, setFailed] = useState(false)
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState('')

  useEffect(() => {
    let live = true
    api.get('/persona').then(({ data }) => { if (live) setPersona(data) }).catch(() => { if (live) setFailed(true) })
    if (!job.tailored_resume_id) {
      api.get('/resumes', { params: { is_base: true } })
        .then(({ data }) => { if (live) setBases(Array.isArray(data) ? data : []) })
        .catch(() => { if (live) setFailed(true) })
    }
    return () => { live = false }
  }, [job.tailored_resume_id])

  useEffect(() => {
    if (!resumeId && bases.length) setResumeId(bases[0].id)
  }, [bases, resumeId])

  useEffect(() => {
    if (!resumeId) return undefined
    let live = true
    setResume(null)
    setParse(null)
    api.get(`/resumes/${resumeId}`).then(({ data }) => { if (live) setResume(data) }).catch(() => { if (live) setFailed(true) })
    return () => { live = false }
  }, [resumeId])

  const screen = useMemo(() => (resume ? firstScreen(resume) : null), [resume])
  const links = useMemo(() => (persona ? linkChecks(persona) : []), [persona])
  const answers = useMemo(() => qaEntries(persona).map((pair) => ({ ...pair, issues: answerIssues(pair) })), [persona])
  const flagged = answers.filter((pair) => pair.issues.length)
  const sub = [job.title, job.company].filter(Boolean).join(' · ')

  const runCheck = () => {
    const checkedId = resumeId
    setParse({ busy: true, resumeId: checkedId })
    api.get(`/resumes/${checkedId}/parse-check`)
      .then(({ data }) => setParse((current) => current?.resumeId === checkedId ? { result: data, resumeId: checkedId } : current))
      .catch(() => setParse((current) => current?.resumeId === checkedId ? { error: 'The check could not run for this résumé.', resumeId: checkedId } : current))
  }

  return (
    <ChoiceModal width={600} bodyMax={600} title="Review before applying" sub={sub} cancel="Close" onClose={onClose} bodyGap={18}>
      <section style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <Label>Résumé</Label>
        {!job.tailored_resume_id && bases.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
            {bases.map((base) => (
              <Chip key={base.id} on={String(base.id) === String(resumeId)} onClick={() => setResumeId(base.id)}>{base.name}</Chip>
            ))}
          </div>
        )}
        {resume && <Helper>{resume.name}</Helper>}
        {screen && <FirstScreen screen={screen} />}
        {resume && <Helper>Document preview; the employer’s review screen may look different.</Helper>}
        {resume && <iframe title="Résumé preview" src={`/api/resumes/${encodeURIComponent(resume.id)}/preview`}
          sandbox="" style={{ width: '100%', height: 360, border: '1px solid var(--line)', background: 'white' }} />}
        {!screen && !resumeId && !failed && <Helper>Tailor a résumé for this job, or add a base résumé, to review it.</Helper>}
        {!screen && resumeId && !failed && <Helper>Loading…</Helper>}
        {failed && <Helper>Something could not be loaded.</Helper>}
      </section>

      <section style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <Label>How the files read</Label>
        {!parse && <Button variant="secondary" size="sm" disabled={!resume} onClick={runCheck}>Check the PDF and Word files</Button>}
        {parse?.busy && <Helper>Reading the files…</Helper>}
        {parse?.error && <Helper>{parse.error}</Helper>}
        {parse?.result && <ParseResult result={parse.result} />}
      </section>

      <section style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <Label>Links on your profile</Label>
        <Helper>These are saved in your persona; check that the links you want are actually included in your résumé or application.</Helper>
        {!persona && <Helper>Loading…</Helper>}
        {links.map((link) => (
          <div key={link.key} style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 13, minWidth: 72 }}>{link.label}</span>
            {link.status === 'ok' && <Helper>{link.value}</Helper>}
            {link.status === 'missing' && <Tag>Not on your profile</Tag>}
            {link.status === 'check' && <><Helper>{link.value}</Helper><Tag tone="warn">{link.note}</Tag></>}
          </div>
        ))}
      </section>

      <section style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <Label>Saved answers</Label>
        {persona && answers.length === 0 && <Helper>No answers saved yet. You can save answers from Autofill to your persona.</Helper>}
        {answers.length > 0 && (
          <>
            <Helper>These are saved in your persona, not necessarily on this application.</Helper>
            <Helper>{answers.length} saved · {flagged.length} to review</Helper>
            {answers.map((pair, index) => (
              <div key={index} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                <span style={{ fontSize: 13 }}>{pair.question || 'Untitled question'}</span>
                <Helper>{pair.answer || 'No answer'}</Helper>
                {pair.issues.length > 0 && <Helper>{pair.issues.map(issueText).join(' · ')}</Helper>}
              </div>
            ))}
            <Helper>Not checked: answers against each other, or against this job. Those need the application’s own questions.</Helper>
          </>
        )}
      </section>
      <section style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
        <Label>Application-specific answer</Label>
        <Helper>Paste a question and answer to review them here. They stay in this dialog and are not submitted or saved.</Helper>
        <Input value={question} onChange={setQuestion} ariaLabel="Application question" placeholder="Application question" />
        <Textarea value={answer} onChange={setAnswer} ariaLabel="Your answer" placeholder="Your answer" rows={3} />
        {(question || answer) && <div>
          <span style={{ fontSize: 13 }}>{question || 'Untitled question'}</span>
          <Helper>{answer || 'No answer'}</Helper>
          {answerIssues({ question, answer }).map((issue, index) => <Helper key={index}>{issueText(issue)}</Helper>)}
        </div>}
      </section>
    </ChoiceModal>
  )
}

const issueText = (issue) => {
  if (issue.kind === 'generic') return `Stock phrase: “${issue.phrase}”`
  return issue.kind === 'blank' ? 'Blank' : 'Short for an open question'
}

function FirstScreen({ screen }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
      <span style={{ fontSize: 14, fontWeight: 600 }}>
        {screen.name || 'No name on the résumé'}
        {screen.title && <span style={{ fontWeight: 400, color: 'var(--muted)' }}>{` · ${screen.title}`}</span>}
      </span>
      {screen.summary && <Helper>{screen.summary}</Helper>}
      {screen.roles.map((role, index) => (
        <div key={index} style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <span style={{ fontSize: 13 }}>
            {[role.title, role.company].filter(Boolean).join(' at ')}
            {role.date ? ` (${role.date})` : ''}
          </span>
          {role.bullets.map((bullet, bulletIndex) => <Helper key={bulletIndex}>{`• ${bullet}`}</Helper>)}
        </div>
      ))}
    </div>
  )
}

function ParseResult({ result }) {
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
      {[['pdf', 'PDF'], ['docx', 'Word']].map(([key, label]) => <FormatResult key={key} label={label} data={result[key]} />)}
      <Helper>{result.note}</Helper>
    </div>
  )
}

function FormatResult({ label, data }) {
  if (!data) return null
  if (data.error) return <Helper>{`${label}: ${data.error}`}</Helper>
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <span style={{ fontSize: 13 }}>{`${label}: ${data.found} of ${data.total} details found`}</span>
      {data.missing.length > 0 && (
        <Helper>{`Not found: ${data.missing.map((item) => `${item.kind.toLowerCase()} “${item.text}”`).join(', ')}`}</Helper>
      )}
      {data.warnings.map((warning) => <Helper key={warning}>{PARSE_WARNINGS[warning] || warning}</Helper>)}
    </div>
  )
}
