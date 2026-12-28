// The orb's word: ONE source for every place that names the orb's state, the word under the docked ring
// (chat) and the status line under the orb (home). Both read orbWord, so they can never disagree.
// Full keys, so the catalog guard sees every word. Reading keeps today's thinking key (its word is "READING").
export const ORB_WORDS = Object.freeze({
  idle: 'hud.state.standby',
  reading: 'hud.state.thinking',
  writing: 'hud.state.writing',
  waiting: 'hud.state.waiting',
  done: 'hud.state.done',
})

/** The word for the orb's state: the running step's title while reading, else the state's word. */
export function orbWord(t, orb) {
  if (orb.phase === 'reading' && orb.step) return orb.step
  return t(ORB_WORDS[orb.phase] || ORB_WORDS.idle)
}

export const ringWord = orbWord
