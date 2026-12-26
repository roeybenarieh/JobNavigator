// The checks behind "Review before applying". They read what is already saved (the persona's links and answers, the
// résumé) and the files the app makes. They do not judge the job: an open question is only checked for being short,
// and a blank or stock answer is flagged. Answers that contradict each other, or the job, are not checked here.

export const GENERIC_PHRASES = [
  'team player', 'hard worker', 'hard-working', 'hard working', 'passionate about', 'detail-oriented',
  'detail oriented', 'self-starter', 'results-driven', 'results driven', 'go-getter', 'fast learner',
  'think outside the box', 'synergy', 'people person',
]

export const PARSE_WARNINGS = {
  no_text: 'No text was extracted locally. Check the file before applying; another parser may behave differently.',
  glyphs: 'Some letters have no text mapping, so search and parsers may see gaps.',
  spaced: 'Some words are spaced out letter by letter, which parsers can split apart.',
  header_only: 'Some details sit only in the header or footer, which some parsers skip.',
}

const OPEN_QUESTION = /^(why|what|describe|tell|how|explain)\b/i
const str = (value) => (typeof value === 'string' ? value : '')

// The persona's saved answers as {question, answer} pairs. The bank holds canonical pairs, legacy {question: answer}
// objects, or single-key entries; each becomes a pair, and an entry with neither half is dropped.
export function qaEntries(persona) {
  const raw = persona?.qa_bank
  const list = Array.isArray(raw) ? raw : (raw && typeof raw === 'object'
    ? Object.entries(raw).map(([question, answer]) => ({ question, answer })) : [])
  const pairs = []
  for (const item of list) {
    if (!item || typeof item !== 'object') continue
    const canonical = 'question' in item || 'answer' in item
    let question = canonical ? str(item.question) : ''
    let answer = canonical ? str(item.answer) : ''
    if (!canonical) {
      const [key, value] = Object.entries(item)[0] || []
      question = key || ''
      answer = str(value)
    }
    if (question.trim() || answer.trim()) pairs.push({ question: question.trim(), answer: answer.trim() })
  }
  return pairs
}

export function answerIssues({ question, answer }) {
  const text = answer.trim()
  if (!text) return [{ kind: 'blank' }]
  const issues = []
  const phrase = GENERIC_PHRASES.find((candidate) => text.toLowerCase().includes(candidate))
  if (phrase) issues.push({ kind: 'generic', phrase })
  if (OPEN_QUESTION.test(question.trim()) && text.split(/\s+/).length < 8) issues.push({ kind: 'short' })
  return issues
}

const LINK_FIELDS = [
  { key: 'linkedin', label: 'LinkedIn', host: 'linkedin.com' },
  { key: 'github', label: 'GitHub', host: 'github.com' },
  { key: 'portfolio', label: 'Portfolio', host: null },
]

export function linkChecks(persona) {
  const contact = persona?.contact || {}
  return LINK_FIELDS.map(({ key, label, host }) => {
    const value = str(contact[key]).trim()
    if (!value) return { key, label, value: '', status: 'missing' }
    if (!/\./.test(value) || /\s/.test(value)) return { key, label, value, status: 'check', note: 'This is not a web address.' }
    if (host && !value.toLowerCase().includes(host)) return { key, label, value, status: 'check', note: `Expected a ${label} address.` }
    return { key, label, value, status: 'ok' }
  })
}

// What a recruiter reads first: the name and title, the opening of the summary, and the two latest roles with their
// first bullets. Bold markup is dropped so the text reads as it will in the file.
export function firstScreen(resume) {
  const data = resume?.json_data || {}
  const header = data.header && typeof data.header === 'object' ? data.header : {}
  const summary = str(data.summary).trim()
  const roles = (Array.isArray(data.experience) ? data.experience : [])
    .filter((entry) => entry && typeof entry === 'object')
    .slice(0, 2)
  return {
    name: str(header.name).trim(),
    title: str(header.title).trim(),
    summary: summary.length > 220 ? `${summary.slice(0, 220).trimEnd()}…` : summary,
    roles: roles.map((entry) => ({
      title: str(entry.title),
      company: str(entry.company),
      date: str(entry.date || entry.dates),
      bullets: (Array.isArray(entry.bullets) ? entry.bullets : [])
        .filter((bullet) => typeof bullet === 'string' && bullet.trim())
        .slice(0, 2)
        .map((bullet) => bullet.replace(/\*\*/g, '')),
    })),
  }
}
