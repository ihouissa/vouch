import { test } from 'node:test'
import assert from 'node:assert/strict'
import {
  buildingChange,
  buildingDates,
  buildingPrice,
  buildingView,
  buildRequest,
  clean,
  evidenceQuestion,
  measured,
  sourceDecision,
  comparison,
  lastReply,
  optionIndex,
  plainQuestion,
  rankOptions,
  warehouseEdits,
  warehouseReply,
} from './src/conversation.js'

const rows = [
  { id: 'L1', name: 'Entry', ids: ['L1-S1'] },
  { id: 'L2', name: 'Upper', ids: ['L2-S1'] },
]
const warehouse = {
  model: {
    params: { length: 30, width: 20, pitch: 10 },
    totals: { slab_m3: 90, pads_m3: 8.64 },
    elements: [
      { id: 'pad', type: 'pad', size: [1, 1, 1], material: 'concrete', quantities: { pads_m3: 1 } },
    ],
  },
  bill: {
    scope: 'Trial inputs only',
    rows: [
      { label: 'Slab', metric: 'slab_m3', cost: 23400, parts: [{ id: 'slab' }] },
      { label: 'Pads', metric: 'pads_m3', cost: 2629.15, parts: [{ id: 'pad' }] },
      { label: 'Steel', metric: 'frame_kg', cost: 600, parts: [] },
    ],
  },
  programme: { dated: true, tasks: [{ title: 'Start', start: '2027-03-01', end: '2027-03-12' }] },
}
test('warehouse follow-up uses the requested concrete quantities only', () => {
  const reply = warehouseReply(warehouse, 'Can you please show concrete?')
  assert.match(reply.summary, /98.64 m³/)
  assert.match(warehouseReply(warehouse, 'What will that cost?', null, reply).summary, /26,029.15/)
  assert.match(
    warehouseReply(warehouse, 'What will this cost?', 'pad', reply).summary,
    /Whole estimate lines containing pad/,
  )
  const pads = warehouseReply(warehouse, 'How much concrete is in the pads?')
  assert.deepEqual(warehouseReply(warehouse, 'Price that', null, pads).rows, [['Pads', 'NZD 2,629.15']])
  assert.throws(() => warehouseReply(warehouse, 'Price that', null, { metrics: ['unknown'] }))
})
test('explicit zero, missing rates and absent measurements stay distinct', () => {
  const rows = warehouse.bill.rows.map((r) => ({ ...r, cost: r.metric === 'slab_m3' ? 0 : null }))
  const sample = { ...warehouse, bill: { rows } }
  assert.match(warehouseReply(sample, 'Show costs').summary, /NZD 0.00. 2 unpriced/)
  assert.match(warehouseReply(sample, 'Price it', null, { metrics: ['pads_m3'] }).summary, /unpriced/)
  assert.throws(() => warehouseReply(sample, 'Show roof area'), /missing/)
  assert.throws(() => warehouseReply({ ...sample, model: null }, 'Show the estimate'), /drawing/)
})
test('a question about one quantity gets that quantity first', () => {
  const totals = {
    slab_m2: 600,
    slab_m3: 90,
    pads_m3: 8.64,
    roof_m2: 609.255967131,
    wall_m2: 623.265396142,
    frame_kg: 10080.262058167,
    plates_kg: 298.4256,
  }
  const bill = {
    scope: 'Trial inputs only',
    rows: [
      { label: 'Portal steel', metric: 'frame_kg', cost: 45562.78, parts: [] },
      { label: 'Base plates, gross', metric: 'plates_kg', cost: 1790.55, parts: [] },
      { label: 'Roof cover', metric: 'roof_m2', cost: 27148.45, parts: [] },
    ],
  }
  const study = { ...warehouse, model: { ...warehouse.model, totals }, bill }
  const summary = (q) => warehouseReply(study, q).summary
  for (const q of ['How much steel do we need?', 'What is the steel weight?', 'how much steel'])
    assert.equal(summary(q), '10,378.688 kg of modelled steel.')
  assert.equal(summary('How much frame steel is there?'), '10,080.262 kg of frame steel.')
  assert.equal(summary('What is the roof area?'), '609.256 m² of roof cover.')
  assert.equal(summary('How much cladding is needed?'), '1,232.521 m² of roof cover and external walls.')
  assert.equal(summary('Floor area'), '600 m² of floor.')
  assert.equal(summary('Show the slab volume'), '90 m³ of slab concrete.')

  // The follow-up must price the same lines that the answer added up.
  const steel = warehouseReply(study, 'How much steel do we need?')
  assert.deepEqual(steel.rows, [
    ['Frame steel', '10,080.262 kg'],
    ['Base plates, gross', '298.426 kg'],
  ])
  assert.match(steel.note, /not included/)
  assert.match(warehouseReply(study, 'What will that cost?', null, steel).summary, /47,353\.33/)

  const partial = { ...study, model: { ...study.model, totals: { frame_kg: 1 } } }
  assert.throws(() => warehouseReply(partial, 'How much steel do we need?'), /missing/)
})
test('questions about a price, a view or an edit are not read as quantities', () => {
  for (const q of ['how much is the steel', 'show cladding', 'show steel', 'add steel weight', 'steel'])
    assert.equal(measured(q), null)
})
test('plain questions about cost, size and dates get a direct answer', () => {
  const line = (label, metric, cost) => ({ label, metric, cost, parts: [] })
  const study = {
    model: {
      params: { length: 30, width: 20, height: 6, pitch: 10, roof_form: 'gable' },
      totals: {},
      elements: [],
    },
    bill: {
      scope: 'Trial inputs only',
      rows: [
        line('Floor slab', 'slab_m3', 100.1),
        line('Slab edge forms', 'slab_edge_form_m2', 20.2),
        line('Pad concrete', 'pads_m3', 3),
        line('Portal steel', 'frame_kg', 1000),
        line('Base plates, gross', 'plates_kg', 200),
        line('Anchors', 'bolts_each', null),
      ],
    },
    programme: {
      dated: true,
      tasks: [
        { title: 'Roof', start: '2027-03-10', end: '2027-04-02' },
        { title: 'Pads', start: '2027-03-29', end: '2027-03-30' },
      ],
    },
  }
  const reply = (q, prior) => warehouseReply(study, q, null, prior)
  for (const q of ['What’s the cost?', 'whats the price', 'How much is the building?'])
    assert.match(reply(q).summary, /^For the measured work, .* NZD 1,323\.30\. 1 unpriced\.$/)

  const slab = reply('How much does the slab cost?')
  assert.equal(slab.summary, 'For the slab, the priced subtotal is NZD 120.30.')
  assert.equal(reply('What will that cost?', slab).rows.length, 2)
  assert.match(reply('How much is the steel?').summary, /^For the steel, .* NZD 1,200\.00\. 1 unpriced/)
  // A named item is never priced as the item of the answer before it.
  assert.match(reply('What do the pads cost?', slab).summary, /NZD 3\.00/)
  assert.throws(() => reply('How much is the roof?'), /No matching estimate lines/)

  assert.equal(reply('How big is the building?').summary, 'The warehouse is 30 m long and 20 m wide.')
  assert.equal(reply('How long is the warehouse?').summary, 'The warehouse is 30 m long.')
  // 6 + 10 × tan 10° = 7.763
  assert.match(reply('How high is the building?').summary, /6 m high at the eaves and 7\.763 m at the/)
  const unknown = { ...study, model: { ...study.model, params: { length: 30 } } }
  assert.throws(() => warehouseReply(unknown, 'How big is the building?'), /missing/)

  for (const q of [
    'When will it be finished?',
    'When does the warehouse finish?',
    'What’s the finish date?',
  ])
    assert.equal(reply(q).summary, 'Planned finish 2027-04-02.')
  for (const q of ['How long will it take?', 'How long is the project?'])
    assert.equal(reply(q).summary, '24 calendar days, from 2027-03-10 to 2027-04-02.')
  const undated = { ...study, programme: { dated: false, tasks: [{ title: 'Pads', id: 'pads' }] } }
  assert.match(warehouseReply(undated, 'How long will it take?').summary, /No calendar/)
})
test('plain wording does not catch edits, follow-ups or unknown items', () => {
  for (const q of [
    'what does that cost',
    'how much is it',
    'how much is the crane',
    'how long is the slab',
    'when is this part due',
    'how much concrete do we need',
    'set the cost of the slab',
  ])
    assert.equal(plainQuestion(q), null)
  assert.equal(buildingPrice('what does the building cost', 'L2-S1', null), 'priced subtotal')
  assert.equal(buildingPrice('how much does the slab cost', null, null), null)
  assert.equal(buildingDates('when does it finish', null), 'when does the project finish')
  assert.equal(buildingDates('when does it finish', 'L2-S1'), 'when does this part finish')
  assert.equal(buildingDates('when does the building finish', 'L2-S1'), 'when does the project finish')
  assert.equal(buildingDates('show drawings', null), null)
})
test('only explicit requests start imports or invoke project tools', () => {
  assert.ok(buildRequest('Please build a model from these drawings'))
  assert.ok(!buildRequest('Use this PDF to replace the saved model'))
  assert.ok(!buildRequest('Create a model and change the slab'))
  assert.equal(warehouseReply(warehouse, 'Show me the construction sequence').files[1], 'activities.xer')
  assert.throws(() => warehouseReply(warehouse, 'Show the programme then delete it'))
  assert.equal(warehouseReply(warehouse, 'Add another bay.').edit, 'add another bay')
  assert.equal(clean('Could you please show me the plans?'), 'show the plans')
})
test('follow-ups stay within the current revision and conversation', () => {
  const reply = { alternatives: [{ size: '150 mm' }] }
  const thread = [
    { rev: 2, reply },
    { rev: 2, reply: { summary: 'Other' } },
  ]
  assert.equal(comparison(thread, 2), reply.alternatives)
  assert.equal(comparison(thread, 3), undefined)
  assert.equal(lastReply(thread, 1), null)
  assert.equal(lastReply(thread, 2), thread[1].reply)
  assert.equal(comparison([], 2), undefined)
  assert.equal(optionIndex('switch to scheme d'), 3)
  assert.equal(optionIndex('use option 9'), 8)
  assert.equal(optionIndex('use option 3 and save'), null)
})
test('design comparisons retain all instructions and do not rank missing prices', () => {
  assert.deepEqual(
    warehouseEdits('compare roof pitch at 12, 15 and 18 degrees'),
    [12, 15, 18].map((n) => 'Set roof pitch to ' + n + ' degrees'),
  )
  assert.deepEqual(warehouseEdits('compare add another bay vs raise pitch by 5 degrees'), [
    'add another bay',
    'raise pitch by 5 degrees',
  ])
  assert.throws(() => warehouseEdits('compare slab thickness at 1, 2, 3, 4 mm'))
  const cases = [
    { name: 'A', total: 0, delta: -20, finish: '2027-01-02' },
    { name: 'B', total: 10, delta: -10, finish: '2027-01-02' },
  ]
  assert.match(rankOptions('which is cheapest', cases).summary, /Option A/)
  assert.match(rankOptions('which finishes earliest', cases).summary, /Tied options A, B/)
  assert.throws(
    () => rankOptions('which is cheapest', [...cases, { subtotal: 2, delta: null }]),
    /incomplete/,
  )
  assert.throws(() => rankOptions('which is fastest', [{ error: 'invalid' }]), /finish/)
})
test('building price follows the correct selected part, level and quantity', () => {
  const prior = { quantity: 'concrete in slabs on entry' }
  assert.equal(
    buildingPrice('what will that cost', 'L2-S1', prior),
    'cost of concrete in slabs on entry',
  )
  assert.equal(buildingPrice('what will this cost', 'L2-S1', prior), 'cost of this part')
  assert.equal(buildingPrice('how much does the project cost', 'L2-S1', prior), 'priced subtotal')
  assert.throws(() => buildingPrice('what will that cost', null, null))
  assert.throws(() => buildingPrice('what will this part cost', null, prior))
})
test('ask for a level before applying ambiguous slab changes', () => {
  const clarify = buildingChange('make the slab 175 mm', rows)
  assert.equal(clarify.clarifySlab, '175 mm')
  assert.equal(buildingChange('upper', rows, null, null, clarify), 'set slab thickness on L2 to 175 mm')
  assert.equal(buildingChange('show drawings', rows, null, null, clarify), null)
  assert.equal(
    buildingChange('make this slab 175 mm thick', rows, 'L1-S1', 'slab'),
    'set slab thickness on L1 to 175 mm',
  )
  assert.throws(() => buildingChange('make this slab 175 mm', rows, 'L1-W1', 'wall'))
  assert.equal(
    buildingChange('set slab thickness on l1 to 175 mm', rows),
    'set slab thickness on l1 to 175 mm',
  )
  assert.equal(buildingChange('make this door width 120 cm', rows), 'set selected door width to 120 cm')
})
test('level visibility and cut commands require exact targets', () => {
  assert.equal(buildingView('show only upper', rows).level, 2)
  assert.equal(buildingView('show l1', rows).level, 1)
  assert.equal(buildingView('hide roof', rows).cut, true)
  assert.equal(buildingView('show all levels', rows).single, false)
  assert.throws(() => buildingView('show only unknown', rows))
  assert.throws(() => buildingView('show only upper', [...rows, rows[1]]))
})

test('source questions use only the last relevant answer and never trigger an edit', () => {
  const prior = { matches: [], question: 'slab thickness' }
  assert.equal(evidenceQuestion('Does that match the model?', prior), prior.question)
  assert.equal(evidenceQuestion('Does that match the model?'), null)
  assert.equal(evidenceQuestion('What about roof pitch?', prior), 'what about roof pitch')
  assert.equal(
    evidenceQuestion('What do the specs say about fire doors?'),
    'what do the specs say about fire doors',
  )
  for (const q of [
    'Set slab thickness to 125 mm',
    'Show drawings',
    'Export drawings',
    'Add another bay',
    'What will that cost?',
  ])
    assert.equal(evidenceQuestion(q, prior), null)
})

test('a typed source decision needs a reason and one exact result', () => {
  const hit = { canPreview: true, name: 'Pricing.csv', hash: 'abc', index: 1, value: 0.125 }
  const prior = { field: 'thickness', matches: [hit], count: 1 }
  const arg = { file: 'abc', index: 1, reason: 'Trial' }
  for (const text of ['Try 125 mm', 'Use the spreadsheet value', 'Preview Pricing.csv'])
    assert.deepEqual(sourceDecision(text + ' because Trial', prior), arg)
  assert.equal(sourceDecision('Try 125 mm', prior), null)
  assert.equal(sourceDecision('Try 125 mm because Trial', null), null)
  assert.throws(() => sourceDecision('Try 100 mm because Trial', prior))
  assert.throws(() => sourceDecision('Try 125 mm because Trial', { ...prior, matches: [hit, hit] }))
  assert.throws(() => sourceDecision('Try 125 mm because Trial', { ...prior, count: 2 }))
})
