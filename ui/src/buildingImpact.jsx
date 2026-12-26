import { Btn } from './kit'

const money = (n) =>
  n == null ? '—' : n.toLocaleString('en-NZ', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

export function BuildingImpact({ report, save, busy }) {
  const { rev, prices, estimate, programme, days } = report
  const records = [report.save_estimate && 'E1', report.save_programme && 'P1']
    .filter(Boolean)
    .join(' and ')
  const changes = prices?.rows.filter((r) => r.status !== 'Matched' || r.old_qty !== r.new_qty)
  return (
    <details open={!!save}>
      <summary>
        {save ? 'Cost and finish date' : 'Saved with ' + records} · compared with R{rev}
      </summary>
      {prices && (
        <>
          <p>
            R{rev} E{estimate} · {report.source}
          </p>
          <p>
            Priced subtotal NZD {money(prices.baseline)} → {money(prices.alternative)} excluding GST
          </p>
          {prices.change == null ? (
            <p className="notice">
              Incomplete prices. No total change available. Unpriced lines in R{rev} ·{' '}
              {prices.missing.length}. In R{rev + 1} · {prices.excluded.length}. Check the rates below.
            </p>
          ) : (
            <strong>Total change NZD {money(prices.change)}</strong>
          )}
          {changes.map((r) => (
            <div className="floorCut" key={r.code}>
              <strong>
                {r.code} · {r.new_name || r.old_name}
              </strong>
              <div className="row wrap">
                <span>
                  {r.old_qty ?? '—'} → {r.new_qty ?? '—'} {r.unit}
                </span>
                <span>
                  {r.status === 'Matched'
                    ? 'Change NZD ' + money(r.change)
                    : r.status === 'Removed' && r.old_amount != null
                      ? 'Removed · NZD ' + money(-r.old_amount)
                      : r.status}
                </span>
              </div>
            </div>
          ))}
          {!report.save_estimate && <p>No rates match. Enter new rates on R{rev + 1}.</p>}
        </>
      )}
      {programme && (
        <>
          <p>
            R{rev} P{programme} · {report.calendar}
          </p>
          <p>
            Finish {report.before} → {report.finish} ·{' '}
            <strong>
              {days === 0
                ? 'Same finish date'
                : Math.abs(days) +
                  ' calendar ' +
                  (Math.abs(days) === 1 ? 'day' : 'days') +
                  (days > 0 ? ' later' : ' earlier')}
            </strong>
          </p>
        </>
      )}
      <p>Site records, load studies and review decisions stay with R{rev}.</p>
      {save && records && (
        <Btn className="primary" disabled={busy} onClick={save}>
          Save R{rev + 1} with {records}
        </Btn>
      )}
    </details>
  )
}
