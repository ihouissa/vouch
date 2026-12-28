// Typed rates stay in this browser tab until they are saved or cleared.
// Only the edited cells are kept, so they also fit on a later revision of the study.
export const decimal = (v) =>
  v == null ? '' : typeof v === 'number' && String(v).includes('e') ? v.toFixed(9) : String(v)

export function withEdits(library, edits) {
  return Object.fromEntries(
    Object.entries(library).map(([metric, values]) => [metric, { ...values, ...edits[metric] }]),
  )
}

// A cell that is typed back to its current value is not an edit.
export function editCell(library, edits, metric, field, value) {
  const cells = { ...edits[metric], [field]: value }
  if (value === decimal(library[metric][field])) delete cells[field]
  const next = { ...edits, [metric]: cells }
  if (!Object.keys(cells).length) delete next[metric]
  return next
}

export function readDraft(storage, key, library) {
  const none = { edits: {}, source: '' }
  try {
    const { edits, source } = JSON.parse(storage().getItem(key))
    let kept = {}
    for (const metric of Object.keys(library))
      for (const [field, value] of Object.entries(edits[metric] || {}))
        kept = editCell(library, kept, metric, field, String(value))
    return Object.keys(kept).length ? { edits: kept, source: String(source || '') } : none
  } catch {
    return none
  }
}

// The browser can refuse storage. Editing must still work.
export function keepDraft(storage, key, edits, source) {
  try {
    if (Object.keys(edits).length) storage().setItem(key, JSON.stringify({ edits, source }))
    else storage().removeItem(key)
  } catch {}
}
