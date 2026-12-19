import type { IconName } from '../components/ui'

export interface Template {
  label: string
  text: string
  icon: IconName
}

// Fill-in requests: the [bracketed] parts are what the agents need to act on their own.
export const TEMPLATE_GROUPS: { group: string; items: Template[] }[] = [
  {
    group: 'IT',
    items: [
      { label: 'Reset my password', text: "I forgot my password and can't sign in.", icon: 'lock' },
      { label: 'Get access to something', text: 'I need access to [system or shared drive] for [reason].', icon: 'key' },
      { label: 'Install software', text: 'Please install [software name] on my laptop. I need it for [reason].', icon: 'download' },
      { label: 'Fix my VPN', text: "My VPN won't connect. The error says: [error message].", icon: 'wifi' },
      { label: 'Report an outage', text: '[System or service] is down for [me / my team] since [time].', icon: 'warning' },
    ],
  },
  {
    group: 'HR',
    items: [
      { label: 'Request leave', text: "I'd like to take annual leave from [start date] to [end date].", icon: 'calendar' },
      { label: 'Ask about a policy', text: 'What is our policy on [topic]?', icon: 'book' },
    ],
  },
]

const BLANKS = TEMPLATE_GROUPS.flatMap((g) => g.items.flatMap((t) => t.text.match(/\[[^\]]+\]/g) ?? []))

/**
 * The first template blank still to fill in. Only our own blanks count: people paste
 * log lines such as "[ERROR] disk full", and those must be accepted.
 */
export function firstBlank(text: string): { start: number; end: number } | null {
  let found: { start: number; end: number } | null = null
  for (const b of BLANKS) {
    const i = text.indexOf(b)
    if (i >= 0 && (!found || i < found.start)) found = { start: i, end: i + b.length }
  }
  return found
}
