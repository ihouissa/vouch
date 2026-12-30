import { test } from 'node:test'
import assert from 'node:assert/strict'
import { lengthText, sizeText } from './src/measure.js'

test('a small change in a slab is visible before it is approved', () => {
  assert.equal(lengthText('thickness', 0.15), '150 mm')
  assert.equal(lengthText('thickness', 0.1625), '162.5 mm')
  assert.equal(lengthText('thickness', 0.1504), '150.4 mm')
})
test('stored values do not show the rounding of the computer', () => {
  assert.equal(lengthText('thickness', 0.1 + 0.2), '300 mm')
  assert.equal(lengthText('plate_thickness', 0.02), '20 mm')
  assert.equal(lengthText('pad_depth', 0.1 + 0.2), '0.3 m')
})
test('building sizes stay in metres and keep half a millimetre', () => {
  assert.equal(lengthText('length', 30), '30 m')
  assert.equal(lengthText('pad_depth', 0.4505), '0.4505 m')
  assert.equal(lengthText('length', 1200), '1,200 m')
})
test('the size of a part keeps its thickness', () => {
  assert.equal(sizeText([30, 20, 0.1625]), '30 × 20 × 0.1625')
  assert.equal(sizeText([10.154266, 0.2, 0.3]), '10.1543 × 0.2 × 0.3')
})
