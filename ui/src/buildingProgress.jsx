import { useEffect, useRef, useState } from 'react'
import { Btn } from './kit'
import { num } from './views'

function completion(row) {
  if (!row.finished) return row.due ? 'Due · incomplete record' : 'Open'
  if (!row.delay) return 'On date'
  return Math.abs(row.delay) + ' days ' + (row.delay > 0 ? 'late' : 'early')
}

function ProgressValues({ base, snapshot, request }) {
  const [versions, list] = useState([])
  const [record, show] = useState()
  const [busy, work] = useState(false)
  const [error, fail] = useState('')
  const money = (v) => v.toLocaleString('en-NZ', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  async function load(version) {
    work(true)
    fail('')
    show(null)
    try {
      if (!version) {
        const data = await request(base.replace(/\/programme$/, '/estimate'))
        list(data.versions)
        version = data.versions.at(-1)?.seq
      }
      if (version) show(await request(snapshot + 'E' + version + '.json'))
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  return (
    <details
      onToggle={(e) => {
        if (e.currentTarget.open && !busy) load()
      }}
    >
      <summary>Planned and reported value</summary>
      {error && (
        <p role="alert" className="notice">
          {error}
        </p>
      )}
      {busy && <p role="status">Checking the estimate…</p>}
      {!busy && !error && !versions.length && (
        <p>Save an estimate under Quantity survey and rates for this revision first.</p>
      )}
      {!!versions.length && (
        <label>
          Value work using
          <select
            className="fam-input"
            disabled={busy}
            value={record?.estimate || ''}
            onChange={(e) => load(e.target.value)}
          >
            <option value="" disabled>
              Select an estimate
            </option>
            {versions.map((v) => (
              <option key={v.seq} value={v.seq}>
                E{v.seq} · {v.author} · NZD {money(v.subtotal)}
              </option>
            ))}
          </select>
        </label>
      )}
      {record && (
        <>
          <p>
            R{record.rev} · P{record.programme} · E{record.estimate} · Log {record.through} ·{' '}
            {record.day}
          </p>
          <p>
            {record.source} · {record.warning}
          </p>
          <div className="table">
            <table>
              <thead>
                <tr>
                  <th>Activity</th>
                  <th>Unpriced parts</th>
                  <th>Priced</th>
                  <th>Planned</th>
                  <th>Reported</th>
                  <th>Unreported</th>
                  <th>Due without record</th>
                </tr>
              </thead>
              <tbody>
                {[{ ...record.totals, id: 'Total' }, ...record.rows].map((r) => (
                  <tr key={r.id}>
                    <td>{r.id}</td>
                    <td>{r.unpriced}</td>
                    {['priced', 'planned', 'reported', 'unreported', 'overdue'].map((field) => (
                      <td key={field}>
                        {r.unpriced === r.count
                          ? field === 'priced'
                            ? 'Unpriced'
                            : '—'
                          : money(r[field])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p>
            Planned NZD {money(record.totals.planned)} · Reported NZD {money(record.totals.reported)} ·{' '}
            {record.totals.unpriced} unpriced products
          </p>
          <a href={'/api/' + snapshot + 'E' + record.estimate + '.csv'} download>
            Progress values CSV
          </a>
        </>
      )}
    </details>
  )
}

export function BuildingProgress({ base, plan, editable, request, replay, close }) {
  const [day, setDay] = useState(plan.end),
    [report, show] = useState()
  const [task, select] = useState(plan.tasks[0].id),
    [parts, check] = useState([])
  const [author, sign] = useState(''),
    [source, note] = useState(''),
    [clear, correct] = useState(false)
  const [busy, work] = useState(false),
    [error, fail] = useState('')
  const [view, setView] = useState('')
  const panel = useRef()
  const path = base + '/' + plan.version + '/progress/'
  const current = report?.rows.find((t) => t.id === task)
  const active = report?.as_of === day
  const snapshot = path + day + '/' + report?.history.length + '/'
  const download = '/api/' + snapshot
  const products = report?.rows.flatMap((t) => t.parts)
  function filter(mode) {
    setView(mode)
    const visible = report.rows.flatMap((t) =>
      t.parts
        .filter((p) =>
          mode === 'planned' ? t.due : mode === 'reported' ? p.reported : t.due && !p.reported,
        )
        .map((p) => p.id),
    )
    replay(mode ? new Set(visible) : null)
    panel.current.closest('.buildingView').querySelector('.bimCanvas').scrollIntoView({ block: 'start' })
  }
  async function load(save) {
    work(true)
    fail('')
    setView('')
    replay(null)
    try {
      const data = save
        ? {
            seq: report.history.length,
            author: author.trim(),
            source: source.trim(),
            parts,
            completed: clear ? null : day,
          }
        : undefined
      show(await request(path + day, data))
      check([])
      note('')
      correct(false)
    } catch (e) {
      fail(e.message)
      panel.current?.scrollIntoView({ block: 'start' })
    } finally {
      work(false)
    }
  }
  useEffect(() => {
    load(false)
  }, [])
  return (
    <div ref={panel}>
      <div className="row wrap">
        <strong>
          Site progress · R{plan.rev} P{plan.version}
        </strong>
        <Btn disabled={busy} onClick={close}>
          Back to planned sequence
        </Btn>
      </div>
      <fieldset disabled={busy}>
        <label>
          Report date
          <input
            className="fam-input"
            type="date"
            min="1900-01-01"
            max="2300-12-31"
            value={day}
            onChange={(e) => {
              setDay(e.target.value)
              setView('')
              replay(null)
              check([])
            }}
          />
        </label>
        <Btn disabled={!day || busy} onClick={() => load(false)}>
          Load progress
        </Btn>
        {busy && <p role="status">Checking records…</p>}
        {error && (
          <p role="alert" className="notice">
            {error}
          </p>
        )}
        {active && (
          <>
            <p>
              {report.rows.filter((t) => t.finished).length} of {report.rows.length} activities reported
              complete · {report.rows.filter((t) => t.due).length} planned by {day}
            </p>
            <div className="row wrap">
              {Object.entries({
                planned: 'Planned parts',
                reported: 'Reported parts',
                missing: 'Due without record',
                '': 'Full model',
              }).map(([key, title]) => (
                <Btn key={key} aria-pressed={key === view} onClick={() => filter(key)}>
                  {title}
                </Btn>
              ))}
            </div>
            <p>{report.warning}</p>
            <div className="table">
              <table>
                <thead>
                  <tr>
                    {['Activity', 'Due', 'Planned', 'Reported', 'Unit', 'Finish'].map((h) => (
                      <th key={h}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {report.rows.map((t) => (
                    <tr key={t.id}>
                      <td>
                        <Btn
                          className="text"
                          aria-pressed={task === t.id}
                          onClick={() => {
                            select(t.id)
                            check([])
                          }}
                        >
                          {t.level} · {t.title}
                        </Btn>
                      </td>
                      <td>{t.end}</td>
                      <td>{num(t.planned)}</td>
                      <td>{num(t.reported)}</td>
                      <td>{t.metric.split('_').at(-1)}</td>
                      <td>{completion(t)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="row wrap">
              <a href={download + 'progress.csv'} download>
                Progress CSV
              </a>
              {products.some((p) => p.reported) && (
                <a href={download + 'reported.xlsx'} download>
                  Quantities · Reported complete
                </a>
              )}
              {products.some((p) => !p.reported) && (
                <a href={download + 'unreported.xlsx'} download>
                  Quantities · Without completion record
                </a>
              )}
            </div>
            <p>
              Log {report.history.length} · Each workbook covers part of the full takeoff. Keep them
              separate from the original estimate. Unreported quantities include future work.
            </p>
            <ProgressValues key={snapshot} {...{ base, snapshot, request }} />
            <h3>
              {current.level} · {current.title}
            </h3>
            {editable && (
              <p>
                Select the products to record. Use the report date as the actual completion date. Results
                apply to all programmes for this revision.
              </p>
            )}
            <div className="row wrap">
              {current.parts.map((p) => (
                <Btn
                  key={p.id}
                  disabled={!editable || busy}
                  aria-pressed={parts.includes(p.id)}
                  onClick={() =>
                    check(parts.includes(p.id) ? parts.filter((k) => k !== p.id) : [...parts, p.id])
                  }
                >
                  {p.id} · {p.completed || 'No record'}
                </Btn>
              ))}
            </div>
            {editable && (
              <>
                <label>
                  Record action
                  <select
                    className="fam-input"
                    value={clear ? 'clear' : 'set'}
                    onChange={(e) => correct(e.target.value === 'clear')}
                  >
                    <option value="set">Set completion to {day}</option>
                    <option value="clear">Withdraw completion</option>
                  </select>
                </label>
                <label>
                  Reported by
                  <input
                    className="fam-input"
                    value={author}
                    maxLength={80}
                    onChange={(e) => sign(e.target.value)}
                  />
                </label>
                <label>
                  Evidence or correction reason
                  <input
                    className="fam-input"
                    value={source}
                    maxLength={500}
                    onChange={(e) => note(e.target.value)}
                  />
                </label>
                <Btn
                  disabled={
                    busy || !parts.length || parts.length > 200 || !author.trim() || !source.trim()
                  }
                  className="primary"
                  onClick={() => load(true)}
                >
                  {clear ? 'Withdraw completion' : 'Record completion'} · {parts.length} selected
                </Btn>
              </>
            )}
            <details>
              <summary>Record history · {report.history.length}</summary>
              {report.history
                .slice()
                .reverse()
                .map((e) => (
                  <p key={e.seq}>
                    #{e.seq} · {e.author} · {new Date(e.created).toLocaleString()}
                    <br />
                    {e.parts.join(', ')} · {e.completed || 'Withdrawn'} · {e.source}
                  </p>
                ))}
            </details>
          </>
        )}
      </fieldset>
    </div>
  )
}
