import { config } from '../shell/config.js'
export const WS_URL = config.backendWs
export const BACKEND = WS_URL.replace(/^wss?:\/\//, (m) => (m === 'wss://' ? 'https://' : 'http://')).replace(/\/ws\/chat$/, '')
