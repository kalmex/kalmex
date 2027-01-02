// The orb's word: ONE source for every place that names the orb's state, the word under the docked ring
// (chat) and the status line under the orb (home). Both read orbWord, so they can never disagree.
// Full keys, so the check of the words file sees every word. The word of `reading` has the key `thinking`.
export const ORB_WORDS = Object.freeze({
  idle: 'hud.state.standby',
  reading: 'hud.state.thinking',
  writing: 'hud.state.writing',
  waiting: 'hud.state.waiting',
  done: 'hud.state.done',
})

/** The word for the orb's state. */
export const orbWord = (t, orb) => t(ORB_WORDS[orb.phase] || ORB_WORDS.idle)

export const ringWord = orbWord
