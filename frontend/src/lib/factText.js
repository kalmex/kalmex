// As in stated_facts.store.fact_text, compare whole words only. Keep the original value on screen.
const phrase = text => text.toLowerCase().replace(/['\u2019]/g, '').replace(/[\s@.,!?:;]+/g, ' ').trim()

export function includesPhrase(value, label) {
  const key = phrase(label)
  return label === value || !!key && (' ' + phrase(value) + ' ').includes(' ' + key + ' ')
}

export function factText(fact, separator = ': ') {
  const label = String(fact.label ?? '').trim()
  const value = String(fact.value ?? '').trim()
  const sentence = /[.!?]$/.test(value) && value.split(/\s+/).length > 2          // it says by itself what it is about
  return sentence || includesPhrase(value, label) ? value : [label, value].filter(Boolean).join(separator)
}
