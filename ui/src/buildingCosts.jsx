import { useState } from 'react'
import { EstimateDownload } from './estimateDownload'
import { buildingFile } from './estimateFile'
import { Btn } from './kit'

const money = (n) =>
  n == null
    ? 'Unpriced'
    : n.toLocaleString('en-NZ', { minimumFractionDigits: 2, maximumFractionDigits: 2 })

export function BuildingCosts({ rev, request, path, choose, editable, areas }) {
  const [record, show] = useState()
  const [rates, update] = useState({})
  const [source, note] = useState('')
  const [author, sign] = useState('')
  const [report, display] = useState()
  const [version, select] = useState(0)
  const [busy, work] = useState(false)
  const [error, fail] = useState('')
  const [code, focus] = useState('')
  const base = path + '/' + rev + '/estimate'
  const originals = new Map(areas.map((a) => [a.ref, a]))
  const selected = (report?.rows || record?.lines)?.find((r) => r.code === code)
  const refs = [...new Set(selected?.parts.flatMap((p) => p.sources))]
  function edit() {
    display(null)
    select(0)
    fail('')
  }
  async function run(action, id) {
    work(true)
    fail('')
    try {
      const data =
        action === 'read'
          ? await request(base + '/' + id)
          : await request(
              base,
              action === 'load'
                ? undefined
                : {
                    model: record.model,
                    seq: record.versions.length,
                    author: author.trim(),
                    source: source.trim(),
                    rates,
                    checksum: action === 'save' ? report.checksum : null,
                  },
            )
      const result = data.estimate || data.preview || data.latest
      const lines = result?.rows || data.lines
      const saved = data.estimate ? data : data.latest ? data.versions.at(-1) : null
      if (action !== 'read') show({ ...data, lines })
      display(result)
      select(saved?.seq || 0)
      update(Object.fromEntries(lines.map((r) => [r.code, r.rate ?? null])))
      if (saved) {
        note(saved.source)
        sign(saved.author)
      }
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  return (
    <details
      onToggle={(e) => {
        if (e.currentTarget.open && !record && !busy) run('load')
      }}
    >
      <summary>Quantity survey and rates · R{rev}</summary>
      {busy && <p role="status">Checking quantities…</p>}
      {error && (
        <p role="alert" className="notice">
          {error}{' '}
          <Btn disabled={busy} onClick={() => run('load')}>
            Reload estimates
          </Btn>
        </p>
      )}
      {record && (
        <>
          <p>{record.warning} Choose a line code to inspect the model parts and drawing marks.</p>
          {!!record.versions.length && (
            <label>
              Estimate
              <select
                className="fam-input"
                value={version}
                disabled={busy}
                onChange={(e) => run('read', Number(e.target.value))}
              >
                <option value={0} disabled>
                  Unsaved estimate
                </option>
                {record.versions.map((v) => (
                  <option key={v.seq} value={v.seq}>
                    E{v.seq} · {v.author} · {money(v.subtotal)} · {v.missing} unpriced
                  </option>
                ))}
              </select>
            </label>
          )}
          <div className="table surveyLines">
            <table>
              <thead>
                <tr>
                  <th>Code</th>
                  <th>Measured item</th>
                  <th>Quantity</th>
                  <th>Rate (NZD)</th>
                  <th>Amount (NZD)</th>
                </tr>
              </thead>
              <tbody>
                {(report?.rows || record.lines).map((r) => (
                  <tr key={r.code}>
                    <td>
                      <Btn
                        className="text"
                        aria-pressed={r.code === code}
                        onClick={() => focus(r.code === code ? '' : r.code)}
                      >
                        {r.code}
                      </Btn>
                    </td>
                    <td>{r.name}</td>
                    <td>
                      {r.quantity} {r.unit}
                    </td>
                    <td>
                      <input
                        className="fam-input"
                        aria-label={'Rate ' + r.code}
                        type="number"
                        min="0"
                        step="any"
                        disabled={busy || !editable}
                        value={rates[r.code] ?? ''}
                        onChange={(e) => {
                          edit()
                          update({
                            ...rates,
                            [r.code]: e.target.value === '' ? null : Number(e.target.value),
                          })
                        }}
                      />
                    </td>
                    <td className={report && r.amount != null ? 'priced' : undefined}>
                      {report ? money(r.amount) : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {selected && (
            <div className="floorCut">
              <strong>
                {selected.code} · {selected.name}
              </strong>
              <div className="sectionParts">
                {selected.parts.map((p) => (
                  <Btn key={p.id} className="source" onClick={() => choose(p.id)}>
                    {p.id} · {Number(p.quantity.toFixed(6))} {selected.unit}
                    {report && p.amount != null && ' · NZD ' + money(p.amount)}
                  </Btn>
                ))}
              </div>
              {refs.map((ref) => {
                const a = originals.get(ref)
                return (
                  a && (
                    <a
                      key={ref}
                      download
                      href={
                        '/api/' +
                        path.split('/building')[0] +
                        '/' +
                        a.file +
                        '/' +
                        a.page +
                        '/takeoff/' +
                        a.receipt +
                        '/measured.pdf'
                      }
                    >
                      {a.subject} · {a.mark} · {a.file_name} p{a.page}
                    </a>
                  )
                )
              })}
            </div>
          )}
          <fieldset className="rateEditor" disabled={!editable || busy}>
            <label>
              Estimator
              <input
                className="fam-input"
                value={author}
                maxLength={80}
                onChange={(e) => {
                  edit()
                  sign(e.target.value)
                }}
              />
            </label>
            <label>
              Source of rates
              <input
                className="fam-input"
                value={source}
                maxLength={500}
                onChange={(e) => {
                  edit()
                  note(e.target.value)
                }}
              />
            </label>
          </fieldset>
          {report && (
            <p>
              <strong>Priced subtotal · NZD {money(report.subtotal)}</strong> · {report.missing.length}{' '}
              unpriced {report.missing.length === 1 ? 'line' : 'lines'}
            </p>
          )}
          {version ? (
            <div className="row wrap">
              {Object.entries({
                xlsx: 'Priced quantity workbook',
                csv: 'Product costs CSV',
                pdf: 'Draft survey PDF',
              }).map(([ext, title]) => (
                <a key={ext} download href={'/api/' + base + '/' + version + '.' + ext}>
                  {title}
                </a>
              ))}
              {!busy && (
                <EstimateDownload
                  key={version}
                  revision={rev}
                  version={version}
                  prepare={() => buildingFile(record.model, rev, version, report)}
                />
              )}
            </div>
          ) : (
            editable && (
              <Btn
                className="primary"
                disabled={
                  busy ||
                  !author.trim() ||
                  !source.trim() ||
                  !Object.values(rates).some((v) => v != null)
                }
                onClick={() => run(report ? 'save' : 'preview')}
              >
                {report ? 'Save estimate E' + (record.versions.length + 1) : 'Preview estimate'}
              </Btn>
            )
          )}
        </>
      )}
    </details>
  )
}
