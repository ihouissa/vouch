import { readFile, toFile, totals } from './family/react/price.js'

// Only the measured cost inputs travel. Keep drawings, notes and people in the project.
function checkedFile(id, title, currency, sections, amounts, subtotal, total) {
  const file = toFile({ id, title, state: 'draft', sections }, { markup: 0, tax: 0 }, {
    app: 'vouch', currency,
  })
  const { estimate } = readFile(file)
  const check = estimate && totals(estimate, estimate.rates)
  if (!check || file.total !== total || check.together !== (subtotal ?? 0) ||
      check.rows.some((r) => (r.ready ? r.sell : null) !== amounts.get(r.id))) {
    throw new Error('The shared file would change an amount. Keep the original estimate for review.')
  }
  return file
}

export function warehouseFile({ id, rev, bill, priceInputs, customRates }) {
  const key = id + '-R' + rev
  const sections = new Map()
  const amounts = new Map()
  for (const row of bill.rows) {
    const { metric, trade, label, unit, quantity } = row
    if (!sections.has(trade)) {
      sections.set(trade, { id: 'trade-' + sections.size, name: trade, lines: [] })
    }
    const line = {
      id: metric, name: label, unit, qty: quantity,
      from: { app: 'vouch', kind: 'measure', id: key + '/' + metric, text: label },
    }
    Object.assign(line, priceInputs[metric])
    amounts.set(metric, row.cost)
    sections.get(trade).lines.push(line)
  }
  const title = 'Measured work R' + rev + (customRates ? ' · Project rates' : ' · Sample rates')
  return checkedFile(key, title, bill.currency, [...sections.values()], amounts, bill.priced_subtotal, bill.total)
}

export function buildingFile(model, rev, version, report) {
  const title = 'Building R' + rev + ' · Estimate E' + version
  const key = model + '-R' + rev + '-E' + version
  const lines = report.rows.map(({ code, name, unit, quantity, rate }) => ({
    id: code, name, unit: unit === 'ea' ? 'each' : unit, qty: quantity, rate,
    from: { app: 'vouch', kind: 'measure', id: key + '/' + code, text: code },
  }))
  const amounts = new Map(report.rows.map((row) => [row.code, row.amount]))
  return checkedFile(key, title, 'NZD', [{ id: 'building', name: title, lines }], amounts,
    report.subtotal, report.missing.length ? null : report.subtotal)
}
