/** "19 December 2026" */
export function longDate(iso: string): string {
  return new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' })
}

/** "5 min ago", "yesterday", or "in 7 days" for a time still to come. */
export function relativeTime(iso: string): string {
  const diff = Date.now() - new Date(iso).getTime()
  const future = diff < 0
  const min = Math.floor(Math.abs(diff) / 60_000)
  if (min < 1) return future ? 'in a moment' : 'just now'
  const hours = Math.floor(min / 60)
  const days = Math.round(min / 1440)
  if (!future && hours >= 24 && days === 1) return 'yesterday'
  const span = min < 60 ? `${min} min` : hours < 24 ? `${hours} ${hours === 1 ? 'hour' : 'hours'}` : `${days} ${days === 1 ? 'day' : 'days'}`
  return future ? `in ${span}` : `${span} ago`
}
