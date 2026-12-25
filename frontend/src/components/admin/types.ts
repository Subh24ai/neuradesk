import type { Approval } from '../../lib/tickets'
import type { Audience } from '../AudiencePicker'

export interface TicketRow {
  ticket_id: string
  status: string
  category: string | null
  confidence: number | null
  resolution: string | null
  escalation_reason: string | null
  admin_note: string | null
  assignee_group: string | null
  priority: string | null
  user_email: string | null
  raw_text: string | null
  created_at: string
  assigned_to: string | null
  assigned_to_name: string | null
  /** When a person should have answered; null once someone did. */
  due_at: string | null
  overdue: boolean
  helpful: boolean | null
  desk: string
  /** An action failed and can be tried again. */
  can_retry: boolean
  approval: Approval | null
}

export interface Stats {
  total: number
  resolved: number
  auto_resolved: number
  human_resolved: number
  escalated: number
  pending: number
  processing: number
  failed: number
  awaiting_confirmation: number
  cancelled: number
  awaiting_approval: number
  awaiting_details: number
  rejected: number
  overdue: number
  /** Assigned to the signed-in admin and still open. */
  mine: number
  /** Questions the documents didn't answer. */
  gaps: number
  /** The teams whose tickets this person sees. */
  desks: string[]
  /** Answers to "Did this solve it?". */
  feedback: { yes: number; no: number; by_category: { category: string; yes: number; no: number }[] }
}

export interface Member {
  id: string
  email: string
  role: string
  first_name?: string
  last_name?: string
  team?: string | null
  manager_id?: string | null
  is_active?: boolean
  created_at: string
}

/** Someone a ticket can be given to. */
export interface Staff { id: string; name: string; desks: string[] }

export const nameOf = (m: Member) => [m.first_name, m.last_name].filter(Boolean).join(' ') || m.email

export interface Invite {
  id: string
  code: string
  note: string | null
  used_at: string | null
  used_by_email: string | null
  expires_at: string | null
  created_at: string
}

export interface KbDoc {
  id: string
  title: string
  content: string
  source_type?: string | null
  file_name?: string | null
  /** Set when the text seems to give instructions to the AI. */
  security_warning?: string | null
  audience: Audience['audience']
  teams: string[]
  created_at: string
}
