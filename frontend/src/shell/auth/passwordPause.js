const KEY = 'kalmex-password-pause'

export function readPasswordPause() {
  try { return sessionStorage.getItem(KEY) || '' } catch { return '' }
}

export function rememberPasswordPause(email) {
  try { sessionStorage.setItem(KEY, email) } catch { /* the current page still shows the pause */ }
}

export function forgetPasswordPause() {
  try { sessionStorage.removeItem(KEY) } catch { /* storage can be unavailable */ }
}
