// Route explicit requests to the existing project tools. Never interpret drawing text as a command.
export const clean = (text) =>
  text
    .toLowerCase()
    .trim()
    .replace(/[?.!]+$/, '')
    .replace(/\s+/g, ' ')
    .replace(/^(?:please |can you |could you )+/, '')
    .replace(/^show me /, 'show ')
    .replace(/^(what|when)['’]?s /, '$1 is ')
export const amount = (n) =>
  n == null
    ? 'Unpriced'
    : 'NZD ' + n.toLocaleString('en-NZ', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const decimal = (n) => Number(n.toFixed(6)).toLocaleString('en-NZ', { maximumFractionDigits: 6 })
// Three decimals, as in the estimate. Keep more for the small quantities of a single part.
const quantity = (key, n) =>
  (Math.abs(n) < 1 ? decimal(n) : n.toLocaleString('en-NZ', { maximumFractionDigits: 3 })) +
  ' ' +
  key.split('_').at(-1).replace('m3', 'm³').replace('m2', 'm²')

const labels = {
  slab_m2: 'Floor area',
  slab_m3: 'Slab concrete',
  pads_m3: 'Pad concrete',
  roof_m2: 'Roof cover',
  wall_m2: 'External walls',
  frame_kg: 'Frame steel',
  plates_kg: 'Base plates, gross',
}
const steel = {
  keys: ['frame_kg', 'plates_kg'],
  of: 'modelled steel',
  sources: ['mass_per_m', 'height', 'bay', 'plate_thickness'],
  note: 'Frames and base plates only. Anchors, purlins and connections are not included.',
}
const frame = {
  keys: ['frame_kg'],
  of: 'frame steel',
  sources: ['mass_per_m', 'height', 'bay'],
  note: 'Columns and rafters only.',
}
const roof = { keys: ['roof_m2'], of: 'roof cover', sources: ['length', 'width', 'pitch', 'overhang'] }
const walls = {
  keys: ['wall_m2'],
  of: 'external walls',
  sources: ['length', 'width', 'height'],
  note: 'Openings are taken off.',
}
const floor = { keys: ['slab_m2'], of: 'floor', sources: ['length', 'width'] }
// Clear on their own: “steel weight”, “what is the roof area”.
const measures = {
  'steel weight': steel,
  'frame weight': frame,
  'frame steel weight': frame,
  'portal steel weight': frame,
  'roof area': roof,
  'wall area': walls,
  'external wall area': walls,
  'floor area': floor,
  'slab area': floor,
  'slab volume': { keys: ['slab_m3'], of: 'slab concrete', sources: ['length', 'width', 'thickness'] },
}
// Clear only after “how much”. “Show cladding” is a view of the model.
const materials = {
  steel,
  steelwork: steel,
  'structural steel': steel,
  'frame steel': frame,
  'portal steel': frame,
  roofing: roof,
  'roof cover': roof,
  'roof cladding': roof,
  'wall cladding': walls,
  cladding: {
    keys: ['roof_m2', 'wall_m2'],
    of: 'roof cover and external walls',
    sources: ['length', 'width', 'height', 'pitch'],
    note: 'Openings in the walls are taken off.',
  },
}

export function measured(q) {
  const subject = q.replace(/ (?:(?:is|are) (?:there|needed)|do (?:i|we) need)$/, '')
  const material = subject.match(/^(?:how much|calculate) (?:the )?(.+)$/)?.[1]
  if (Object.hasOwn(materials, material)) return materials[material]
  const name = subject
    .replace(/^(?:what (?:is|are)|how much|calculate|show|list) /, '')
    .replace(/^the /, '')
  return Object.hasOwn(measures, name) ? measures[name] : null
}

// The estimate lines behind a plain name, so “how much does the slab cost” includes its edge forms.
const priced = [
  [/^(?:floor |concrete |ground )?slab$|^floor$/, ['slab_m3', 'slab_edge_form_m2']],
  [/^(?:pads|footings|pad footings|foundations)$/, ['pads_m3']],
  [/^concrete$/, ['slab_m3', 'pads_m3']],
  [/^formwork$|^edge forms$/, ['slab_edge_form_m2']],
  [/^(?:structural )?steel$|^steelwork$/, ['frame_kg', 'plates_kg', 'bolts_each']],
  [/^(?:steel |portal )?frames?$|^(?:portal|frame) steel$/, ['frame_kg']],
  [/^base plates$/, ['plates_kg']],
  [/^(?:anchors|anchor bolts)$/, ['bolts_each']],
  [/^roof(?:ing| cover| cladding)?$/, ['roof_m2']],
  [/^(?:external )?walls$|^wall cladding$/, ['wall_m2']],
  [/^cladding$/, ['roof_m2', 'wall_m2']],
]
const whole = /^(?:whole |entire )?(?:building|warehouse|project|job)$/
const work = '(?:it|(?:the )?(?:building|warehouse|project|job|work|programme|construction))'
const finishes = new RegExp(
  '^when (?:is|does|will) ' +
    work +
    ' (?:be )?(?:due to )?(?:finish|finished|complete|completed|done|ready|end)$' +
    '|^what is the (?:finish|completion|end) date$',
)
const lasts = new RegExp(
  '^how long (?:does|will|would) ' +
    work +
    ' take(?: to (?:build|finish|complete))?$' +
    '|^how long is the (?:project|job|work|programme|construction)$',
)
const sizes = {
  big: 'size',
  large: 'size',
  long: 'length',
  wide: 'width',
  high: 'height',
  tall: 'height',
}

// Everyday wording for cost, size and dates. “This”, “that” and “it” have a cost only after another answer.
export function plainQuestion(q) {
  if (finishes.test(q)) return { kind: 'finish' }
  if (lasts.test(q)) return { kind: 'duration' }
  const size =
    q.match(/^how (big|large|long|wide|high|tall) is the (?:building|warehouse)$/) ||
    q.match(/^what (size|length|width|height) is the (?:building|warehouse)$/) ||
    q.match(/^what is the (size|length|width|height) of the (?:building|warehouse)$/) ||
    q.match(/^what is the (?:building|warehouse) (size|length|width|height)$/)
  if (size) return { kind: 'size', of: sizes[size[1]] || size[1] }
  if (/^what is the (?:total |overall )?(?:cost|price)$/.test(q)) return { kind: 'cost' }
  const item = (q.match(/^(?:how much|what) (?:does|do|will|would) (.+) cost$/) ||
    q.match(/^(?:what is|show) the (?:total )?(?:cost|price) of (.+)$/) ||
    q.match(/^how much (?:is|are) (.+)$/))?.[1].replace(/^the /, '')
  if (!item) return null
  if (whole.test(item)) return { kind: 'cost' }
  const metrics = priced.find(([name]) => name.test(item))?.[1]
  return metrics ? { kind: 'cost', item, metrics } : null
}

function sizeReply(model, of) {
  const { length, width, height, pitch, roof_form } = model.params
  const metres = (n) => n.toLocaleString('en-NZ', { maximumFractionDigits: 3 }) + ' m'
  const ridge =
    roof_form === 'gable' && [width, height, pitch].every((n) => n != null)
      ? height + (width / 2) * Math.tan((pitch * Math.PI) / 180)
      : null
  const needed = { size: [length, width], length: [length], width: [width], height: [height] }[of]
  if (needed.some((n) => n == null)) throw new Error('That size is missing from this model.')
  return {
    summary:
      'The warehouse is ' +
      {
        size: () => metres(length) + ' long and ' + metres(width) + ' wide',
        length: () => metres(length) + ' long',
        width: () => metres(width) + ' wide',
        height: () =>
          metres(height) +
          ' high at the eaves' +
          (ridge == null ? '' : ' and ' + metres(ridge) + ' at the ridge'),
      }[of]() +
      '.',
    rows: [
      ['Length', length],
      ['Width', width],
      ['Eaves height', height],
      ['Ridge height', ridge],
    ]
      .filter(([, n]) => n != null)
      .map(([label, n]) => [label, metres(n)]),
    sources: ['length', 'width', 'height', 'pitch'],
  }
}

export function warehouseReply(study, text, selected, prior) {
  const q = clean(text)
  const { model, bill, programme } = study
  const totals = model?.totals
  const targets = {
    'show the model': 'Model',
    'show model': 'Model',
    'show the drawings': 'Drawings',
    'show drawings': 'Drawings',
    'show the estimate': 'Estimate',
    'show the programme': 'Programme',
    'open analysis': 'Analysis',
    'show the plans': 'Drawings',
    'show plans': 'Drawings',
    'show estimate': 'Estimate',
    'show programme': 'Programme',
  }
  if (!model && targets[q] !== 'Drawings')
    throw new Error('Review the missing or conflicting drawing details first.')
  if (Object.hasOwn(targets, q)) return { view: targets[q], summary: 'Opened ' + targets[q] + '.' }
  if (
    /^(?:export|download|generate|create|give me) (?:the )?(?:deliverables|drawings|plans|review package|estimate|workbook|programme|files|pdf|quantity workbook)$/.test(
      q,
    )
  )
    return {
      summary: 'These draft files use the saved model and its study inputs.',
      files: ['drawings.pdf', 'soq.xlsx', 'project.xml', 'activities.xer', 'review.zip'],
    }
  const plain = plainQuestion(q)
  if (plain?.kind === 'size') return sizeReply(model, plain.of)
  const ask = measured(q)
  if (ask) {
    const { keys, of, sources, note } = ask
    if (keys.some((k) => totals[k] == null))
      throw new Error('That quantity is missing from this model.')
    return {
      summary: quantity(keys[0], keys.reduce((sum, k) => sum + totals[k], 0)) + ' of ' + of + '.',
      metrics: keys,
      rows: keys.map((k) => [labels[k], quantity(k, totals[k])]),
      note,
      sources,
    }
  }
  if (
    /^(?:what (?:is|are) |show |list )?(?:the )?(?:quantities|dimensions|model summary|building dimensions|roof pitch)$/.test(
      q,
    )
  ) {
    const p = model.params
    return {
      summary: 'The warehouse measures ' + decimal(p.length) + ' × ' + decimal(p.width) + ' m.',
      rows: [
        ['Roof pitch', p.pitch == null ? 'Unknown' : decimal(p.pitch) + '°'],
        ...Object.entries(labels)
          .filter(([key]) => totals[key] != null)
          .map(([key, label]) => [label, quantity(key, totals[key])]),
      ],
      sources: ['length', 'width', 'thickness', 'pitch'],
    }
  }
  if (
    /^(how much|show|calculate|what is the volume of) (?:the )?(?:slab |pad )?concrete(?: is (?:there|in the slabs?|in the pads|needed)| do (?:i|we) need| volume| quantities)?$/.test(
      q,
    )
  ) {
    const keys = ['slab_m3', 'pads_m3'].filter(
      (k) =>
        totals[k] != null &&
        (!q.includes('slab') || k === 'slab_m3') &&
        (!q.includes('pad') || k === 'pads_m3'),
    )
    if (!keys.length) throw new Error('No matching concrete quantities on this revision.')
    return {
      summary: decimal(keys.reduce((sum, k) => sum + totals[k], 0)) + ' m³ of modelled concrete.',
      metrics: keys,
      rows: keys.map((k) => [k === 'slab_m3' ? 'Floor slab' : 'Pads', quantity(k, totals[k])]),
      sources: keys.flatMap((k) =>
        k === 'slab_m3' ? ['length', 'width', 'thickness'] : ['pad_width', 'pad_length', 'pad_depth'],
      ),
    }
  }
  if (
    /^(?:what is this(?: part)?(?: made of)?|describe (?:this|the selection|this part)|where did this come from|show sources for this)$/.test(
      q,
    )
  ) {
    const e = model.elements.find((e) => e.id === selected)
    if (!e) throw new Error('Select a part in the model first.')
    return {
      part: e.id,
      summary: e.id + ' · ' + e.type + ' · ' + e.material,
      rows: [
        ['Size', e.size.map(decimal).join(' × ') + ' m'],
        ...Object.entries(e.quantities).map(([k, n]) => [
          k.split('_').slice(0, -1).join(' '),
          quantity(k, n),
        ]),
      ],
      sources: e.sources,
    }
  }
  if (
    plain?.kind === 'cost' ||
    /^(?:how much (?:does|will|would) (?:this|that|it) cost|what (?:does|will|would) (?:that|this|it) cost|what is the estimate|break down the costs|show costs|price (?:that|it))$/.test(
      q,
    )
  ) {
    const follow = /\b(that|this|it)\b/.test(q)
    const metrics = plain?.metrics || (follow && !(q.includes('this') && selected) && prior?.metrics)
    const part = follow && !metrics && (q.includes('this') ? selected : prior?.part || selected)
    if (follow && prior?.alternatives && !part)
      throw new Error('Choose an option to review its cost first.')
    if (follow && q.includes('that') && !metrics && !part)
      throw new Error('Ask about concrete or select a model part first.')
    const rows = bill.rows.filter((r) =>
      part ? r.parts.some((p) => p.id === part) : !metrics || metrics.includes(r.metric),
    )
    if (!rows.length || (metrics && rows.length !== metrics.length))
      throw new Error('No matching estimate lines for all the requested quantities.')
    if (part)
      return {
        part,
        summary: 'Whole estimate lines containing ' + part + '. Costs may include other parts.',
        rows: rows.map((r) => [r.label, amount(r.cost)]),
        note: bill.scope,
        files: ['soq.xlsx'],
      }
    const unpriced = rows.filter((r) => r.cost == null).length
    const cents = rows.reduce((n, r) => n + Math.round((r.cost || 0) * 100), 0)
    if (unpriced === rows.length)
      return { summary: 'All matching lines are unpriced.', metrics: metrics || undefined }
    return {
      summary:
        (plain?.item
          ? 'For the ' + plain.item
          : metrics
            ? 'For those quantities'
            : 'For the measured work') +
        ', the priced subtotal is ' +
        amount(cents / 100) +
        '.' +
        (unpriced ? ' ' + unpriced + ' unpriced.' : ''),
      rows: rows.map((r) => [r.label, amount(r.cost)]),
      metrics: metrics || undefined,
      note: (bill.basis || 'Sample rates') + ' · ' + bill.scope,
      files: ['soq.xlsx'],
    }
  }
  if (
    plain ||
    /^(?:show |what is )?(?:the )?(?:construction sequence|schedule|programme|finish date)$/.test(q)
  ) {
    const tasks = programme.tasks
    const [start] = tasks.map((t) => t.start).sort()
    const [end] = tasks.map((t) => t.end).sort().reverse()
    const days = (Date.parse(end) - Date.parse(start)) / 86400000 + 1
    return {
      summary: !programme.dated
        ? 'No calendar has been supplied.'
        : plain?.kind === 'duration'
          ? days + ' calendar days, from ' + start + ' to ' + end + '.'
          : 'Planned finish ' + end + '.',
      rows: tasks.map((t) => [t.title, programme.dated ? t.start + ' – ' + t.end : t.id]),
      note: programme.warning,
      files: programme.dated ? ['project.xml', 'activities.xer'] : [],
    }
  }
  if (/^(?:add|change|set|increase|decrease|reduce|raise|lower) |^(?:undo|redo)$/.test(q))
    return { edit: q }
  throw new Error(
    'I can check dimensions, quantities, costs and dates, or preview an edit. Try “Add another bay” or “How much concrete do we need?”',
  )
}

export const buildRequest = (message) =>
  /^(?:(?:build|create)(?: me)? (?:a |the )?(?:new )?(?:warehouse )?(?:model|study)(?: from (?:these|the|my|attached) (?:drawings|plans|pdfs|files))?|(?:model|import|read) (?:these|the|my|attached) (?:drawings|plans|pdfs|files))$/.test(
    clean(message),
  )

export function lastReply(thread, rev) {
  const last = thread.at(-1)
  return last?.rev === rev ? last.reply : null
}

export function comparison(thread, rev) {
  return thread.findLast((t) => t.rev === rev && t.reply?.alternatives)?.reply.alternatives
}
export function optionIndex(q) {
  const match = q.match(
    /^(?:preview|use|show|switch to|choose|go with|try) (?:the )?(?:option |alternative |scheme )?([1-9]|[a-i])$/,
  )
  if (!match) return null
  return /[a-i]/.test(match[1]) ? match[1].charCodeAt(0) - 97 : Number(match[1]) - 1
}
export function buildingPrice(q, part, prior) {
  const plain = plainQuestion(q)
  if (plain?.kind === 'cost' && !plain.item) return 'priced subtotal'
  if (
    !/^(?:how much (?:does|will|would) (?:the (?:project|building)|it|that|this|this part) cost|what (?:does|will|would) (?:that|this|it|this part) cost|show (?:the )?(?:estimate|costs)|what is the (?:cost|price|estimate|total cost)|price (?:it|that|this))$/.test(
      q,
    )
  )
    return null
  if (/\b(this|that|it)\b/.test(q)) {
    if (part && /\bthis\b/.test(q)) return 'cost of this part'
    if (q.includes('this part')) throw new Error('Select a model part first.')
    if (prior?.quantity) return 'cost of ' + prior.quantity
    if (prior?.alternatives) throw new Error('Choose an option to check its cost and finish date.')
    if (part) return 'cost of this part'
    if (prior?.parts?.length === 1) return 'cost of ' + prior.parts[0]
    if (q.includes('that') || prior?.parts?.length)
      throw new Error('Ask about a quantity or select a part before asking for its cost.')
  }
  return 'priced subtotal'
}

export function buildingDates(q, part) {
  if (!['finish', 'duration'].includes(plainQuestion(q)?.kind)) return null
  return part && /\bit\b/.test(q) ? 'when does this part finish' : 'when does the project finish'
}

export function warehouseEdits(q) {
  if (!q.startsWith('compare ')) return null
  const list = q.slice(8)
  const dimensions = list.match(
    /^(?:the )?(slab thickness|slab length|slab width|pad width|pad length|pad depth|roof pitch|pitch) (?:at|of) (.+?) ?(degrees|°|mm|cm|m)$/,
  )
  let edits
  if (dimensions) {
    const sizes = dimensions[2].split(/, ?(?:and )?| and | or | vs /)
    if (sizes.some((s) => !/^\d+(?:\.\d+)?$/.test(s)))
      throw new Error('Supply numbers followed by a common unit.')
    edits = sizes.map(
      (v) =>
        'Set ' + dimensions[1] + ' to ' + v + ' ' + (dimensions[3] === '°' ? 'degrees' : dimensions[3]),
    )
  } else edits = list.split(/ *; *| vs\.? | versus /)
  if (edits.length < 2 || edits.length > 3 || edits.some((e) => !e))
    throw new Error('Compare two or three options. Try “Compare slab thickness at 160, 175 and 200 mm”.')
  return edits
}

export function rankOptions(q, choices) {
  const rank = q.match(
    /^(?:which (?:one |option |scheme )?(?:is |finishes )?(?:the )?|show (?:me )?the )(cheapest|least expensive|fastest|earliest|quickest)(?: option| scheme)?$/,
  )
  if (!rank) return null
  if (!choices?.length) throw new Error('Compare designs on this revision first.')
  const price = ['cheapest', 'least expensive'].includes(rank[1])
  const rows = choices.map((c, i) => ({
    id: c.name || i + 1,
    value: price ? (c.delta == null ? null : (c.subtotal ?? c.total)) : c.finish,
  }))
  if (rows.some((r) => r.value == null))
    throw new Error(
      price
        ? 'Some options have incomplete prices. Check the rates before ranking them.'
        : 'Each option needs a calculated finish date.',
    )
  const best = rows.reduce((a, b) => (a.value < b.value ? a : b))
  const winners = rows.filter((row) => row.value === best.value).map((row) => row.id)
  return {
    summary:
      (price ? 'Lowest priced subtotal' : 'Earliest planned finish') +
      ' · ' +
      (price ? amount(best.value) : best.value) +
      '. ' +
      (winners.length === 1 ? 'Option ' : 'Tied options ') +
      winners.join(', ') +
      '.',
    basis: 'Compared the alternatives only. Preview an option to review it before saving.',
  }
}

export function buildingView(q, rows) {
  if (q === 'show all levels' || q === 'show the whole building')
    return {
      single: false,
      cut: false,
      summary: 'Showing every level, including the roof and ceilings.',
    }
  if (/^(show|hide) (?:the )?roof(?: and ceilings)?$/.test(q)) {
    const cut = q.startsWith('hide')
    return { cut, summary: cut ? 'Hid the roof and ceilings.' : 'Restored the roof and ceilings.' }
  }
  const level = q.match(/^show (?:only (.+)|(.+) only|(l\d+|level \d+))$/)
  if (!level) return null
  const name = level[1] || level[2] || level[3]
  const matches = rows.filter((r) =>
    [r.name.toLowerCase(), r.id.toLowerCase(), 'level ' + r.id.slice(1)].includes(name),
  )
  if (matches.length !== 1) throw new Error('Use a unique level name or ID.')
  const row = matches[0]
  return {
    level: Number(row.id.slice(1)),
    single: true,
    summary: 'Showing ' + row.id + ' · ' + row.name + ' only.',
  }
}

export function buildingChange(q, rows, part, type, prior) {
  const target = prior?.clarifySlab
  if (target) {
    const name = q.replace(/^(?:on |use )/, '')
    const matches = rows.filter((r) =>
      [r.name.toLowerCase(), r.id.toLowerCase(), 'level ' + r.id.slice(1)].includes(name),
    )
    if (matches.length > 1) throw new Error('Use the level ID to choose between duplicate names.')
    if (matches.length === 1) return 'set slab thickness on ' + matches[0].id + ' to ' + target
  }
  const text = q.replace(/^what if (?:we |i )?(?:set|make|made|change) /, 'make ')
  if (!/^(?:set|increase|decrease|reduce|change|make) /.test(text)) return null
  const explicit = text
    .replace(/^(change|make) /, 'set ')
    .replace(/^set (.+?)(?<! to) (\d[.\d]* ?(?:m|cm|mm))(?: thick)?$/, 'set $1 to $2')
  const slab = explicit.match(
    /^(?:set (?:the |this )?slab(?: thickness)? to (\d[.\d]* ?(?:m|cm|mm))(?: thick)?)$/,
  )
  if (slab) {
    if (explicit.includes('this slab') && type !== 'slab') throw new Error('Select a slab first.')
    const level = type === 'slab' && rows.find((r) => r.ids.includes(part))
    if (!level)
      return {
        summary: 'Which level should have the ' + slab[1] + ' slab?',
        clarifySlab: slab[1],
        levels: rows.map((r) => ({ id: r.id, name: r.name })),
      }
    return 'set slab thickness on ' + level.id + ' to ' + slab[1]
  }
  return explicit.replace(
    /^(set|increase|reduce|decrease) (?:this|the selected) (door|window) /,
    '$1 selected $2 ',
  )
}

// Keep evidence lookups separate from edit, export and navigation commands.
export function evidenceQuestion(text, prior) {
  const q = clean(text)
  if (
    prior?.matches &&
    /^(?:does (?:that|it|this) match(?: the (?:model|drawings))?|do they agree|which (?:one )?matches(?: the model)?|where did (?:that|it) come from|show (?:me )?the sources)$/.test(
      q,
    )
  )
    return prior.question
  if (/^(?:find|search|look for|check the documents|check the files)\b/.test(q)) return q
  if (
    /^(?:what|how|does|do|where|which|is|are|tell me|show)\b/.test(q) &&
    /\b(?:files?|documents?|specs?|specifications?|tender|pack|notes?|drawings?|plans?)\b/.test(q) &&
    !/^show (?:the )?(?:drawings|plans|drawing \S+)$/.test(q)
  )
    return q
  if (
    /^(?:what|how|is|does|and)\b/.test(q) &&
    /\b(?:how thick|thickness|pitch|slope|eaves height|concrete grade|concrete strength|pad depth|bay spacing|slab length|slab width)\b/.test(
      q,
    )
  )
    return q
  if (
    prior?.matches &&
    /^(?:what about|how about|and) /.test(q) &&
    !/\b(?:cost|price|dates|programme|concrete|volume)\b/.test(q)
  )
    return q.replace(/^(?:what about|how about|and) /, '')
  return null
}

export function sourceDecision(message, prior) {
  if (!prior?.matches?.length) return null
  const match = message.match(/^(?:use|try|preview) (?:the )?(.+?) because (.+)$/i)
  if (!match) return null
  const [, target, reason] = match
  const name = target.toLowerCase()
  const candidates = prior.matches.filter((hit) => {
    if (!hit.canPreview) return false
    if (name === hit.name.toLowerCase()) return true
    if (name === 'spreadsheet value') return /\.(xlsx|csv)$/i.test(hit.name)
    const mm = name.match(/^(\d+(?:\.\d+)?)\s*mm$/)
    return mm && prior.field === 'thickness' && Math.abs(hit.value * 1000 - Number(mm[1])) < 1e-8
  })
  if (candidates.length !== 1 || prior.count > prior.matches.length)
    throw new Error('Choose one source in the reply and enter the reason there.')
  const [hit] = candidates
  return { file: hit.hash, index: hit.index, reason }
}
