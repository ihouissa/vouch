import { useState } from 'react'
import { Download, Play } from 'lucide-react'
import { Btn } from './kit'
import { Pair, num } from './views'
import { StudyQuantities } from './schedule'

const barFields = {
  density: 'Density (kg/m³)',
  stock: 'Stock length',
  cover: 'Minimum cover',
  clear: 'Minimum clear gap',
}
const layerFields = {
  diameter: 'Diameter',
  spacing: 'Max spacing',
  depth: 'Face cover',
  edge: 'Both edges',
  end: 'Both ends',
}
const formFields = {
  thickness: 'Thickness',
  width: 'Max panel width',
  height: 'Max panel height',
  stock_width: 'Sheet width',
  stock_height: 'Sheet height',
  count: 'Sheets available',
  gap: 'Panel gap',
  margin: 'Sheet margin',
}
const layer = { axis: 'x', face: 'low', diameter: 12, spacing: 200, depth: 35, edge: 50, end: 40 }
const sampleBars = {
  material: 'Trial steel',
  density: 7850,
  cover: 30,
  clear: 5,
  stock: 12000,
  layers: [layer, { ...layer, axis: 'y', depth: 55 }],
}
const sides = ['x-', 'x+', 'y-', 'y+']
const sampleForms = {
  faces: sides,
  material: 'Trial plywood',
  thickness: 17,
  width: 2400,
  height: 1200,
  stock_width: 2500,
  stock_height: 1250,
  count: 20,
  gap: 5,
  margin: 8,
  turn: true,
}

function Numbers({ fields, values, update, busy }) {
  return (
    <div className="detailGrid">
      {Object.entries(fields).map(([key, label]) => (
        <label key={key}>
          {label}
          <input
            className="fam-input"
            type="number"
            min="0"
            step="any"
            disabled={busy}
            value={values[key] ?? ''}
            onChange={(e) => update({ [key]: e.target.value })}
          />
        </label>
      ))}
    </div>
  )
}
function numeric(fields, values) {
  return Object.fromEntries(
    Object.keys(fields).map((k) => [
      k,
      values[k] == null || values[k] === '' ? null : Number(values[k]),
    ]),
  )
}

export function DetailForm({ kind, study: s, busy, run, result, edit, initial }) {
  const bars = kind === 'rebar',
    fields = bars ? barFields : formFields
  const hosts = s.model.elements.filter((e) => ['slab', 'footing'].includes(e.type))
  const [data, set] = useState(
    initial?.host
      ? initial
      : {
          host: 'slab',
          ...(bars ? { layers: [{ axis: 'x', face: 'low' }] } : { faces: sides, turn: false }),
        },
  )
  const [source, cite] = useState('')
  const selected = hosts.find((e) => e.id === data.host)
  const update = (patch) => set({ ...data, ...patch })
  const replace = (i, patch) =>
    update({ layers: data.layers.map((row, index) => (index === i ? { ...row, ...patch } : row)) })
  function request() {
    const inputs = { ...data, ...numeric(fields, data), material: data.material.trim() }
    if (bars) inputs.layers = data.layers.map((row) => ({ ...row, ...numeric(layerFields, row) }))
    return { kind, inputs, checksum: s.checksum, source: source.trim() }
  }
  if (result)
    return (
      <>
        <p>{result.source}</p>
        <Pair label="Host">{result.host_id}</Pair>
        {result.rev !== s.rev && (
          <p className="notice">
            Saved at R{result.rev}. Check the host and supply a fresh source before applying these inputs
            to R{s.rev}.
          </p>
        )}
        <details>
          <summary>Saved assumptions</summary>
          <p>{result.inputs.material} · dimensions in mm</p>
          {Object.entries(fields).map(([k, label]) => (
            <Pair key={k} label={label}>
              {result.inputs[k]}
            </Pair>
          ))}
          {result.inputs.layers?.map((row, i) => (
            <div key={i}>
              <h3>
                Layer {i + 1} · {row.axis} · {row.face === 'low' ? 'bottom' : 'top'}
              </h3>
              {Object.entries(layerFields).map(([k, label]) => (
                <Pair key={k} label={label}>
                  {row[k]}
                </Pair>
              ))}
            </div>
          ))}
          {!bars && <p>Quarter turn {result.inputs.turn ? 'allowed' : 'disabled'}</p>}
        </details>
        <Btn className="text" disabled={busy} onClick={edit}>
          Edit inputs for R{s.rev}
        </Btn>
      </>
    )
  return (
    <>
      <label>
        Concrete element
        <select
          className="fam-input"
          disabled={busy}
          value={data.host}
          onChange={(e) => update({ host: e.target.value })}
        >
          {!selected && (
            <option value={data.host} disabled>
              Missing host
            </option>
          )}
          {hosts.map((e) => (
            <option key={e.id} value={e.id}>
              {e.id}
            </option>
          ))}
        </select>
      </label>
      <p>
        {selected?.size.map(num).join(' × ')} m · local axes. One element per study. Enter dimensions in
        mm.
      </p>
      <Btn
        className="text"
        disabled={busy}
        onClick={() => {
          set({ host: data.host, ...(bars ? sampleBars : sampleForms) })
          cite('Synthetic ' + (bars ? 'steel' : 'plywood') + ' trial only')
        }}
      >
        Use sample inputs
      </Btn>
      <label>
        Material
        <input
          className="fam-input"
          value={data.material ?? ''}
          maxLength={80}
          disabled={busy}
          onChange={(e) => update({ material: e.target.value })}
        />
      </label>
      <Numbers fields={fields} values={data} update={update} busy={busy} />
      {bars ? (
        <>
          {data.layers.map((row, i) => (
            <section key={i}>
              <div className="row">
                <h3>Layer {i + 1}</h3>
                {data.layers.length > 1 && (
                  <Btn
                    disabled={busy}
                    onClick={() => update({ layers: data.layers.filter((_, j) => j !== i) })}
                  >
                    Remove
                  </Btn>
                )}
              </div>
              <div className="detailGrid">
                <label>
                  Axis
                  <select
                    className="fam-input"
                    disabled={busy}
                    value={row.axis}
                    onChange={(e) => replace(i, { axis: e.target.value })}
                  >
                    <option value="x">X</option>
                    <option value="y">Y</option>
                  </select>
                </label>
                <label>
                  Face
                  <select
                    className="fam-input"
                    disabled={busy}
                    value={row.face}
                    onChange={(e) => replace(i, { face: e.target.value })}
                  >
                    <option value="low">Bottom</option>
                    <option value="high">Top</option>
                  </select>
                </label>
              </div>
              <Numbers
                fields={layerFields}
                values={row}
                update={(patch) => replace(i, patch)}
                busy={busy}
              />
            </section>
          ))}
          <Btn
            disabled={busy || data.layers.length >= 8}
            onClick={() => update({ layers: [...data.layers, { axis: 'y', face: 'low' }] })}
          >
            Add layer
          </Btn>
        </>
      ) : (
        <>
          <p>Contact faces</p>
          <div className="row wrap">
            {[...sides, 'z-', 'z+'].map((face) => (
              <Btn
                key={face}
                aria-pressed={data.faces.includes(face)}
                disabled={busy}
                onClick={() =>
                  update({
                    faces: data.faces.includes(face)
                      ? data.faces.filter((f) => f !== face)
                      : [...data.faces, face],
                  })
                }
              >
                {face}
              </Btn>
            ))}
          </div>
          <Btn aria-pressed={data.turn} disabled={busy} onClick={() => update({ turn: !data.turn })}>
            Allow quarter turn · {data.turn ? 'Yes' : 'No'}
          </Btn>
        </>
      )}
      <label>
        Detail source
        <input
          className="fam-input"
          value={source}
          maxLength={180}
          disabled={busy}
          onChange={(e) => cite(e.target.value)}
        />
      </label>
      <Btn
        className="primary"
        icon={Play}
        disabled={
          !selected || busy || !source.trim() || !data.material?.trim() || (!bars && !data.faces.length)
        }
        onClick={() => run(null, request)}
      >
        Run study
      </Btn>
    </>
  )
}

function Bars({ r, path }) {
  const [layer, select] = useState('l1')
  const [zoom, scale] = useState(1)
  return (
    <>
      <div className="analysisMetrics">
        <Pair label="Straight bars">{r.total_bars}</Pair>
        <Pair label="Total length">{num(r.total_m)} m</Pair>
        <Pair label="Mass">{num(r.total_kg)} kg</Pair>
        <Pair label="Closest gap">{num(r.minimum_bar_gap.measured_m * 1000)} mm</Pair>
      </div>
      {r.overlength_layers.length > 0 && (
        <p className="notice">
          Stock length exceeded in {r.overlength_layers.join(', ')}. Continuous lengths only. Check the
          supply and splice plan before pricing.
        </p>
      )}
      {r.status === 'geometry_conflict' && (
        <div className="notice">
          <strong>Clearance conflicts · IFC and quantities withheld</strong>
          {Object.entries(r.counts).map(([k, n]) => (
            <p key={k}>
              {k.replaceAll('_', ' ')} · {n}
            </p>
          ))}
          <details>
            <summary>Inspect conflicts</summary>
            {r.conflicts.map((c, i) => (
              <p key={i}>
                {c.first} / {c.second} · {num(c.measured_m * 1000)} mm vs {num(c.required_m * 1000)} mm
                required
              </p>
            ))}
            {r.conflicts_omitted > 0 && <p>{r.conflicts_omitted} more conflicts</p>}
          </details>
        </div>
      )}
      <div className="table">
        <table>
          <thead>
            <tr>
              {['Layer', 'Axis', 'Bars', 'Spacing (mm)', 'Length each (m)', 'Mass (kg)'].map((k) => (
                <th key={k}>{k}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Object.entries(r.schedule).map(([key, row]) => (
              <tr key={key}>
                <td>
                  <Btn aria-pressed={key === layer} onClick={() => select(key)}>
                    {key}
                  </Btn>
                </td>
                <td>
                  {row.direction} · {row.face === 'low' ? 'Bottom' : 'Top'}
                </td>
                <td>{row.bar_count}</td>
                <td>{num(row.spacing_m * 1000)}</td>
                <td>{num(row.cut_length_m)}</td>
                <td>{num(row.mass_kg)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="row wrap">
        <a href={path + 'review.pdf'} download>
          Report PDF
        </a>
        {r.status === 'modelled' && (
          <a href={path + 'bars.ifc'} download>
            Bar geometry IFC
          </a>
        )}
        <Btn onClick={() => scale(zoom === 1 ? 2 : 1)}>
          {zoom === 1 ? 'Enlarge drawing' : 'Fit drawing'}
        </Btn>
      </div>
      <div className="calcImage">
        <img
          alt={'Reinforcement layer ' + layer}
          src={path + layer + '.svg'}
          style={{ width: zoom * 100 + '%' }}
        />
      </div>
    </>
  )
}

function Panels({ r, path }) {
  const [index, choose] = useState(0)
  const sheet = r.sheets[index],
    stats = r.values
  return (
    <>
      <div className="analysisMetrics">
        <Pair label="Contact">{num(stats.contact_m2)} m²</Pair>
        <Pair label="Board incl. corners">{num(stats.board_m2)} m²</Pair>
        <Pair label="Panels">{stats.panel_count}</Pair>
        <Pair label="Sheets used">
          {stats.sheets} of {r.inputs.count}
        </Pair>
      </div>
      {r.host_id === 'slab' && (
        <p className="notice">
          Check for overlap with slab edge forms in the main estimate. Count each face once.
        </p>
      )}
      {stats.unplaced > 0 && (
        <div className="notice">
          <strong>{stats.unplaced} unplaced panels · DXF and quantities withheld</strong>
          <details>
            <summary>Review shortages</summary>
            {r.parts
              .filter((p) => p.unplaced)
              .map((p) => (
                <p key={p.id}>
                  {p.id} · {p.unplaced}
                </p>
              ))}
          </details>
        </div>
      )}
      {stats.issues > 0 && (
        <p className="notice">{stats.issues} coordination issues. Check the review archive.</p>
      )}
      <div className="table">
        <table>
          <thead>
            <tr>
              <th>Face</th>
              <th>Panels</th>
              <th>Contact (m²)</th>
              <th>Board (m²)</th>
            </tr>
          </thead>
          <tbody>
            {r.faces.map((f) => (
              <tr key={f.face}>
                <td>{f.face}</td>
                <td>{f.panels}</td>
                <td>{num(f.contact_m2)}</td>
                <td>{num(f.board_m2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="row wrap">
        <a href={path + 'model.ifc'} download>
          Host and panels IFC
        </a>
        {sheet && (
          <select
            className="fam-input"
            aria-label="Stock sheet"
            value={index}
            onChange={(e) => choose(Number(e.target.value))}
          >
            {r.sheets.map((s, i) => (
              <option key={s.index} value={i}>
                Sheet {s.index} · {num(s.net_fraction * 100)}% used
              </option>
            ))}
          </select>
        )}
      </div>
      {sheet && (
        <>
          <p>
            {sheet.width_mm} × {sheet.height_mm} mm · {sheet.parts.length} panels ·{' '}
            {num(sheet.remaining_m2)} m² remaining
          </p>
          <svg
            className="stockSheet"
            viewBox={'0 0 ' + sheet.width_mm + ' ' + sheet.height_mm}
            role="img"
            aria-label="Nominal panel placement"
          >
            {r.parts
              .filter((p) => p.placement?.sheet === sheet.index)
              .map((p) => {
                const [x, y, x1, y1] = p.placement.box_mm
                return (
                  <rect
                    key={p.id}
                    x={x}
                    y={sheet.height_mm - y1}
                    width={x1 - x}
                    height={y1 - y}
                    vectorEffect="non-scaling-stroke"
                  >
                    <title>
                      {p.id} · {num(x1 - x)} × {num(y1 - y)} mm
                    </title>
                  </rect>
                )
              })}
          </svg>
        </>
      )}
      <p>
        {stats.complete_placement ? 'The archive includes nominal DXF outlines. ' : ''}Check all
        dimensions and cutting allowances. No machine instructions.
      </p>
    </>
  )
}

export function DetailResults({ record: r, base, request }) {
  const path = base + '/' + r.id + '/'
  return (
    <div className="results">
      <div className="row wrap">
        <h2>
          {r.kind === 'rebar' ? 'Reinforcement' : 'Formwork'} · {r.host_id} · R{r.rev}
        </h2>
        <a href={path + 'review.zip'} download>
          <Download />
          Review archive
        </a>
      </div>
      <p>
        {r.size.map(num).join(' × ')} m · {r.source}
      </p>
      {r.kind === 'rebar' ? <Bars r={r} path={path} /> : <Panels r={r} path={path} />}
      {r.can_export && <StudyQuantities record={r} request={request} />}
      <p>{r.scope}</p>
    </div>
  )
}
