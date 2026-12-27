import assert from 'node:assert/strict'
import { test } from 'node:test'
import { buildingFile, warehouseFile } from './src/estimateFile.js'
import { readFile, totals } from './src/family/react/price.js'

const slab = {
  metric: 'slab_m3', trade: 'Concrete', label: 'Floor slab', unit: 'm3',
  quantity: 90, cost: 23400, parts: [{ id: 'floor', sources: ['private drawing'] }],
}
const inputs = { mat: 210, hours: 0.8, wage: 50, charge: 50, out: 10 }

test('warehouse export keeps the measured amount, includes waste and plant, and adds no margin', () => {
  const bill = { currency: 'NZD', rows: [slab], total: 23400, priced_subtotal: 23400 }
  const file = warehouseFile({ id: 'demo', rev: 3, bill, priceInputs: { slab_m3: inputs } })
  assert.equal(file.format, 'allhandsbuild-estimate')
  assert.equal(file.version, 1)
  assert.equal(file.state, 'draft')
  assert.equal(file.app, 'vouch')
  assert.equal(file.total, 23400)
  const text = JSON.stringify(file)
  assert.ok(!text.includes('private drawing'))
  const { estimate } = readFile(text)
  const row = estimate.sections[0].lines[0]
  assert.equal(row.qty, 90)
  assert.equal(row.mat, 210)
  assert.equal(row.out, 10)
  assert.equal(row.wage, row.charge)
  assert.equal(row.from.id, 'demo-R3/slab_m3')
  const price = totals(estimate, estimate.rates)
  assert.equal(price.hours, 72)
  assert.equal(price.profit, 0)
  assert.equal(price.tax, 0)
})

test('the saved survey keeps blanks, explicit zero, units and the selected estimate version', () => {
  const report = {
    subtotal: 2.01, missing: ['L.1.1'], author: 'private reviewer',
    rows: [
      { code: 'L.1.1', name: 'Slab', quantity: 1.234567, unit: 'm3', rate: null, amount: null },
      { code: 'L.1.3', name: 'Doors', quantity: 1, unit: 'ea', rate: 0, amount: 0 },
      { code: 'L.1.4', name: 'Windows', quantity: 2, unit: 'ea', rate: 1.005, amount: 2.01 },
    ],
  }
  const file = buildingFile('model', 1, 2, report)
  assert.equal(file.total, null)
  assert.ok(!JSON.stringify(file).includes('private reviewer'))
  const { estimate } = readFile(JSON.stringify(file))
  assert.equal(estimate.id, 'model-R1-E2')
  const [slab, doors] = estimate.sections[0].lines
  assert.equal(slab.qty, 1.234567)
  assert.ok(!('rate' in slab))
  assert.equal(doors.rate, 0)
  assert.equal(doors.unit, 'each')
  const price = totals(estimate, estimate.rates)
  assert.deepEqual(price.unpriced, ['L.1.1'])
  assert.equal(price.together, 2.01)
  assert.equal(price.profit, null)
  assert.throws(() => buildingFile('model', 1, 2, { ...report, subtotal: 0 }), /change an amount/)
})

test('a matching total cannot hide two incorrect lines', () => {
  const rows = [
    { ...slab, cost: 23400.01 },
    { ...slab, metric: 'pads_m3', cost: 23399.99 },
  ]
  const bill = { currency: 'NZD', rows, total: 46800, priced_subtotal: 46800 }
  const priceInputs = { slab_m3: inputs, pads_m3: inputs }
  assert.throws(() => warehouseFile({ id: 'demo', rev: 0, bill, priceInputs }), /change an amount/)
})
