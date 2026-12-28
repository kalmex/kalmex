// What went wrong, in the app's own words. The sign-in service answers with its own codes; screens only
// ever see one of these, and each has a sentence in the translation file (auth.error.<code>).

export const AUTH_ERRORS = Object.freeze([
  'wrong_password', 'email_not_confirmed', 'link_expired', 'offline', 'service_down', 'weak_password',
  'invalid_email', 'rate_limited', 'mail_limited', 'mail_failed', 'session_missing', 'not_configured', 'unknown',
  // feature 1.11: two-step sign-in, passkeys, Google and Apple, leaked passwords
  'wrong_code', 'code_expired', 'code_locked', 'passkey_failed', 'two_step_needed', 'leaked_password', 'provider_failed'
])

const BY_CODE = {
  invalid_credentials: 'wrong_password',
  invalid_grant: 'wrong_password',
  email_not_confirmed: 'email_not_confirmed',
  otp_expired: 'link_expired',
  otp_disabled: 'link_expired',
  flow_state_expired: 'link_expired',
  flow_state_not_found: 'link_expired',
  bad_code_verifier: 'link_expired',
  weak_password: 'weak_password',
  validation_failed: 'invalid_email',
  email_address_invalid: 'invalid_email',
  email_address_not_authorized: 'invalid_email',
  over_request_rate_limit: 'rate_limited',
  over_email_send_rate_limit: 'mail_limited',
  session_not_found: 'session_missing',
  refresh_token_not_found: 'session_missing',
  bad_jwt: 'session_missing',
  mfa_verification_failed: 'wrong_code',
  mfa_challenge_expired: 'code_expired',
  mfa_factor_not_found: 'code_expired',
  mfa_challenge_not_found: 'code_expired',
  insufficient_aal: 'two_step_needed',
  bad_oauth_state: 'provider_failed',
  bad_oauth_callback: 'provider_failed',
  provider_disabled: 'provider_failed',
  oauth_provider_not_supported: 'provider_failed',
  access_denied: 'provider_failed'
}

/**
 * Turn any error from the sign-in service (or the network) into { code, detail }.
 * online: navigator.onLine at the time (false means the person is offline).
 */
export function toAuthError(error, { online = true } = {}) {
  if (!error) return null
  const name = String(error.name || '')
  const status = Number(error.status || 0)
  const raw = String(error.code || error.error_code || '')
  if (name === 'AuthSessionMissingError') return { code: 'session_missing', detail: error.message || '' }
  // the browser's passkey prompt was cancelled or failed (auth-js WebAuthnError)
  if (name === 'WebAuthnError' || /^ERROR_/.test(raw)) return { code: 'passkey_failed', detail: error.message || '' }
  // Supabase's leaked password protection (Have I Been Pwned): a weak password with the reason "pwned"
  if (raw === 'weak_password' && ((error.reasons || []).includes('pwned') || /known to be weak/i.test(String(error.message || '')))) {
    return { code: 'leaked_password', detail: error.message || '' }
  }
  if (BY_CODE[raw]) return { code: BY_CODE[raw], detail: error.message || '' }
  const message = String(error.message || '')
  // the sign-in service is up but its mail sender refused this address (it answers 500 "Error sending
  // confirmation email", "... recovery email", "... magic link email"): say so, not "could not reach"
  if (/error sending .*e-?mail/i.test(message)) return { code: 'mail_failed', detail: message }
  const unreachable = name === 'TypeError' || (name === 'AuthRetryableFetchError' && status === 0) ||
    /failed to fetch|networkerror|load failed|network request failed|internet disconnected/i.test(message)
  // offline: the device says so; unreachable while "online": the service or the way to it is down
  if (!online && (unreachable || name === 'AuthRetryableFetchError')) return { code: 'offline', detail: message }
  if (unreachable || name === 'AuthRetryableFetchError' || status >= 500) return { code: 'service_down', detail: message }
  if (status === 429) return { code: /email|mail/i.test(message) ? 'mail_limited' : 'rate_limited', detail: message }
  if (/invalid login credentials/i.test(String(error.message || ''))) return { code: 'wrong_password', detail: error.message }
  if (/expired|invalid.*link/i.test(String(error.message || ''))) return { code: 'link_expired', detail: error.message }
  return { code: 'unknown', detail: error.message || String(error) }
}
