// node runtime_sessions.mjs NODE_MODULES SESSIONS_ROOT: what the runtime's own session store makes of a folder, as JSON:
// {"sessions": {ID: [EVENT_TYPE...] | "error text"}}, or {"error": TEXT} when it cannot list the folder at all.
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'

const [modules, root] = process.argv.slice(2)
const load = (name) => {
  const folder = join(modules, '@deepseek-ai', name)
  let entry = JSON.parse(readFileSync(join(folder, 'package.json'), 'utf8')).exports['.']
  while (typeof entry !== 'string') entry = entry.default ?? entry.import
  return import(pathToFileURL(join(folder, entry)).href)
}
const { Context } = await load('cordis')
const { JsonlSessionPersistence } = await load('dsh-session-persistence-jsonl')
let answer
try {
  const store = new JsonlSessionPersistence(new Context(), { root })
  const sessions = {}
  for (const { header } of await store.list()) {
    try {
      const handle = await store.open(header.id, 'read')
      sessions[header.id] = (await handle.read(0)).events.map(event => event.type)
      await handle.close()
    } catch (error) {
      sessions[header.id] = String(error)
    }
  }
  answer = { sessions }
} catch (error) {
  answer = { error: String(error) }
}
process.stdout.write(JSON.stringify(answer))
