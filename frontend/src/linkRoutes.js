// The choices the Open button offers for a job with more than one link (urls.outbound_routes on the server).
// An option says which referral parameters choosing it removes, so the dialog warns before it does.

const COPY = {
  employer: { label: 'Employer’s career site', detail: 'The company’s own posting page, checked against this job.' },
  saved: { label: 'As saved', detail: 'The link exactly as it came in, with any tags it carries.' },
  cleaned: { label: 'Source tags removed', detail: 'The same link without the tags that say where it came from.' },
}

export function routeCopy(option, job) {
  if (job?.source === 'goozali' && ['saved', 'cleaned'].includes(option?.key)) {
    const copy = COPY[option.key]
    return { ...copy, label: option.key === 'saved' ? 'Goozali source listing' : 'Goozali source listing without tags' }
  }
  return COPY[option?.key] || { label: option?.key || 'Link', detail: '' }
}

// Host and path of a link, without the query that carries the tags.
export function routeWhere(url) {
  try {
    const parts = new URL(url)
    return `${parts.hostname.replace(/^www\./, '')}${parts.pathname}`
  } catch {
    return url || ''
  }
}

export function routeWarning(option) {
  const names = (option?.referral || []).join(', ')
  return `Choosing this link may lose the referral (${names}) from the original link. The company may not credit the referral to the person who gave you the link.`
}
