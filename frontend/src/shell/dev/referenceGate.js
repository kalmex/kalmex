// Both gates are required. Production builds discard the developer page even if the flag is set.
export const referenceEnabled = (env, pathname) => env.DEV === true &&
  env.VITE_KALMEX_KIT_REFERENCE === '1' && pathname === '/dev/kit';

export function referencePage(env, pathname) {
  return referenceEnabled(env, pathname) ? import('./KitReference.jsx') : null;
}
