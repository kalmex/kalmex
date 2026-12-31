// Links that arrive by e-mail: Supabase confirmation and recovery links.
//   <app>/?token_hash=<hash>&type=signup|recovery  a confirmation or password-recovery link
// shell/auth/emailLinks.js opens the screen of the link; the screen uses the token and removes it from the address.

const AUTH_LINK_TYPES = ['signup', 'recovery', 'invite', 'magiclink', 'email', 'email_change']

// {token_hash, type} from a query string, or null.
export function parseAuthLink(search) {
  let params
  try { params = new URLSearchParams(String(search || '')) } catch { return null }
  const tokenHash = params.get('token_hash')
  const type = params.get('type')
  if (!tokenHash || !type || !AUTH_LINK_TYPES.includes(type)) return null
  return { token_hash: tokenHash, type }
}
