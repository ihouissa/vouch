import { test } from 'node:test'
import assert from 'node:assert/strict'
import { dropStudy, keepStudy, openStudy, readStudies } from './src/studyDraft.js'

function memory() {
  const items = new Map()
  const storage = {
    getItem: (k) => items.get(k) ?? null,
    setItem: (k, v) => items.set(k, v),
    removeItem: (k) => items.delete(k),
  }
  return () => storage
}
const wind = { inputs: { south_wall: '300', north_wall: '' }, source: 'Hand calculation', checksum: 'r0' }
const survey = { inputs: { csv: 'x,y,z\n0,0,0.1', drop: '0.25' }, source: 'Site survey', checksum: 'r0' }

test('typed inputs of each study come back after another study or view', () => {
  const storage = memory()
  keepStudy(storage, 'a', {}, 'earthworks', survey)
  keepStudy(storage, 'a', {}, 'pressure', wind)
  const drafts = readStudies(storage, 'a')
  assert.deepEqual(openStudy(drafts, 'pressure', 'r0'), {
    inputs: wind.inputs,
    source: 'Hand calculation',
    back: true,
    changed: false,
  })
  assert.deepEqual(openStudy(drafts, 'earthworks', 'r0').inputs, survey.inputs)
  assert.deepEqual(openStudy(drafts, 'footings', 'r0').inputs, {})
  assert.deepEqual(readStudies(storage, 'b'), {})
})
test('the latest edited study is the last', () => {
  const storage = memory()
  keepStudy(storage, 'a', {}, 'pressure', wind)
  keepStudy(storage, 'a', {}, 'earthworks', survey)
  const drafts = keepStudy(storage, 'a', {}, 'pressure', wind)
  assert.deepEqual(Object.keys(drafts), ['earthworks', 'pressure'])
})
test('a changed model keeps the numbers and asks for the source again', () => {
  const next = openStudy({ pressure: wind }, 'pressure', 'r1')
  assert.deepEqual(next, { inputs: wind.inputs, source: '', back: true, changed: true })
  const options = {
    inputs: { edits: ['Add another bay'], links: { pressure: 'old-study' } },
    source: 'Longer building',
    checksum: 'r0',
  }
  assert.deepEqual(openStudy({ options }, 'options', 'r0').inputs, options.inputs)
  assert.deepEqual(openStudy({ options }, 'options', 'r1'), {
    inputs: { edits: ['Add another bay'] },
    source: 'Longer building',
    back: true,
    changed: true,
  })
})
test('a run drops the inputs that it used, but not newer ones or other studies', () => {
  const storage = memory()
  keepStudy(storage, 'a', {}, 'earthworks', survey)
  keepStudy(storage, 'a', {}, 'pressure', { ...wind, source: 'Newer' })
  assert.equal(dropStudy(storage, 'a', {}, 'pressure', wind).pressure.source, 'Newer')
  keepStudy(storage, 'a', {}, 'pressure', wind)
  assert.deepEqual(Object.keys(dropStudy(storage, 'a', {}, 'pressure', wind)), ['earthworks'])
  assert.deepEqual(dropStudy(storage, 'a', {}, 'earthworks'), {})
  assert.deepEqual(readStudies(storage, 'a'), {})
})
test('editing works when the browser refuses storage', () => {
  const refuse = () => {
    throw new Error('blocked')
  }
  const drafts = keepStudy(refuse, 'a', { earthworks: survey }, 'pressure', wind)
  assert.deepEqual(Object.keys(drafts), ['earthworks', 'pressure'])
  assert.deepEqual(Object.keys(dropStudy(refuse, 'a', drafts, 'pressure', wind)), ['earthworks'])
})
