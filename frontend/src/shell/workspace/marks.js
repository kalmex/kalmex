// The provider mark of a name in settings (the kit's ProviderMark). Every key the backend sends maps here:
// a key name from the connection list ("OPENAI_API_KEY", "GOOGLE_API_KEY", "OPENAI_COMPATIBLE_API_KEY"), a
// provider of the model lists ("anthropic", "openai", "google", "local"), and the usual
// other spellings. Google's AI shows its Gemini logo, so the Google logo stays the sign of Gmail and Calendar.
// A key with no mark of its own still gets the kit's letter tile (ProviderMark never draws an empty slot).
const ALIASES = {
  google: 'googleai', google_ai: 'googleai', googleai: 'googleai', gemini: 'googleai', google_gemini: 'googleai',
  openai: 'openai', gpt: 'openai', chatgpt: 'openai',
  anthropic: 'anthropic', claude: 'anthropic',
  openai_compatible: 'local', local: 'local', own: 'local',
  mistral: 'mistral'
}

export function markOf(provider) {
  const key = String(provider || '').trim().toLowerCase().replace(/[\s-]+/g, '_').replace(/(_api)?_key$/, '')
  return ALIASES[key] || key
}
