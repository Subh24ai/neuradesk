/** bcrypt reads 72 bytes at most; the server refuses longer passwords. */
const MAX_PASSWORD_BYTES = 72

export const PASSWORD_TOO_LONG = `That password is too long. Use ${MAX_PASSWORD_BYTES} characters or fewer. Accents and emoji count as more than one.`

export function isPasswordTooLong(password: string): boolean {
  return new TextEncoder().encode(password).length > MAX_PASSWORD_BYTES
}

/**
 * The message to show for a failed API call. Errors raised by our endpoints carry
 * `detail.error`; failed input validation carries a list of `{ msg }` instead.
 */
export function apiError(body: unknown, fallback: string): string {
  const detail = (body as { detail?: unknown } | null)?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) {
    const msg = (detail[0] as { msg?: string } | undefined)?.msg
    return msg ? msg.replace(/^Value error, /, '') : fallback
  }
  return (detail as { error?: string } | undefined)?.error ?? fallback
}
