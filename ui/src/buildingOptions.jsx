import { useState, useEffect } from 'react'
import { Btn } from './kit'
import { num } from './views'

function MassReview({ record, request, path }) {
  const [scope, choose] = useState('roof'),
    [values, set] = useState(new Map()),
    [basis, write] = useState('')
  const [result, show] = useState(),
    [busy, work] = useState(false),
    [error, fail] = useState('')
  const materials = [
    ...new Set(
      record.options.flatMap((o) => o.components.filter((c) => c.kind === scope).map((c) => c.material)),
    ),
  ]
  async function compare() {
    work(true)
    fail('')
    show(null)
    try {
      show(
        await request(path + '/mass', {
          rev: record.rev,
          checksum: record.checksum,
          scope,
          basis: basis.trim(),
          densities: Object.fromEntries(materials.map((m) => [m, Number(values.get(m))])),
        }),
      )
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  return (
    <>
      <fieldset disabled={busy} className="rateEditor">
        <h3>Material mass</h3>
        <p>
          Select one part of the design. Enter the density of each material for this study. Use the same
          basis for every option.
        </p>
        <label>
          Compare
          <select
            className="fam-input"
            value={scope}
            onChange={(e) => {
              choose(e.target.value)
              show(null)
              fail('')
            }}
          >
            {['roof', 'slab', 'wall', 'ceiling', 'partition', 'stair', 'ramp'].map((k) => (
              <option key={k}>{k}</option>
            ))}
          </select>
        </label>
        {!materials.length ? (
          <p>No {scope} material in these options.</p>
        ) : (
          <>
            <div className="rateGrid">
              {materials.map((m) => (
                <label key={m}>
                  {m} (kg/m³)
                  <input
                    className="fam-input"
                    type="number"
                    min="0.001"
                    step="any"
                    value={values.get(m) ?? ''}
                    onChange={(e) => {
                      set(new Map(values).set(m, e.target.value))
                      show(null)
                    }}
                  />
                </label>
              ))}
            </div>
            <label>
              Density source or assumption
              <input
                className="fam-input"
                value={basis}
                maxLength={180}
                onChange={(e) => {
                  write(e.target.value)
                  show(null)
                }}
              />
            </label>
            <Btn
              disabled={!basis.trim() || !materials.every((m) => Number(values.get(m)) > 0)}
              className="text"
              onClick={compare}
            >
              Compare mass
            </Btn>
          </>
        )}
      </fieldset>
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
      {result && (
        <>
          <div className="table">
            <table>
              <thead>
                <tr>
                  <th>Option</th>
                  <th>Volume (m³)</th>
                  <th>Mass (kg)</th>
                  <th>Change (kg)</th>
                </tr>
              </thead>
              <tbody>
                {result.rows.map((r) => (
                  <tr key={r.name}>
                    <td>{r.name}</td>
                    <td>{num(r.volume)}</td>
                    <td>{num(r.mass)}</td>
                    <td>{num(r.change)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p>
            Uniform density × model volume. Zero means this option has no part in the selected scope.
            Check strength, connections, other materials and loads separately.
          </p>
          <a
            download={'Vouch-R' + record.rev + '-' + scope + '-mass.csv'}
            href={'data:text/csv;charset=utf-8,' + encodeURIComponent(result.csv)}
          >
            Download mass calculation
          </a>
        </>
      )}
    </>
  )
}

function OptionComparison({ record, request, path }) {
  const base = path + '/' + record.rev
  const [model, select] = useState(record.options[1].model_hash)
  const [estimates, list] = useState([])
  const [plans, count] = useState(0)
  const [price, setPrice] = useState(0)
  const [programme, setPlan] = useState(0)
  const [result, show] = useState()
  const [busy, work] = useState(false)
  const [error, fail] = useState('')
  const comparison = base + '/options/' + model + '/E' + price + '/P' + programme
  const money = (n) =>
    n == null ? '—' : n.toLocaleString('en-NZ', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  async function run(load) {
    show(null)
    fail('')
    work(true)
    try {
      if (!load) {
        show(await request(comparison))
        return
      }
      const [cost, plan] = await Promise.all([request(base + '/estimate'), request(base + '/programme')])
      list(cost.versions)
      count(plan.version)
      setPrice(cost.versions.length)
      setPlan(plan.version)
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  const costs = result?.prices
  return (
    <details
      onToggle={(e) => {
        if (e.currentTarget.open && !busy) run(true)
      }}
    >
      <summary>Compare cost and finish date</summary>
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
      {busy && <p role="status">Checking estimates and programmes…</p>}
      {(!plans || !estimates.length) && !busy && (
        <p>Save a programme and an estimate on R{record.rev}. Reopen this panel to load them.</p>
      )}
      {!!plans && !!estimates.length && (
        <fieldset className="rateEditor" disabled={busy} onChange={() => show(null)}>
          <label>
            Compare baseline with
            <select className="fam-input" value={model} onChange={(e) => select(e.target.value)}>
              {record.options.slice(1).map((o) => (
                <option key={o.model_hash} value={o.model_hash}>
                  {o.name}
                </option>
              ))}
            </select>
          </label>
          <div className="rateGrid">
            <label>
              Use rates from
              <select className="fam-input" value={price} onChange={(e) => setPrice(e.target.value)}>
                {estimates.map((v) => (
                  <option key={v.seq} value={v.seq}>
                    E{v.seq} · {v.author} · {v.missing} unpriced
                  </option>
                ))}
              </select>
            </label>
            <label>
              Use programme
              <select className="fam-input" value={programme} onChange={(e) => setPlan(e.target.value)}>
                {Array.from({ length: plans }, (_, i) => (
                  <option key={i} value={i + 1}>
                    P{i + 1}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <Btn onClick={() => run(false)}>Calculate comparison</Btn>
        </fieldset>
      )}
      {result && (
        <>
          <p>{result.warning}</p>
          <p>
            E{result.estimate} · {result.price_source}
            <br />P{result.programme} · {result.calendar_source}
          </p>
          <div className="table">
            <table>
              <thead>
                <tr>
                  <th>Design</th>
                  <th>Finish</th>
                  <th>Activities</th>
                  <th>Unpriced lines</th>
                  <th>Priced NZD</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>Baseline</td>
                  <td>{result.baseline.end}</td>
                  <td>{result.baseline.activities}</td>
                  <td>{costs.missing.length}</td>
                  <td>{money(costs.baseline)}</td>
                </tr>
                <tr>
                  <td>{result.name}</td>
                  <td>{result.option.end}</td>
                  <td>{result.option.activities}</td>
                  <td>{costs.excluded.length}</td>
                  <td>{money(costs.alternative)}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <p>
            {result.days === 0
              ? 'Same finish date'
              : Math.abs(result.days) +
                ' calendar ' +
                (Math.abs(result.days) === 1 ? 'day' : 'days') +
                (result.days > 0 ? ' later' : ' earlier')}{' '}
            · Matched change NZD {money(costs.matched_change)}
          </p>
          {costs.change == null ? (
            <p className="notice">
              Incomplete pricing. Check all unpriced, new and changed items before comparing totals.
            </p>
          ) : (
            <strong>Total change NZD {money(costs.change)}</strong>
          )}
          <p>
            Critical activities for {result.name} · {result.option.critical.join(', ')}
          </p>
          <div className="table">
            <table>
              <thead>
                <tr>
                  <th>Code</th>
                  <th>Review</th>
                  <th>Unit</th>
                  <th>Baseline</th>
                  <th>Option</th>
                  <th>Rate NZD</th>
                  <th>Change NZD</th>
                </tr>
              </thead>
              <tbody>
                {costs.rows.map((r) => (
                  <tr key={r.code}>
                    <td>{r.code}</td>
                    <td>{r.status}</td>
                    <td>{r.unit}</td>
                    <td>{r.old_qty ?? '—'}</td>
                    <td>{r.new_qty ?? '—'}</td>
                    <td>{r.status === 'Matched' ? r.rate : '—'}</td>
                    <td>{money(r.change)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <a download href={'/api/' + comparison + '.zip'}>
            Download both programmes and cost comparison
          </a>
        </>
      )}
    </details>
  )
}

export function BuildingOptions({ result, head, request, path, open, busy, work }) {
  const rev = result.mesh ? head.rev : result.rev
  const [name, rename] = useState(''),
    [record, load] = useState(),
    [error, fail] = useState('')
  useEffect(() => {
    let active = true
    request(path + '/' + rev + '/options')
      .then((data) => {
        if (active) load(data)
      })
      .catch((e) => {
        if (active) fail(e.message)
      })
    return () => {
      active = false
    }
  }, [path, rev])
  const selected = record?.options.slice(1).find((o) => o.model_hash === result.model_hash)
  async function save() {
    work(true)
    fail('')
    try {
      load(
        await request(path + '/option', {
          name: name.trim(),
          rev,
          ...(result.change ? { change: result.change.request } : { floors: result.floors }),
          checksum: result.checksum,
        }),
      )
      rename('')
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  return (
    <details className="optionStudy">
      <summary>
        Design options · R{rev}
        {record ? ' · ' + (record.options.length - 1) + ' saved' : ''}
        {selected && ' · ' + selected.name}
      </summary>
      {rev !== head.rev ? (
        <p>Earlier baseline. Review the options against R{rev}.</p>
      ) : selected ? (
        <p>
          Previewing {selected.name}. Save R{head.rev + 1} to use this design, or load the current model
          to keep comparing.
        </p>
      ) : result.mesh ? (
        <div className="row wrap">
          <label>
            Option name{' '}
            <input
              className="fam-input"
              disabled={busy}
              maxLength={80}
              value={name}
              onChange={(e) => rename(e.target.value)}
            />
          </label>
          <Btn className="text" disabled={!record || busy || !name.trim()} onClick={save}>
            Keep as option
          </Btn>
        </div>
      ) : (
        <p>Edit the model and preview it. Keep the preview as an option to leave R{rev} unchanged.</p>
      )}
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
      {record?.options.length > 1 && (
        <>
          <div className="table">
            <table>
              <thead>
                <tr>
                  <th>Option</th>
                  <th>Slabs (m³)</th>
                  <th>Outer walls (m²)</th>
                  <th>Partitions (m²)</th>
                  <th>Roof (m²)</th>
                  <th>Ceilings (m²)</th>
                </tr>
              </thead>
              <tbody>
                {record.options.map((o, i) => (
                  <tr key={o.name}>
                    <td>
                      {i > 0 && rev === head.rev ? (
                        <Btn
                          disabled={busy}
                          aria-pressed={selected === o}
                          className="text"
                          onClick={() => open(o.name)}
                        >
                          Preview {o.name}
                        </Btn>
                      ) : (
                        o.name
                      )}
                    </td>
                    {['volume', 'wall_area', 'partition_area', 'roof', 'ceiling'].map((k) => (
                      <td key={k}>{num(o.totals[k] ?? 0)}</td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <OptionComparison key={'cost-' + record.checksum} {...{ request, record, path }} />
          <MassReview key={record.checksum} {...{ request, record, path }} />
        </>
      )}
    </details>
  )
}
