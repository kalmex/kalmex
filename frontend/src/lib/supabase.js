import { createClient } from '@supabase/supabase-js'
import { config } from '../shell/config.js'

// Local installs get the installation-specific public credentials at runtime.
// Hosted builds take both from the environment; the source holds no key.
const supabaseUrl = config.selfHost ? config.authUrl : import.meta.env.VITE_SUPABASE_URL || 'https://your-project-ref.supabase.co'
const supabaseAnonKey = config.selfHost ? config.authKey : import.meta.env.VITE_SUPABASE_ANON_KEY || ''

export const supabase = createClient(supabaseUrl, supabaseAnonKey)
