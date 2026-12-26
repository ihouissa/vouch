import { useState } from 'react'
import { Btn } from './kit'
import { num } from './views'

function LoadResults({ report, choose }) {
  const { factors, gravity } = report.inputs
  const columns = ['weight', 'extra', 'dead', 'imposed', 'combined']
  return (
    <>
      <p>
        {num(report.totals.mass)} kg at {gravity} m/s². Dead load includes self-weight and extra
        permanent loads. Combined load uses {factors.dead} × dead + {factors.imposed} × imposed.
      </p>
      <div className="table">
        <table>
          <thead>
            <tr>
              <th>Level</th>
              <th>Self-weight (kN)</th>
              <th>Extra (kN)</th>
              <th>Dead (kN)</th>
              <th>Imposed (kN)</th>
              <th>Combined (kN)</th>
            </tr>
          </thead>
          <tbody>
            {[...report.rows, { ...report.totals, id: 'Total' }].map((r) => (
              <tr key={r.id}>
                <td>{r.id}</td>
                {columns.map((k) => (
                  <td key={k}>{num(r[k])}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {report.rows.map((row) => (
        <details key={row.id}>
          <summary>{row.id} · Inspect product loads</summary>
          <div className="table">
            <table>
              <thead>
                <tr>
                  <th>Product</th>
                  <th>Material</th>
                  <th>Volume (m³)</th>
                  <th>Loaded area (m²)</th>
                  <th>Mass (kg)</th>
                  <th>Combined (kN)</th>
                </tr>
              </thead>
              <tbody>
                {row.parts.map((p) => (
                  <tr key={p.id}>
                    <td>
                      <Btn className="text" onClick={() => choose(p.id)}>
                        {p.id}
                      </Btn>
                    </td>
                    <td>{p.material}</td>
                    <td>{num(p.volume)}</td>
                    <td>{num(p.surface)}</td>
                    <td>{num(p.mass)}</td>
                    <td>{num(p.combined)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      ))}
    </>
  )
}

function blank(data) {
  return {
    model: data.model,
    gravity: 9.80665,
    factors: { dead: 1, imposed: 1 },
    densities: Object.fromEntries(data.materials.map((key) => [key, ''])),
    pressures: Object.fromEntries(data.surfaces.map((key) => [key, { extra: '', imposed: '' }])),
    author: '',
    source: '',
    exclusive: false,
  }
}

export function BuildingLoads({ rev, editable, request, path, choose }) {
  const [record, show] = useState()
  const [fields, set] = useState()
  const [report, display] = useState()
  const [version, select] = useState(0)
  const [busy, work] = useState(false)
  const [error, fail] = useState('')
  const base = path + '/' + rev + '/gravity'
  function change(patch) {
    set({ ...fields, ...patch })
    display(null)
    select(0)
    fail('')
  }
  async function run(action, id) {
    work(true)
    fail('')
    try {
      if (action === 'read') {
        const saved = await request(base + '/' + id)
        display(saved.report)
        set(saved.report.inputs)
        select(saved.seq)
        return
      }
      const job =
        action === 'load'
          ? undefined
          : {
              ...fields,
              author: fields.author.trim(),
              source: fields.source.trim(),
              seq: record.studies.length,
              checksum: action === 'save' ? report.checksum : null,
            }
      const data = await request(base, job)
      const result = data.preview || data.latest
      show(data)
      set(result?.inputs || blank(data))
      display(result)
      select(data.preview ? 0 : data.studies.length)
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  function numeric(name, value, write) {
    return (
      <label>
        {name}
        <input
          className="fam-input"
          type="number"
          min="0"
          step="any"
          value={value}
          onChange={(e) => write(e.target.value === '' ? '' : Number(e.target.value))}
        />
      </label>
    )
  }
  return (
    <details
      onToggle={(e) => {
        if (e.currentTarget === e.target && e.currentTarget.open && !record && !busy) run('load')
      }}
    >
      <summary>Gravity loads · R{rev}</summary>
      {error && (
        <p role="alert" className="notice">
          {error}{' '}
          <Btn disabled={busy} onClick={() => run('load')}>
            Reload studies
          </Btn>
        </p>
      )}
      {busy && <p role="status">Checking loads…</p>}
      {record && (
        <>
          <p>{record.warning}</p>
          {record.studies.length > 0 && (
            <label>
              Gravity study
              <select
                className="fam-input"
                disabled={busy}
                value={version}
                onChange={(e) => run('read', Number(e.target.value))}
              >
                <option value={0} disabled>
                  Unsaved study
                </option>
                {record.studies.map((s) => (
                  <option key={s.seq} value={s.seq}>
                    G{s.seq} · {s.author} · {num(s.combined)} kN
                  </option>
                ))}
              </select>
            </label>
          )}
          {editable || report ? (
            <fieldset className="rateEditor" disabled={!editable || busy}>
              <h3>Material density</h3>
              <div className="rateGrid">
                {record.materials.map((m) => (
                  <div key={m}>
                    {numeric(m + ' (kg/m³)', fields.densities[m], (v) =>
                      change({ densities: { ...fields.densities, [m]: v } }),
                    )}
                  </div>
                ))}
              </div>
              <h3>Uniform loads</h3>
              <p>Use zero for no extra load. Extra permanent load excludes all modelled self-weight.</p>
              {record.surfaces.map((k) => (
                <div className="rateGrid" key={k}>
                  {['extra', 'imposed'].map((field) => (
                    <div key={field}>
                      {numeric(k + ' ' + field + ' (kPa)', fields.pressures[k][field], (v) =>
                        change({
                          pressures: {
                            ...fields.pressures,
                            [k]: { ...fields.pressures[k], [field]: v },
                          },
                        }),
                      )}
                    </div>
                  ))}
                </div>
              ))}
              <h3>Combination</h3>
              <div className="rateGrid">
                {numeric('Gravity (m/s²)', fields.gravity, (v) => change({ gravity: v }))}
                {numeric('Dead factor', fields.factors.dead, (v) =>
                  change({ factors: { ...fields.factors, dead: v } }),
                )}
                {numeric('Imposed factor', fields.factors.imposed, (v) =>
                  change({ factors: { ...fields.factors, imposed: v } }),
                )}
              </div>
              <label>
                Reviewer
                <input
                  className="fam-input"
                  value={fields.author}
                  maxLength={80}
                  onChange={(e) => change({ author: e.target.value })}
                />
              </label>
              <label>
                Source of loads, densities and factors
                <input
                  className="fam-input"
                  value={fields.source}
                  maxLength={500}
                  onChange={(e) => change({ source: e.target.value })}
                />
              </label>
              <label className="row">
                <input
                  className="fam-check"
                  type="checkbox"
                  checked={fields.exclusive}
                  onChange={(e) => change({ exclusive: e.target.checked })}
                />
                I excluded modelled self-weight from the entered loads
              </label>
              {editable && !version && (
                <Btn
                  disabled={!fields.exclusive || !fields.author.trim() || !fields.source.trim()}
                  onClick={() => run('preview')}
                >
                  Preview loads
                </Btn>
              )}
            </fieldset>
          ) : (
            <p>No studies saved on this revision.</p>
          )}
          {report && (
            <>
              <LoadResults {...{ report, choose }} />
              {version ? (
                <div className="row wrap">
                  {['pdf', 'docx'].map((ext) => (
                    <a download key={ext} href={'/api/' + base + '/' + version + '.' + ext}>
                      G{version} draft {ext.toUpperCase()}
                    </a>
                  ))}
                  <a download href={'/api/' + base + '/' + version + '.csv'}>
                    G{version} product loads CSV
                  </a>
                  <a download href={'/api/' + base + '/' + version + '.json'}>
                    G{version} full record
                  </a>
                </div>
              ) : (
                editable && (
                  <Btn className="primary" disabled={busy} onClick={() => run('save')}>
                    Save gravity study G{record.studies.length + 1}
                  </Btn>
                )
              )}
            </>
          )}
        </>
      )}
    </details>
  )
}
