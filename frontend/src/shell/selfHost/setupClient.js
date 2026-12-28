export const PROVIDERS = Object.freeze({ anthropic: 'ANTHROPIC_API_KEY', openai: 'OPENAI_API_KEY', google: 'GOOGLE_API_KEY' })

// The first screen's choices, in the order they are drawn. A fourth entry ("A model on this computer", part E4) is a
// choice of its own kind (no key); the screen reads this list, so adding it is one row here.
export const CHOICES = Object.freeze([
  { id: 'anthropic', kind: 'cloud' },
  { id: 'openai', kind: 'cloud' },
  { id: 'google', kind: 'cloud' },
  { id: 'local', kind: 'local' }             // "A model on this computer" (part E4): no key; it looks by itself (LocalModelBlock)
])

// Where a person gets a key of each provider (the words on the screen say it is paid)
export const KEY_PAGES = Object.freeze({ anthropic: 'console.anthropic.com', openai: 'platform.openai.com/api-keys', google: 'aistudio.google.com/apikey' })

/** True while the business holds no AI key of any provider (a key of any one ends the setup). */
export function noKeyHeld(view) {
  return !((view && view.connections) || []).some((item) => Object.values(PROVIDERS).includes(item.name) && item.set)
}

/** `check: false` (a hosted Kalmex has no free check route): the key is saved; the first real call tells if it works. */
export function setupClient(backend, settings, { check = true } = {}) {
  return {
    async needed(localSaved = async () => false) {
      const view = await settings.connections()
      // a key of any provider ends the setup; so does a model on this computer that was chosen (it is the person's own)
      return view.can_change && noKeyHeld(view) && !(await localSaved().catch(() => false))
    },
    check(provider, key) {
      if (!PROVIDERS[provider] || !key.trim()) throw new Error('invalid_key')
      return backend.json('/self-host/check-key', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ provider, key }) })
    },
    save(provider, key) {
      if (!PROVIDERS[provider] || !key.trim()) throw new Error('invalid_key')
      return settings.saveConnections({ [PROVIDERS[provider]]: key })
    },
    /** One press of "Save key": the free check first; a rejected key is never saved. `anyway` saves an unreachable one. */
    async saveChecked(provider, key, { anyway = false } = {}) {
      if (anyway || !check) return this.finish(provider, key)
      let status
      try { status = (await this.check(provider, key)).status } catch (error) { if (error && error.message === 'invalid_key') throw error; status = 'unavailable' }
      if (status !== 'ok') return { status }       // rejected or unreachable: nothing is saved (unreachable offers "save anyway")
      return this.finish(provider, key)
    },
    /** The key is saved, then tested by one real, smallest call (point 8g): `tested` is what the provider said of it
     *  (ok, rejected, no_credit, not_allowed, unreachable); never green for saved alone. */
    async finish(provider, key) {
      await this.save(provider, key)
      let tested = 'unreachable'
      try { tested = (await backend.json(`/ai/keys/${encodeURIComponent(provider)}/test`, { method: 'POST' })).state || 'unreachable' } catch { /* could not be tested */ }
      return { status: 'saved', tested }
    }
  }
}
