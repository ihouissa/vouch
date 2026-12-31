// A quantity survey as cells, so that rateDraft.js can keep the edited ones.
import { decimal, editCell } from './rateDraft.js'

const byLine = 'line:'
export const lineCell = (code) => byLine + code

// The latest saved estimate of this revision, or blank rates if there is none.
export function surveyCells(lines, saved) {
  return {
    note: { author: saved?.author ?? '', source: saved?.source ?? '' },
    ...Object.fromEntries(lines.map((r) => [lineCell(r.code), { rate: r.rate ?? null }])),
  }
}

// What differs between the estimate on the screen and the latest one.
export function surveyEdits(latest, shown) {
  let edits = {}
  for (const [key, values] of Object.entries(latest))
    for (const field of Object.keys(values))
      edits = editCell(latest, edits, key, field, decimal(shown[key][field]))
  return edits
}

// A blank rate is unpriced. A zero is free work.
export function surveyRates(cells) {
  return Object.fromEntries(
    Object.entries(cells)
      .filter(([key]) => key.startsWith(byLine))
      .map(([key, { rate }]) => [
        key.slice(byLine.length),
        rate === '' || rate == null ? null : Number(rate),
      ]),
  )
}
