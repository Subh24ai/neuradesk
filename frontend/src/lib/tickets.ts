import { api, type ApiResult } from './api'

// Shared ticket vocabulary for every screen that shows tickets, so a status can
// never mean one thing on the New Ticket page and another in My Tickets.

export type TicketStatus =
  | 'pending'
  | 'processing'
  | 'awaiting_confirmation'
  | 'awaiting_approval'
  | 'awaiting_details'
  | 'resolved'
  | 'escalated'
  | 'failed'
  | 'cancelled'
  | 'rejected'

/** Where the approval of a leave or access request stands. */
export interface Approval {
  status: 'pending' | 'approved' | 'rejected' | 'expired' | 'cancelled'
  summary: string
  who: string
  comment: string | null
  expires_at: string
  decided_at: string | null
}

export interface TicketSummary {
  ticket_id: string
  status: string
  raw_text: string | null
  category: string | null
  confidence: number | null
  resolution: string | null
  escalation_reason: string | null
  trace_url: string | null
  assignee_group?: string | null
  created_at: string
  assigned_to_name?: string | null
  /** The answer to "Did this solve it?". */
  helpful?: boolean | null
  can_reopen?: boolean
  approval?: Approval | null
}

export type Tone = 'working' | 'you' | 'done' | 'person' | 'failed' | 'closed'

interface StatusMeta {
  label: string
  tone: Tone
  /** True while the agents are still working: the page keeps refreshing. */
  inProgress?: boolean
  /** True when the employee must do something. */
  needsAction?: boolean
  /** True while someone else has to do something: the page looks for news now and then. */
  waitsForPerson?: boolean
}

export const STATUS_META: Record<TicketStatus, StatusMeta> = {
  pending: { label: 'Queued', tone: 'working', inProgress: true },
  processing: { label: 'Working on it', tone: 'working', inProgress: true },
  awaiting_confirmation: { label: 'Needs your OK', tone: 'you', needsAction: true },
  awaiting_details: { label: 'Needs your answer', tone: 'you', needsAction: true },
  awaiting_approval: { label: 'Waiting for approval', tone: 'person', waitsForPerson: true },
  resolved: { label: 'Resolved', tone: 'done' },
  escalated: { label: 'With support team', tone: 'person', waitsForPerson: true },
  failed: { label: 'Failed', tone: 'failed' },
  cancelled: { label: 'Cancelled', tone: 'closed' },
  rejected: { label: 'Not approved', tone: 'closed' },
}

export function statusMeta(status: string): StatusMeta {
  return STATUS_META[status as TicketStatus] ?? { label: 'Unknown', tone: 'closed' }
}

export const CATEGORY_LABEL: Record<string, string> = {
  password_reset: 'Password reset',
  access_request: 'Access request',
  software_install: 'Software install',
  incident_report: 'Incident',
  leave_approval: 'Leave',
  access_revoke: 'Remove access',
  account_lock: 'Lock account',
  account_delete: 'Delete account',
  unknown: 'General question',
}

/** Support teams as people know them; the server uses short codes. */
const TEAM_LABEL: Record<string, string> = {
  'hr-support': 'HR team',
  'sre-oncall': 'On-call engineers',
  'tier-2-support': 'Second-line support',
  'tier-1-support': 'First-line support',
}

export const DESK_LABEL: Record<string, string> = { it: 'IT', hr: 'HR' }

export const PRIORITY_LABEL: Record<string, string> = { CRITICAL: 'Critical', HIGH: 'High', MEDIUM: 'Medium', LOW: 'Low' }

export const ROLE_LABEL: Record<string, string> = { member: 'Member', it_support: 'IT support', hr_support: 'HR support', admin: 'Admin' }

/** Answers tickets of at least one team. */
export const isStaff = (role: string | undefined) => role === 'admin' || role === 'it_support' || role === 'hr_support'

export const teamLabel = (group: string | null | undefined) =>
  group ? (TEAM_LABEL[group] ?? group) : TEAM_LABEL['tier-1-support']

export const categoryLabel = (category: string | null | undefined) =>
  category ? (CATEGORY_LABEL[category] ?? category) : null

export type Decision = 'confirm-action' | 'cancel'

/** Go ahead with, or cancel, a change that waits for the employee's OK. */
export async function decideTicket(ticketId: string, token: string, decision: Decision): Promise<ApiResult<TicketSummary>> {
  const r = await api<TicketSummary>(`/tickets/${ticketId}/${decision}`, token, { method: 'POST' })
  // Locking or deleting the account ends this session. Asking who we are makes the
  // session guard sign the person out now, not at their next click.
  if (r.ok && r.data.status === 'resolved' && ['account_lock', 'account_delete'].includes(r.data.category ?? '')) await api('/auth/me', token)
  return r
}

/** Answer NeuraDesk's question; the request then goes on by itself. */
export async function answerQuestion(ticketId: string, token: string, text: string): Promise<ApiResult<TicketSummary>> {
  const sent = await api(`/tickets/${ticketId}/comments`, token, { method: 'POST', json: { content: text }, fallback: 'Your answer could not be sent.' })
  if (!sent.ok) return sent as ApiResult<TicketSummary>
  return api<TicketSummary>(`/tickets/${ticketId}`, token)
}

/** Are requests carried out for this organisation: for real, simulated, or by a person. */
export type Actions = 'connected' | 'demo' | 'none'
