// Frozen Phase 2 oracle. Regeneration retired with the duplicate runtime builder.
// Backend test_weekly_report_golden.py compares live v1 output against these bytes.
import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
export function frozenGolden() {
  const bytes = readFileSync(new URL('./weekly_report_golden.json', import.meta.url))
  if (createHash('sha256').update(bytes).digest('hex') !== '7109a47acadc9efec18863698e71f9b8107c4a2d9e7092471dd7e7fb1bd26c38') throw new Error('Reviewed legacy oracle changed')
  return JSON.parse(bytes)
}
if (process.argv.includes('--write')) throw new Error('The legacy oracle is frozen; add a versioned fixture for new behavior')
