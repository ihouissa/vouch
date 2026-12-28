import { useEffect, useState } from 'react'
import { Download } from 'lucide-react'
import { Btn } from './kit'
import { tabKey } from './projectChat'
import { decimal, editCell, keepDraft, readDraft, withEdits } from './rateDraft'
import { Pair, money, title } from './views'

const fields = {
  material: 'Material per unit (NZD)',
  waste: 'Waste fraction',
  labour_h: 'Labour hours per unit',
  labour_rate: 'Labour rate per hour (NZD)',
  plant_h: 'Plant hours per unit',
  plant_rate: 'Plant rate per hour (NZD)',
}
const headers = ['metric', 'unit', ...Object.keys(fields)]
const storage = () => sessionStorage
const draftKey = (project) => tabKey('rates', project)
export const forgetRates = (project) => keepDraft(storage, draftKey(project), {})

export function RateEditor({ study: s, preview, busy }) {
  const [mode, choose] = useState('edit'),
    [draft] = useState(() => readDraft(storage, draftKey(s.id), s.library)),
    [edits, update] = useState(draft.edits),
    [file, upload] = useState('')
  const [metric, select] = useState(Object.keys(draft.edits)[0] || s.bill.rows[0].metric),
    [source, cite] = useState(draft.source),
    [error, fail] = useState('')
  const rates = withEdits(s.library, edits)
  const row = rates[metric]
  const changed = Object.keys(edits)
  const restored = Object.keys(draft.edits).length > 0
  useEffect(() => keepDraft(storage, draftKey(s.id), edits, source), [s.id, edits, source])
  const csv = () =>
    [
      headers.join(','),
      ...Object.entries(rates).map(([metric, values]) =>
        [metric, values.unit, ...Object.keys(fields).map((k) => decimal(values[k]))].join(','),
      ),
    ].join('\n')
  return (
    <div className="rateEditor">
      <p>
        All values are in NZD. Changes apply to this project after review. The quantity workbook stays
        unpriced.
      </p>
      <div className="row wrap">
        <Btn aria-pressed={mode === 'edit'} disabled={busy} onClick={() => choose('edit')}>
          Edit rates
        </Btn>
        <Btn aria-pressed={mode === 'file'} disabled={busy} onClick={() => choose('file')}>
          Import CSV
        </Btn>
        {s.customRates && (
          <Btn aria-pressed={mode === 'reset'} disabled={busy} onClick={() => choose('reset')}>
            Reset
          </Btn>
        )}
      </div>
      {mode === 'edit' && (
        <>
          <label>
            Measure
            <select
              className="fam-input"
              disabled={busy}
              value={metric}
              onChange={(e) => select(e.target.value)}
            >
              {Object.keys(rates).map((k) => (
                <option key={k} value={k}>
                  {changed.includes(k) ? '• ' : ''}
                  {s.bill.rows.find((r) => r.metric === k)?.label || title(k)} · {rates[k].unit}
                </option>
              ))}
            </select>
          </label>
          <div className="rateGrid">
            {Object.entries(fields).map(([k, label]) => (
              <label key={k}>
                {label}
                <input
                  className="fam-input"
                  disabled={busy}
                  type="number"
                  min="0"
                  step="any"
                  value={decimal(row[k])}
                  onChange={(e) => update(editCell(s.library, edits, metric, k, e.target.value))}
                />
              </label>
            ))}
          </div>
          <p>Use 0.05 for 5% waste. Supply both hours and hourly cost or leave both blank.</p>
          <small>
            {changed.length} of {Object.keys(rates).length} measures edited. Other measures keep their
            current rates.{restored && changed.length > 0 && ' Your unsaved edits are back.'}
          </small>
          {changed.length > 0 && (
            <div className="row">
              <Btn
                className="text"
                disabled={busy}
                onClick={() => {
                  update({})
                  cite('')
                }}
              >
                Clear edits
              </Btn>
            </div>
          )}
        </>
      )}
      {mode === 'file' && (
        <>
          <a download href={'/api/' + s.id + '/' + s.rev + '/rates.csv'}>
            <Download />
            Download current rates and CSV template
          </a>
          <p>Keep all measures, units and headers. Waste is a fraction. Use decimal values only.</p>
          <label>
            Rate CSV
            <input
              type="file"
              accept=".csv"
              disabled={busy}
              onChange={async (e) => {
                const f = e.target.files[0]
                upload('')
                fail('')
                if (!f) return
                if (f.size > 16000) return fail('Select a CSV up to 16 KB.')
                try {
                  upload(await f.text())
                  cite(f.name.slice(0, 125))
                } catch {
                  fail('Unable to read the CSV.')
                }
              }}
            />
          </label>
          {error && <div role="alert">{error}</div>}
        </>
      )}
      {mode === 'reset' ? (
        <p>Preview the original sample rates. You can restore the previous revision later.</p>
      ) : (
        <label>
          Rate source
          <input
            className="fam-input"
            maxLength={125}
            disabled={busy}
            value={source}
            onChange={(e) => cite(e.target.value)}
          />
        </label>
      )}
      <Btn
        className="primary"
        disabled={
          busy || (mode !== 'reset' && (!source.trim() || (mode === 'edit' ? !changed.length : !file)))
        }
        onClick={() =>
          preview(
            'rates',
            mode === 'reset' ? null : { basis: source, csv: mode === 'file' ? file : csv() },
          )
        }
      >
        Preview rate changes
      </Btn>
    </div>
  )
}

export function RateDelta({ before, after }) {
  const changes = Object.keys(after.library).filter(
    (k) => JSON.stringify(before.library[k]) !== JSON.stringify(after.library[k]),
  )
  return (
    <section>
      <h3>Rate changes</h3>
      <p>
        {before.bill.basis} → {after.bill.basis}
      </p>
      {changes.map((key) => {
        const old = before.bill.rows.find((r) => r.metric === key)
        const next = after.bill.rows.find((r) => r.metric === key)
        return (
          <details key={key}>
            <summary>
              {next?.label || title(key)} ·{' '}
              {old && next ? money(old.rate) + ' → ' + money(next.rate) : 'Outside shared scope'}
            </summary>
            {Object.entries(fields)
              .filter(([k]) => before.library[key][k] !== after.library[key][k])
              .map(([k, label]) => (
                <Pair key={k} label={label}>
                  {before.library[key][k] ?? '—'} → {after.library[key][k] ?? '—'}
                </Pair>
              ))}
          </details>
        )
      })}
    </section>
  )
}
