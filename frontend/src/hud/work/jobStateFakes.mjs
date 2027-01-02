// The states of a background job as the server sends them (backend/services/mind/jobs.py on_screen), for the tests: `open` has not ended.
export const GROUPS = { working: ['running'], waiting: ['waiting_approval'], finished: ['done', 'stopped', 'failed'], failed: ['failed'],
  open: ['running', 'waiting_approval'] }
