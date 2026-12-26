import { useState } from 'react'
import { Download } from 'lucide-react'
import { Btn } from './kit'
import { num, title } from './views'

export function ScheduleReview({ study, review, busy }) {
  const [result, setResult] = useState(),
    [accepted, accept] = useState(false)
  const reprice = result?.changes.filter((c) => c.status === 'reprice' && c.rate != null).length || 0
  const removed = result?.changes.filter((c) => c.status === 'removed').length || 0
  return (
    <>
      <p>
        Choose a previous quantities export from this study. Keep its codes and source notes. Add rates
        as numbers. Use one worksheet with plain values, up to 2 MB.
      </p>
      <input
        type="file"
        accept=".xlsx"
        aria-label="Priced schedule"
        disabled={busy}
        onChange={(e) => {
          const file = e.target.files[0]
          if (file) {
            setResult(null)
            accept(false)
            review(file, setResult)
          }
          e.target.value = ''
        }}
      />
      {busy && <p>Checking quantities and rates…</p>}
      {result && (
        <>
          <section>
            <h3>
              R{result.source} → R{result.revision} · Measured items
            </h3>
            {result.changes.map((row) => (
              <div className="changeLine" key={row.code}>
                <div className="row">
                  <strong>
                    {row.code} · {row.label}
                    {row.newLabel && row.newLabel !== row.label ? ' → ' + row.newLabel : ''}
                  </strong>
                  <span className="badge">{title(row.status)}</span>
                </div>
                <div className="row">
                  <span>
                    {row.before == null ? '—' : num(row.before)} →{' '}
                    {row.after == null ? '—' : num(row.after)} {row.unit}
                  </span>
                  <span>{row.rate == null ? 'Unpriced' : 'Rate ' + num(row.rate)}</span>
                </div>
                {row.rate != null && (
                  <small>
                    Amount {num(row.oldAmount)} →{' '}
                    {row.status === 'reprice'
                      ? 'Enter a new rate'
                      : row.newAmount == null
                        ? 'Removed'
                        : num(row.newAmount)}
                  </small>
                )}
              </div>
            ))}
          </section>
          <p>
            {result.manual.length} additional rows retained. Updated amounts use the workbook rates. The
            original file stays unchanged. This download contains values only.
          </p>
          {(removed > 0 || reprice > 0) && (
            <label className="notice row">
              <input
                className="fam-check"
                type="checkbox"
                checked={accepted}
                onChange={(e) => accept(e.target.checked)}
              />
              <span>
                {removed > 0 && <>Exclude the {removed} removed items from the new copy. </>}
                {reprice > 0 && (
                  <>
                    Clear {reprice} previous {reprice === 1 ? 'rate' : 'rates'} for changed
                    specifications in the new copy.
                  </>
                )}
              </span>
            </label>
          )}
          <Btn
            className="primary"
            disabled={busy || ((removed > 0 || reprice > 0) && !accepted)}
            onClick={() =>
              saveWorkbook(result.workbook, 'Vouch-' + study.id + '-R' + study.rev + '-updated.xlsx')
            }
            icon={Download}
          >
            Download revised workbook
          </Btn>
        </>
      )}
    </>
  )
}

function saveWorkbook(workbook, filename) {
  const blob = new Blob([Uint8Array.from(atob(workbook), (c) => c.charCodeAt(0))], {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = filename
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 30000)
}
export function StudyQuantities({ record: r, request, selected = null }) {
  const [busy, work] = useState(false)
  const [error, fail] = useState('')
  const [ready, show] = useState(null)
  const selection = JSON.stringify(selected)
  const filename = 'Vouch-' + r.project + '-R' + r.rev + '-' + r.kind + '-' + r.id.slice(0, 8) + '.xlsx'
  async function prepare() {
    work(true)
    fail('')
    try {
      const data = await request(r.project + '/studies/' + r.id + '/quantities', { selected })
      show({ selection, workbook: data.workbook })
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  return (
    <div className="row wrap">
      {ready?.selection === selection ? (
        <Btn icon={Download} className="primary" onClick={() => saveWorkbook(ready.workbook, filename)}>
          Download quantity workbook
        </Btn>
      ) : (
        <Btn
          disabled={busy || selected?.length === 0 || selected?.length > 1998}
          onClick={prepare}
          className="text"
        >
          {busy ? 'Checking quantities…' : 'Prepare Quantities'}
        </Btn>
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  )
}
