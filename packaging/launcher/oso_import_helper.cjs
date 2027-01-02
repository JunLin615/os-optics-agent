'use strict'
/*
 * OS Optics launcher helper for --import-data and the in-app import (os-optics-agent C3), run with the bundled
 * Node.js (runtime/node) by packaging/launcher/oso_launcher.py, which stays standard-library Python. It ships beside
 * the launcher as app/launcher/oso_import_helper.cjs and uses the `yaml` package the runtime itself parses its
 * settings with (app/node_modules/yaml; the launcher names its folder in each request).
 *
 * One JSON request on stdin, one JSON answer on stdout (UTF-8). Requests:
 *   {"op": "parse-profiles", "yaml": DIR, "texts": {"<name>": TEXT|null, ...}}
 *       -> {"<name>": {"ok": true, "entries": [{"id": ID|null, "value": JSON}]} | {"ok": false, "error": TEXT} | null}
 *       A profile patch layer (cordis.patch.yml) is a YAML sequence of loader patch entries; an empty file is [].
 *   {"op": "apply-profile", "yaml": DIR, "target": TEXT|null, "incoming": TEXT, "add_entries": [INDEX...],
 *    "add_routes": [ROUTE...], "route_entry": ID, "conflict_entries": [INDEX...], "conflict_header": TEXT}
 *       -> {"text": TEXT|null, "conflict_text": TEXT|null}
 *       The target layer with the incoming entries at INDEX appended and the incoming `config.providers.<ROUTE>`
 *       of the entry `route_entry` added to the target's entry of that id, comments and the rest of the file kept;
 *       null when nothing is added. `conflict_text`: the incoming entries at the conflict indexes, as a layer.
 *   {"op": "edit-profile", "yaml": DIR, "target": TEXT, "remove_entries": [ID...], "remove_routes": [ROUTE...],
 *    "route_entry": ID, "default_entry": ID, "default_model": {"provider", "model"}|null (optional)}
 *       -> {"text": TEXT}
 *       The target layer without the first entry of each id in `remove_entries` and without the routes
 *       `config.providers.<ROUTE>` of the entry `route_entry`; with `default_model`, the `config.provider` and
 *       `config.model` of the entry `default_entry` set (null: that entry taken out). Comments and the rest kept.
 *   {"op": "session-headers", "paths": [PATH...]}
 *       -> {"<path>": HEADER_OBJECT|null} (the first JSONL line of each Session log, .jsonl or zstd-compressed;
 *       null when it is no Session header, or, as in the runtime, when a compressed log's first zstd frame is not
 *       exactly that line; damage after the header does not matter here)
 *   {"op": "follow-environment", "time": MS, "logs": [{"path": PATH, "from": ID, "to": ID}...]}
 *       -> {"<path>": {"frame": BASE64, "size": N}|null}
 *       For a zstd Session log whose last `environment/change` event names `from`: one checksummed zstd frame that
 *       records `to` as the environment the Session follows (the same row with the next `seq`), to be appended to
 *       the log's N bytes as read. null when the log is not such a log, or when any of its frames is torn or does
 *       not decode: the log is then left as it is.
 * Any failure: exit 1 with {"error": TEXT}.
 */
const fs = require('node:fs')
const zlib = require('node:zlib')

function readStdin () {
  return fs.readFileSync(0, 'utf8')
}

function loadYaml (dir) {
  if (typeof dir !== 'string' || dir === '') throw new Error('the request names no yaml package folder')
  return require(dir)
}

function parseLayer (YAML, text) {
  const doc = YAML.parseDocument(text === null ? '' : text, { uniqueKeys: false, prettyErrors: false })
  if (doc.errors.length > 0) throw new Error(doc.errors.map(e => e.message).join('; '))
  if (doc.contents === null || doc.contents === undefined) return { doc, seq: null }
  if (!YAML.isSeq(doc.contents)) throw new Error('the layer is not a YAML sequence of patch entries')
  return { doc, seq: doc.contents }
}

function entryId (YAML, item) {
  if (!YAML.isMap(item)) return null
  const id = item.get('id')
  return typeof id === 'string' ? id : null
}

function parseProfiles (YAML, texts) {
  const out = {}
  for (const [name, text] of Object.entries(texts || {})) {
    if (text === null || text === undefined) { out[name] = null; continue }
    try {
      const { doc, seq } = parseLayer(YAML, text)
      const items = seq === null ? [] : seq.items
      // the values with the whole document's anchors: an alias to another entry's anchor reads as that value
      const values = seq === null ? [] : doc.toJS()
      out[name] = { ok: true, entries: items.map((item, index) => ({ id: entryId(YAML, item), value: values[index] === undefined ? null : values[index] })) }
    } catch (error) {
      out[name] = { ok: false, error: String(error && error.message ? error.message : error) }
    }
  }
  return out
}

function findEntry (YAML, seq, id) {
  return seq.items.find(item => entryId(YAML, item) === id)
}

function providersOf (YAML, entry, create) {
  let config = entry.get('config', true)
  if (!YAML.isMap(config)) {
    if (!create) return null
    config = new YAML.YAMLMap()
    entry.set('config', config)
  }
  let providers = config.get('providers', true)
  if (!YAML.isMap(providers)) {
    if (!create) return null
    providers = new YAML.YAMLMap()
    config.set('providers', providers)
  }
  return providers
}

/**
 * Make every entry of a layer stand alone: each alias replaced by a copy of the node it names, then every anchor
 * dropped, so that an entry copied into another document neither dangles nor clashes with that document's anchors.
 */
function resolveAliases (YAML, doc) {
  let left = 1000
  YAML.visit(doc, {
    Alias (_, node) {
      if (--left < 0) throw new Error('too many aliases in the layer')
      const target = node.resolve(doc)
      if (target === undefined) throw new Error(`the alias ${node.source} names no anchor`)
      return target.clone()
    },
  })
  YAML.visit(doc, {
    Node (_, node) { if (node.anchor) node.anchor = undefined },
  })
}

function applyProfile (YAML, request) {
  const incoming = parseLayer(YAML, request.incoming)
  resolveAliases(YAML, incoming.doc)
  const incomingItems = incoming.seq === null ? [] : incoming.seq.items
  const addEntries = request.add_entries || []
  const addRoutes = request.add_routes || []
  let text = null
  if (addEntries.length > 0 || addRoutes.length > 0) {
    let target
    if (request.target === null || request.target === undefined) {
      const doc = new YAML.Document(new YAML.YAMLSeq())
      doc.commentBefore = incoming.doc.commentBefore
      target = { doc, seq: doc.contents }
    } else {
      target = parseLayer(YAML, request.target)
      if (target.seq === null) {
        target.doc.contents = new YAML.YAMLSeq()
        target.seq = target.doc.contents
      }
    }
    for (const index of addEntries) {
      const item = incomingItems[index]
      if (item === undefined) throw new Error(`no incoming entry ${index}`)
      target.seq.items.push(item.clone())
    }
    if (addRoutes.length > 0) {
      const id = request.route_entry
      const from = findEntry(YAML, incoming.seq || { items: [] }, id)
      const into = findEntry(YAML, target.seq, id)
      if (from === undefined || into === undefined) throw new Error(`both layers need the entry ${id} to add routes`)
      const source = providersOf(YAML, from, false)
      const dest = providersOf(YAML, into, true)
      for (const route of addRoutes) {
        const pair = source === null ? undefined : source.items.find(p => (YAML.isScalar(p.key) ? p.key.value : p.key) === route)
        if (pair === undefined) throw new Error(`the incoming entry ${id} has no route ${route}`)
        if (dest.has(route)) throw new Error(`the target already has the route ${route}`)
        dest.items.push(pair.clone())
      }
    }
    text = target.doc.toString({ lineWidth: 0 })
  }
  let conflictText = null
  const conflicts = request.conflict_entries || []
  if (conflicts.length > 0) {
    const doc = new YAML.Document(new YAML.YAMLSeq())
    if (request.conflict_header) doc.commentBefore = request.conflict_header
    for (const index of conflicts) {
      const item = incomingItems[index]
      if (item === undefined) throw new Error(`no incoming entry ${index}`)
      doc.contents.items.push(item.clone())
    }
    conflictText = doc.toString({ lineWidth: 0 })
  }
  return { text, conflict_text: conflictText }
}

function editProfile (YAML, request) {
  const target = parseLayer(YAML, request.target)
  if (target.seq === null) return { text: request.target }
  const items = target.seq.items
  const takeOut = id => {
    const index = items.findIndex(item => entryId(YAML, item) === id)
    if (index >= 0) items.splice(index, 1)
  }
  for (const id of request.remove_entries || []) takeOut(id)
  const routes = request.remove_routes || []
  if (routes.length > 0) {
    const entry = findEntry(YAML, target.seq, request.route_entry)
    const providers = entry === undefined ? null : providersOf(YAML, entry, false)
    if (providers !== null) for (const route of routes) providers.delete(route)
  }
  if (Object.prototype.hasOwnProperty.call(request, 'default_model')) {
    const choice = request.default_model
    if (choice === null) {
      takeOut(request.default_entry)
    } else {
      const entry = findEntry(YAML, target.seq, request.default_entry)
      if (entry === undefined) throw new Error(`the layer has no entry ${request.default_entry}`)
      let config = entry.get('config', true)
      if (!YAML.isMap(config)) {
        config = new YAML.YAMLMap()
        entry.set('config', config)
      }
      config.set('provider', choice.provider)
      config.set('model', choice.model)
    }
  }
  return { text: target.doc.toString({ lineWidth: 0 }) }
}

function firstLine (buffer) {
  const end = buffer.indexOf(10)
  return (end < 0 ? buffer : buffer.subarray(0, end)).toString('utf8')
}

/** Where the first zstd frame of `data` ends (RFC 8878 3.1.1); reading past the end of a torn frame throws. */
function firstFrameEnd (data) {
  if (data.readUInt32LE(0) !== 0xFD2FB528) throw new Error('not a zstd frame')
  const descriptor = data.readUInt8(4)
  const singleSegment = (descriptor & 0x20) !== 0
  const sizeFlag = descriptor >>> 6
  let offset = 5 + (singleSegment ? 0 : 1) + [0, 1, 2, 4][descriptor & 3] +
    (sizeFlag === 0 ? (singleSegment ? 1 : 0) : 1 << sizeFlag)
  for (let last = false; !last;) {
    const block = data.readUIntLE(offset, 3)
    last = (block & 1) !== 0
    offset += 3 + ((block >>> 1 & 3) === 1 ? 1 : block >>> 3) // a run-length block stores one byte
  }
  return offset + ((descriptor & 4) !== 0 ? 4 : 0)
}

function sessionHeader (path) {
  try {
    let data = fs.readFileSync(path)
    if (path.endsWith('.zstd') || path.endsWith('.zst')) {
      data = zlib.zstdDecompressSync(data.subarray(0, firstFrameEnd(data)))
      if (data.indexOf(10) !== data.length - 1) return null
    }
    const header = JSON.parse(firstLine(data))
    return header !== null && typeof header === 'object' && header.type === 'session' ? header : null
  } catch {
    return null
  }
}

/** The complete zstd frames of `data` as [start, end) ranges; null when the last one is torn or any is not a frame. */
function frameRanges (data) {
  const ranges = []
  for (let start = 0; start < data.length;) {
    let end
    try {
      end = start + firstFrameEnd(data.subarray(start))
    } catch {
      return null
    }
    if (end > data.length) return null
    ranges.push([start, end])
    start = end
  }
  return ranges
}

/**
 * The frame that makes a Session whose log last recorded the environment `from` follow `to` (a renamed copy of that
 * environment), or null (frameRanges; the log's rows must be JSON with increasing integer `seq`).
 */
function followEnvironment (path, from, to, time) {
  if (!path.endsWith('.zstd')) return null
  let data
  let rows
  try {
    data = fs.readFileSync(path)
    const ranges = frameRanges(data)
    if (ranges === null || ranges.length < 2) return null
    const text = ranges.map(([start, end]) => zlib.zstdDecompressSync(data.subarray(start, end)).toString('utf8'))
      .join('')
    if (!text.endsWith('\n')) return null
    rows = text.slice(0, -1).split('\n').map(line => JSON.parse(line))
  } catch {
    return null
  }
  const [header, ...events] = rows
  if (header === null || typeof header !== 'object' || header.type !== 'session') return null
  let lastSeq = -1
  let lastTime = 0
  let followed = null
  for (const row of events) {
    if (row === null || typeof row !== 'object' || !Number.isSafeInteger(row.seq) || row.seq <= lastSeq) return null
    lastSeq = row.seq
    if (Number.isSafeInteger(row.time)) lastTime = Math.max(lastTime, row.time)
    if (row.type === 'environment/change') followed = row
  }
  if (followed === null || followed.data === null || typeof followed.data !== 'object' || followed.data.id !== from) {
    return null
  }
  const row = { ...followed, seq: lastSeq + 1, time: Math.max(time, lastTime), data: { ...followed.data, id: to } }
  const frame = zlib.zstdCompressSync(Buffer.from(JSON.stringify(row) + '\n', 'utf8'),
    { params: { [zlib.constants.ZSTD_c_checksumFlag]: 1 } })
  return { frame: frame.toString('base64'), size: data.length }
}

function main () {
  const request = JSON.parse(readStdin())
  let answer
  if (request.op === 'parse-profiles') {
    answer = parseProfiles(loadYaml(request.yaml), request.texts)
  } else if (request.op === 'apply-profile') {
    answer = applyProfile(loadYaml(request.yaml), request)
  } else if (request.op === 'edit-profile') {
    answer = editProfile(loadYaml(request.yaml), request)
  } else if (request.op === 'session-headers') {
    answer = {}
    for (const path of request.paths || []) answer[path] = sessionHeader(path)
  } else if (request.op === 'follow-environment') {
    answer = {}
    const time = Number.isSafeInteger(request.time) ? request.time : Date.now()
    for (const log of request.logs || []) answer[log.path] = followEnvironment(log.path, log.from, log.to, time)
  } else {
    throw new Error(`unknown op ${String(request.op)}`)
  }
  process.stdout.write(JSON.stringify(answer))
}

try {
  main()
} catch (error) {
  process.stdout.write(JSON.stringify({ error: String(error && error.message ? error.message : error) }))
  process.exitCode = 1
}
