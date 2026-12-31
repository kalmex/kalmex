// E-mail links: which addresses carry a confirmation or recovery link of the sign-in service.
import { parseAuthLink } from './authLinks.js'

let failed = 0
const check = (label, condition) => {
  if (condition) console.log('PASS ' + label)
  else { failed += 1; console.log('FAIL ' + label) }
}

check('a sign-up link is read', JSON.stringify(parseAuthLink('?token_hash=abc123&type=signup')) === '{"token_hash":"abc123","type":"signup"}')
check('a recovery link is read', parseAuthLink('?type=recovery&token_hash=xyz')?.type === 'recovery')
check('an unknown type is ignored', parseAuthLink('?token_hash=abc&type=other') === null)
check('half a link is ignored', parseAuthLink('?token_hash=abc') === null && parseAuthLink('?type=signup') === null)

console.log(failed ? `\n${failed} failed` : '\nall passed')
if (failed) throw new Error(`${failed} checks failed`)
