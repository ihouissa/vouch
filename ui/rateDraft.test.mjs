import { test } from 'node:test'
import assert from 'node:assert/strict'
import { editCell, keepDraft, readDraft, withEdits } from './src/rateDraft.js'

const library = {
  slab_m3: { unit: 'm3', material: 200, waste: 0.05, labour_h: 0.8, labour_rate: 50 },
  roof_m2: { unit: 'm2', material: 32 },
}
function memory() {
  const items = new Map()
  const storage = {
    getItem: (k) => items.get(k) ?? null,
    setItem: (k, v) => items.set(k, v),
    removeItem: (k) => items.delete(k),
  }
  return { items, storage: () => storage }
}

test('typed rates come back after the dialog closes, with their source', () => {
  const { storage } = memory()
  const edits = editCell(library, {}, 'slab_m3', 'material', '250')
  keepDraft(storage, 'a', edits, 'Supplier quote')
  const draft = readDraft(storage, 'a', library)
  assert.deepEqual(draft, { edits: { slab_m3: { material: '250' } }, source: 'Supplier quote' })
  const rates = withEdits(library, draft.edits)
  assert.deepEqual(rates.slab_m3, { ...library.slab_m3, material: '250' })
  assert.deepEqual(rates.roof_m2, library.roof_m2)
  assert.deepEqual(readDraft(storage, 'another study', library).edits, {})
})
test('a value typed back to the current rate is not an edit, and a cleared cell is', () => {
  const edits = editCell(library, {}, 'slab_m3', 'waste', '0.1')
  assert.deepEqual(editCell(library, edits, 'slab_m3', 'waste', '0.05'), {})
  assert.deepEqual(editCell(library, {}, 'roof_m2', 'plant_h', ''), {})
  assert.deepEqual(editCell(library, {}, 'roof_m2', 'material', ''), { roof_m2: { material: '' } })
})
test('a later revision keeps its own rates and only the cells that still differ', () => {
  const { storage } = memory()
  keepDraft(storage, 'a', { slab_m3: { material: '250' }, roof_m2: { material: '40' }, gone: { waste: '1' } }, 'Q')
  const later = { ...library, slab_m3: { ...library.slab_m3, material: 250, labour_rate: 60 } }
  const { edits } = readDraft(storage, 'a', later)
  assert.deepEqual(edits, { roof_m2: { material: '40' } })
  assert.equal(withEdits(later, edits).slab_m3.labour_rate, 60)
})
test('no edits leaves nothing behind, and blocked or damaged storage does not stop the editor', () => {
  const { items, storage } = memory()
  keepDraft(storage, 'a', { roof_m2: { material: '40' } }, '')
  keepDraft(storage, 'a', {}, 'Supplier quote')
  assert.equal(items.size, 0)
  items.set('a', '{')
  assert.deepEqual(readDraft(storage, 'a', library), { edits: {}, source: '' })
  const blocked = () => {
    throw new Error('Blocked')
  }
  keepDraft(blocked, 'a', { roof_m2: { material: '40' } }, '')
  assert.deepEqual(readDraft(blocked, 'a', library).edits, {})
})
