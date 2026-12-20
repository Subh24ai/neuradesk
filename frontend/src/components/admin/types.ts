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
}

export interface Member {
  id: string
  email: string
  role: string
  first_name?: string
  last_name?: string
  team?: string | null
  is_active?: boolean
  created_at: string
}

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
