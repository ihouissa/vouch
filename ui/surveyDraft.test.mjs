import { test } from 'node:test'
import assert from 'node:assert/strict'
import { editCell, keepDraft, readDraft, withEdits } from './src/rateDraft.js'
import { lineCell, surveyCells, surveyEdits, surveyRates } from './src/surveyDraft.js'

const lines = [
  { code: 'L.1.1', rate: 300 },
  { code: 'L.1.2', rate: 165 },
  { code: 'L.1.3', rate: null },
]
const saved = { author: 'Training example', source: 'Sample rates' }
function memory() {
  const items = new Map()
  const storage = {
    getItem: (k) => items.get(k) ?? null,
    setItem: (k, v) => items.set(k, v),
    removeItem: (k) => items.delete(k),
  }
  return () => storage
}

test('typed survey rates, estimator and source come back after the survey closes', () => {
  const storage = memory()
  const latest = surveyCells(lines, saved)
  let edits = editCell(latest, {}, lineCell('L.1.1'), 'rate', '320.5')
  edits = editCell(latest, edits, 'note', 'author', 'Second estimator')
  keepDraft(storage, 'a', edits, '')
  const back = withEdits(latest, readDraft(storage, 'a', latest).edits)
  assert.deepEqual(surveyRates(back), { 'L.1.1': 320.5, 'L.1.2': 165, 'L.1.3': null })
  assert.deepEqual(back.note, { author: 'Second estimator', source: 'Sample rates' })
})
test('typed rates move to a new revision, and only for lines that it still has', () => {
  const storage = memory()
  keepDraft(storage, 'a', { [lineCell('L.1.1')]: { rate: '320.5' }, [lineCell('L.1.2')]: { rate: '170' } }, '')
  const next = surveyCells([{ code: 'L.1.1' }, { code: 'L.2.1' }])
  const back = withEdits(next, readDraft(storage, 'a', next).edits)
  assert.deepEqual(surveyRates(back), { 'L.1.1': 320.5, 'L.2.1': null })
})
test('a cleared rate is unpriced and a zero is free work', () => {
  const latest = surveyCells(lines, saved)
  const edits = { [lineCell('L.1.1')]: { rate: '' }, [lineCell('L.1.2')]: { rate: '0' } }
  assert.deepEqual(surveyRates(withEdits(latest, edits)), { 'L.1.1': null, 'L.1.2': 0, 'L.1.3': null })
})
test('an edit on an earlier estimate keeps the other rates of that estimate', () => {
  const latest = surveyCells(lines, saved)
  const earlier = surveyCells(
    [{ code: 'L.1.1', rate: 280 }, { code: 'L.1.2', rate: 165 }, { code: 'L.1.3', rate: 820 }],
    { author: 'First estimator', source: 'Sample rates' },
  )
  const edits = editCell(latest, surveyEdits(latest, earlier), lineCell('L.1.2'), 'rate', '170')
  const shown = withEdits(latest, edits)
  assert.deepEqual(surveyRates(shown), { 'L.1.1': 280, 'L.1.2': 170, 'L.1.3': 820 })
  assert.equal(shown.note.author, 'First estimator')
  assert.deepEqual(surveyEdits(latest, latest), {})
})
