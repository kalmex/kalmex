// The private checkout supplies diagnostic locales. The source archive omits them.
const modules = import.meta.env ? import.meta.glob('./pseudo.js', { eager: true, import: 'testLocales' }) : {}
export const testLocales = modules['./pseudo.js'] || {}
