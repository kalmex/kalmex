// Display names for models recorded on replies.
export const modelName = (id) => String(id).startsWith('local:') ? String(id).slice(6) : String(id).replace(/(\d)-(\d)/g, '$1.$2').split('-')
  .map((word) => (word === 'gpt' ? 'GPT' : word.charAt(0).toUpperCase() + word.slice(1))).join(' ')
