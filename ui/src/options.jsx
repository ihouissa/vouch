import { useState } from 'react'
import { Download, Play } from 'lucide-react'
import { Btn } from './kit'
import { date, money, num, title } from './views'

const letters = ['A', 'B', 'C']
export function OptionsForm({ study: s, run, busy, runs, labels }) {
  const [edits, edit] = useState(['', '']),
    [source, name] = useState('')
  const [links, connect] = useState({}),
    [confirmed, confirm] = useState(false)
  const checks = Object.values(links).filter(Boolean)
  const trials = runs.filter(
    (r) => r.rev === s.rev && ['footings', 'pressure', 'earthworks'].includes(r.kind),
  )
  function change(items) {
    edit(items)
    confirm(false)
  }
  return (
    <>
      <p>Each instruction starts from R{s.rev}. Use one to three alternatives.</p>
      <label>
        Comparison name
        <input
          className="fam-input"
          disabled={busy}
          maxLength={120}
          value={source}
          onChange={(e) => name(e.target.value)}
        />
      </label>
      {edits.map((v, i) => (
        <label key={i}>
          Option {letters[i]}
          <textarea
            className="fam-input"
            rows={3}
            disabled={busy}
            maxLength={1000}
            value={v}
            placeholder={
              ['Add another bay', 'Raise pitch by 5 degrees', 'Increase pad width by 200 mm'][i]
            }
            onChange={(e) => change(edits.map((x, j) => (i === j ? e.target.value : x)))}
          />
        </label>
      ))}
      <div className="row wrap">
        {edits.length < 3 && (
          <Btn disabled={busy} onClick={() => change([...edits, ''])}>
            Add option
          </Btn>
        )}
        {edits.length > 1 && (
          <Btn disabled={busy} onClick={() => change(edits.slice(0, -1))}>
            Remove last
          </Btn>
        )}
      </div>
      <section>
        <h3>Optional checks</h3>
        {!trials.length && <p>Run a pressure, pad or survey study on R{s.rev} to include it here.</p>}
        {[...new Set(trials.map((t) => t.kind))].map((kind) => (
          <label key={kind}>
            {labels[kind]}
            <select
              className="fam-input"
              disabled={busy}
              value={links[kind] || ''}
              onChange={(e) => {
                connect({ ...links, [kind]: e.target.value })
                confirm(false)
              }}
            >
              <option value="">Exclude</option>
              {trials
                .filter((t) => t.kind === kind)
                .map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.source} · {r.created} UTC
                  </option>
                ))}
            </select>
          </label>
        ))}
        {!!checks.length && (
          <label className="confirmOption">
            <input
              className="fam-check"
              type="checkbox"
              disabled={busy}
              checked={confirmed}
              onChange={(e) => confirm(e.target.checked)}
            />
            I reviewed these inputs for every alternative.
          </label>
        )}
      </section>
      <Btn
        className="primary"
        icon={Play}
        disabled={
          busy || !source.trim() || edits.some((s) => !s.trim()) || (!!checks.length && !confirmed)
        }
        onClick={() =>
          run(null, async () => ({
            kind: 'options',
            source,
            inputs: { edits: edits.map((t) => t.trim().replace(/\s+/g, ' ')), checks, confirmed },
            checksum: s.checksum,
          }))
        }
      >
        {busy ? 'Calculating…' : 'Compare options'}
      </Btn>
    </>
  )
}

function format(row, v) {
  if (v == null) return 'Unavailable'
  if (row.key === 'finish') return date(v)
  if (['total', 'delta', 'cost'].includes(row.key)) return money(v)
  return num(v)
}

export function OptionsResults({ record: r, base, current, preview, busy }) {
  const [active, select] = useState(1)
  const [detail, expand] = useState(false)
  const item = r.cases[active]
  const path = base + '/' + r.id + '/'
  return (
    <div className="results options">
      <div className="row wrap">
        <h2>
          {r.source} · R{r.rev}
        </h2>
        <a download href={path + 'review.zip'}>
          <Download />
          Workbook and files
        </a>
      </div>
      <p>{r.scope}</p>
      {Object.entries(r.checks).map(([kind, source]) => (
        <small key={kind}>
          {title(kind)} · {source}
        </small>
      ))}
      {r.rev !== current && (
        <div className="notice">The current model is R{current}. This comparison is read only.</div>
      )}
      <section>
        {r.cases.slice(1).map((c, i) => (
          <Btn
            key={c.name}
            className="source"
            aria-pressed={active === i + 1}
            onClick={() => select(i + 1)}
          >
            <span>
              {c.name} · {c.edit}
            </span>
          </Btn>
        ))}
      </section>
      <div className="table">
        <table>
          <thead>
            <tr>
              <th>Measure</th>
              {r.cases.map((c, i) => (
                <th key={c.name} aria-selected={i === active}>
                  {c.name}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {r.rows
              .filter((row) => detail || !['quantity', 'cost'].includes(row.key))
              .map((row) => (
                <tr key={row.label}>
                  <td>{row.label}</td>
                  {row.values.map((v, i) => (
                    <td
                      key={i}
                      aria-selected={i === active}
                      className={row.key === 'limit_pct' && v > 100 ? 'overLimit' : ''}
                    >
                      {format(row, v)}
                    </td>
                  ))}
                </tr>
              ))}
          </tbody>
        </table>
      </div>
      <div className="row wrap">
        <Btn className="text" onClick={() => expand(!detail)}>
          {detail ? 'Hide' : 'Show'} line items
        </Btn>
        {active > 0 && r.rev === current && (
          <Btn
            className="primary"
            disabled={busy}
            onClick={() => preview('edit', item.edit, item.checksum)}
          >
            Preview option {item.name}
          </Btn>
        )}
      </div>
      <p>
        Preview opens the full change for review. The model stays at its current revision until you save.
      </p>
      <div className="row wrap">
        <strong>Plan · {item.name}</strong>
        <select
          className="fam-input"
          aria-label="Option plan"
          value={active}
          onChange={(e) => select(Number(e.target.value))}
        >
          {r.cases.map((c, i) => (
            <option key={i} value={i}>
              {c.name}
            </option>
          ))}
        </select>
      </div>
      <div className="calcImage">
        <img alt={'Plan for ' + item.name} src={path + item.name.toLowerCase() + '.svg'} />
      </div>
      <details>
        <summary>Critical activities and limits</summary>
        <p>{item.critical.join(', ')}</p>
        {item.warnings.map((w, i) => (
          <p key={i}>{w}</p>
        ))}
      </details>
    </div>
  )
}
