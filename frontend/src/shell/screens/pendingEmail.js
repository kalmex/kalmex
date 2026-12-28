// The address a confirmation link was just sent to, kept for this browser tab only (so "send it again"
// still works after a reload). Never put in the page address.
const KEY = 'kalmex.pendingEmail'

export function rememberPendingEmail(email) {
  try { sessionStorage.setItem(KEY, email) } catch { /* private mode: the screen still works */ }
}

export function pendingEmail() {
  try { return sessionStorage.getItem(KEY) || '' } catch { return '' }
}

export function forgetPendingEmail() {
  try { sessionStorage.removeItem(KEY) } catch { /* nothing kept */ }
}
