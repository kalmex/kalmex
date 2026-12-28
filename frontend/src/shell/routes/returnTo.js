// Where to go after logging in: back to the page the person asked for, when it is a page of this app.

const AUTH_PAGES = /^\/(login|signup|reset|confirm|check-email)(\/|\?|#|$)/

/** A path inside the app, or the fallback. Never another site, never a sign-in page. */
export function safeNext(next, fallback = '/') {
  if (typeof next !== 'string' || !next) return fallback
  if (!next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\')) return fallback
  if (/[\u0000-\u001f]/.test(next)) return fallback
  if (AUTH_PAGES.test(next)) return fallback
  return next
}

/** The login address that brings the person back to where they are. */
export function loginPathFor({ pathname = '/', search = '', hash = '' } = {}) {
  const here = pathname + search + hash
  return here === '/' ? '/login' : `/login?next=${encodeURIComponent(here)}`
}
