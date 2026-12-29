import { test } from 'node:test'
import assert from 'node:assert/strict'
import { editCell, keepDraft, readDraft, withEdits } from './src/rateDraft.js'
import { calendarCells, calendarFrom, stageCell, toggleWorkday } from './src/programmeDraft.js'

const calendar = {
  start: '2027-02-01',
  source: 'Sample',
  workdays: [0, 1, 2, 3, 4],
  holidays: ['2027-02-08'],
  crew_holidays: { Concrete: ['2027-02-10'] },
  resources: { slab: { crew: 'Concrete', per_day: 30 }, frame: { crew: 'Steel', per_day: 2500 } },
}
const base = calendarCells(calendar)
const items = new Map()
const storage = () => ({
  getItem: (k) => items.get(k) ?? null,
  setItem: (k, v) => items.set(k, v),
  removeItem: (k) => items.delete(k),
})
const edit = (changes) => changes.reduce((edits, change) => editCell(base, edits, ...change), {})

test('settings that nobody edited give the same calendar back', () => {
  assert.deepEqual(calendarFrom(base), { ...calendar, source: '' })
})
test('typed programme settings come back after the window closes', () => {
  keepDraft(
    storage,
    'a',
    edit([
      ['plan', 'source', 'Site meeting'],
      ['plan', 'holidays', '2027-02-08, 2027-02-09'],
      ['plan', 'workdays', toggleWorkday(base, 5)],
      ['off', 'Steel', '2027-02-11'],
      ['off', 'Concrete', ''],
      [stageCell('frame'), 'per_day', '2000'],
    ]),
  )
  assert.deepEqual(calendarFrom(withEdits(base, readDraft(storage, 'a', base).edits)), {
    start: '2027-02-01',
    source: 'Site meeting',
    workdays: [0, 1, 2, 3, 4, 5],
    holidays: ['2027-02-08', '2027-02-09'],
    crew_holidays: { Steel: ['2027-02-11'] },
    resources: { slab: { crew: 'Concrete', per_day: 30 }, frame: { crew: 'Steel', per_day: 2000 } },
  })
})
test('a source on its own is kept, and a day switched off and on is not an edit', () => {
  keepDraft(storage, 'b', edit([['plan', 'source', 'Site meeting']]))
  assert.equal(readDraft(storage, 'b', base).edits.plan.source, 'Site meeting')
  const off = withEdits(base, edit([['plan', 'workdays', toggleWorkday(base, 0)]]))
  assert.deepEqual(calendarFrom(off).workdays, [1, 2, 3, 4])
  assert.deepEqual(edit([['plan', 'workdays', toggleWorkday(off, 0)]]), {})
})
