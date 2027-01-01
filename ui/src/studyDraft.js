// Typed study inputs stay in this browser tab until the study runs or they are cleared.
// One draft for each kind of study. The latest edited one is the last.
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b)

// The browser can refuse storage. Then use the drafts that the page still has.
export function readStudies(storage, key, memory = {}) {
  try {
    const drafts = JSON.parse(storage().getItem(key))
    return drafts && typeof drafts === 'object' ? drafts : {}
  } catch {
    return memory
  }
}

function write(storage, key, drafts) {
  try {
    if (Object.keys(drafts).length) storage().setItem(key, JSON.stringify(drafts))
    else storage().removeItem(key)
  } catch {}
  return drafts
}

export function keepStudy(storage, key, memory, kind, draft) {
  const { [kind]: _, ...others } = readStudies(storage, key, memory)
  return write(storage, key, { ...others, [kind]: draft })
}

// After a run, drop only the inputs that were sent. Newer typed inputs stay.
export function dropStudy(storage, key, memory, kind, sent) {
  const drafts = readStudies(storage, key, memory)
  if (!drafts[kind] || (sent && !same(drafts[kind], sent))) return drafts
  const { [kind]: _, ...others } = drafts
  return write(storage, key, others)
}

// A source describes inputs that a person checked against one model, and links point to its studies.
// On a changed model the numbers come back without them. A comparison has a name, not a source.
export function openStudy(drafts, kind, checksum) {
  const draft = drafts[kind]
  if (!draft?.inputs) return { inputs: {}, source: '', back: false, changed: false }
  if (draft.checksum === checksum)
    return { inputs: draft.inputs, source: draft.source, back: true, changed: false }
  const { links, ...inputs } = draft.inputs
  return { inputs, source: kind === 'options' ? draft.source : '', back: true, changed: true }
}
