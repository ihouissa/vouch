import { useEffect, useState } from 'react'
import { ArrowLeft, Download } from 'lucide-react'
import { Btn } from './kit'
import { num } from './views'

const modes = ['Horizontal', 'Vertical', 'Area', 'Distance']
function Saved({ result: r, path, request, readFile }) {
  const prefix = '/api/' + path + '/' + r.id + '/'
  return (
    <section>
      <h2>Saved measurements</h2>
      <p>
        {r.source} · {r.created}
      </p>
      <div className="table">
        <table>
          <thead>
            <tr>
              <th>Measurement</th>
              <th>Edges</th>
              <th>Quantity</th>
            </tr>
          </thead>
          <tbody>
            {r.marks.map((m) => (
              <tr key={m.id}>
                <td>{m.subject}</td>
                <td>{m.edges.length}</td>
                <td>{m.contents}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <details>
        <summary>Scale checks</summary>
        {r.calibration.controls.map((c) => (
          <p key={c.axis}>
            {c.edge} · {c.known_m} m · paper error {num(c.residual_mm)} mm
          </p>
        ))}
      </details>
      <div className="row wrap">
        <a download href={prefix + 'measured.pdf'}>
          Marked PDF
        </a>
        <a download href={prefix + 'quantities.xlsx'}>
          quantity workbook
        </a>
        <a download href={prefix + 'review.zip'}>
          <Download />
          Review archive
        </a>
      </div>
      <Returned path={path + '/' + r.id + '/audit'} readFile={readFile} request={request} />
      <p>Independent takeoff. Check for overlap with the model before pricing.</p>
    </section>
  )
}

function Markup({ info, path, request, image, readFile }) {
  const [mode, choose] = useState('Horizontal'),
    [zoom, scale] = useState(1)
  const [controls, setControls] = useState({ Horizontal: '', Vertical: '' }),
    [lengths, setLengths] = useState({ Horizontal: '', Vertical: '' })
  const [edges, select] = useState([]),
    [subject, label] = useState(''),
    [source, cite] = useState('')
  const [marks, update] = useState([]),
    [busy, work] = useState(false),
    [error, fail] = useState('')
  const [saved, remember] = useState(info.saved),
    [result, show] = useState(info.saved[0])
  const control = modes.indexOf(mode) < 2
  const [, , width, height] = info.media
  function changeMode(next) {
    if (next !== mode) {
      choose(next)
      select([])
      fail('')
    }
  }
  function edge(key) {
    fail('')
    if (!key) return
    if (control) {
      const [a, b] = info.edges[key].points_pt
      const axis = mode === 'Horizontal' ? 1 : 0
      if (Math.abs(a[axis] - b[axis]) > 1e-5) return fail('Choose a ' + mode.toLowerCase() + ' line.')
      setControls({ ...controls, [mode]: key })
      setLengths({ ...lengths, [mode]: '' })
    } else if (mode === 'Distance') select([key])
    else if (edges.includes(key)) select(edges.filter((e) => e !== key))
    else select([...edges, key])
  }
  function add() {
    update([...marks, { subject: subject.trim(), kind: mode.toLowerCase(), edges }])
    select([])
    label('')
    fail('')
  }
  async function save() {
    fail('')
    work(true)
    try {
      const r = await request(path, {
        source: source.trim(),
        scale: info.scale,
        marks,
        controls: modes.slice(0, 2).map((k) => ({ edge: controls[k], length_m: Number(lengths[k]) })),
      })
      remember([r, ...saved.filter((x) => x.id !== r.id)])
      show(r)
      update([])
      select([])
      label('')
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  const selected = new Set(edges)
  const used = new Set((result ? result.marks : marks).flatMap((m) => m.edges))
  const calibrations = result ? result.calibration.controls.map((c) => c.edge) : Object.values(controls)
  return (
    <div className="paperMeasure">
      <div className="paperCanvas">
        <div className="row wrap">
          <strong>
            {info.sheet} · 1:{info.scale}
          </strong>
          <div className="row">
            {[1, 2, 4].map((n) => (
              <Btn key={n} aria-pressed={zoom === n} onClick={() => scale(n)}>
                {n}×
              </Btn>
            ))}
          </div>
        </div>
        <div className="paper">
          <div style={{ width: zoom * 100 + '%' }}>
            <img src={image} alt={'Drawing ' + info.sheet} />
            <svg
              viewBox={'0 0 ' + width + ' ' + height}
              preserveAspectRatio="none"
              className="paperEdges"
              aria-label="Drawing edges"
            >
              {Object.entries(info.edges).map(([key, v]) => {
                const [[x1, y1], [x2, y2]] = v.points_pt
                const color = selected.has(key)
                  ? 'var(--scene-selected)'
                  : used.has(key)
                    ? 'var(--action)'
                    : calibrations.includes(key)
                      ? 'var(--axis-y)'
                      : 'transparent'
                return (
                  <g key={key} onClick={() => !busy && !result && edge(key)}>
                    <title>{key}</title>
                    <line
                      x1={x1}
                      y1={height - y1}
                      x2={x2}
                      y2={height - y2}
                      stroke={color}
                      strokeWidth={3}
                      vectorEffect="non-scaling-stroke"
                    />
                    <line
                      className="edgeHit"
                      x1={x1}
                      y1={height - y1}
                      x2={x2}
                      y2={height - y2}
                      strokeWidth={10}
                      vectorEffect="non-scaling-stroke"
                    />
                  </g>
                )
              })}
            </svg>
          </div>
        </div>
        <p>Green shows control spans. Orange shows the current selection. Blue shows measurements.</p>
      </div>
      <div className="results rateEditor paperInputs">
        {saved.length > 0 && (
          <label>
            Measurement set
            <select
              className="fam-input"
              disabled={busy}
              value={result?.id || ''}
              onChange={(e) => {
                show(saved.find((r) => r.id === e.target.value))
                select([])
                fail('')
              }}
            >
              <option value="">New measurements</option>
              {saved.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.created} · {r.source}
                </option>
              ))}
            </select>
          </label>
        )}
        {result ? (
          <>
            <Saved key={result.id} result={result} request={request} readFile={readFile} path={path} />
            <Btn
              className="text"
              onClick={() => {
                show(null)
                cite('')
                choose('Horizontal')
              }}
            >
              New measurements
            </Btn>
          </>
        ) : (
          <>
            <h2>Check scale and measure</h2>
            <p>
              Choose two perpendicular edges and enter their known lengths. Both must agree with the
              printed scale within 0.1 mm on paper.
            </p>
            <div className="row wrap">
              {modes.map((k) => (
                <Btn disabled={busy} key={k} aria-pressed={mode === k} onClick={() => changeMode(k)}>
                  {k}
                </Btn>
              ))}
            </div>
            {mode === 'Area' && info.outlines.length > 0 && (
              <>
                <label>
                  Detected outlines
                  <select
                    className="fam-input"
                    value=""
                    disabled={busy}
                    onChange={(e) => {
                      if (e.target.value !== '') {
                        select(info.outlines[Number(e.target.value)].edges)
                        fail('')
                      }
                    }}
                  >
                    <option value="">Highlight a closed outline</option>
                    {info.outlines.map((c, i) => (
                      <option key={i} value={i}>
                        Outline {i + 1} · {num(c.estimated_m2)} m² · {c.edges.length} edges
                      </option>
                    ))}
                  </select>
                </label>
                <small>
                  Approximate areas at printed scale. Check highlighted edges and both controls before
                  saving.
                </small>
              </>
            )}
            <label>
              {mode} · click a line or select an edge
              <select
                className="fam-input"
                value=""
                disabled={busy}
                aria-label="Choose edge"
                onChange={(e) => edge(e.target.value)}
              >
                <option value="">Choose edge</option>
                {Object.keys(info.edges).map((k) => (
                  <option key={k} value={k}>
                    {k}
                  </option>
                ))}
              </select>
            </label>
            {modes.slice(0, 2).map((k) => (
              <label key={k}>
                {k} · {controls[k] || 'select a line'} (m)
                <input
                  className="fam-input"
                  type="number"
                  min="0"
                  step="any"
                  aria-label={k + ' length'}
                  disabled={busy || !controls[k]}
                  value={lengths[k]}
                  onChange={(e) => setLengths({ ...lengths, [k]: e.target.value })}
                />
              </label>
            ))}
            {!control && (
              <>
                <p>
                  {mode === 'Area' ? 'Select a closed boundary in order.' : 'Select one edge.'}{' '}
                  {edges.join(' → ')}
                </p>
                <label>
                  Measurement name
                  <input
                    className="fam-input"
                    disabled={busy}
                    value={subject}
                    maxLength={120}
                    onChange={(e) => label(e.target.value)}
                  />
                </label>
                <div className="row wrap">
                  <Btn disabled={busy || !edges.length} onClick={() => select([])}>
                    Clear
                  </Btn>
                  <Btn
                    className="text"
                    disabled={
                      busy ||
                      !subject.trim() ||
                      edges.length < (mode === 'Area' ? 3 : 1) ||
                      marks.length >= 50
                    }
                    onClick={add}
                  >
                    Add measurement
                  </Btn>
                </div>
              </>
            )}
            {marks.map((m, i) => (
              <div key={i} className="row">
                <span>
                  {m.subject} · {m.edges.length} edges
                </span>
                <Btn disabled={busy} onClick={() => update(marks.filter((_, j) => i !== j))}>
                  Remove
                </Btn>
              </div>
            ))}
            <label>
              Control source
              <input
                className="fam-input"
                disabled={busy}
                maxLength={180}
                value={source}
                onChange={(e) => cite(e.target.value)}
              />
            </label>
            {edges.length > 0 && <p>Add or clear the current selection before saving.</p>}
            <Btn
              className="primary"
              disabled={
                busy ||
                !source.trim() ||
                !marks.length ||
                !!edges.length ||
                !Object.values(lengths).every((v) => Number(v) > 0)
              }
              onClick={save}
            >
              {busy ? 'Checking…' : 'Check and save measurements'}
            </Btn>
          </>
        )}
        {error && (
          <p className="notice" role="alert">
            {error}
          </p>
        )}
      </div>
    </div>
  )
}

export function PaperTakeoff({ pack, doc, page, request, close, readFile }) {
  const path = 'packs/' + pack.id + '/' + doc.sha256 + '/' + page
  const [info, set] = useState(null),
    [error, fail] = useState('')
  useEffect(() => {
    request(path + '/takeoff')
      .then(set)
      .catch((e) => fail(e.message))
  }, [path])
  return (
    <div className="takeoff">
      <div className="row wrap">
        <Btn icon={ArrowLeft} onClick={close}>
          Back to evidence
        </Btn>
        <strong>
          {doc.name} · Page {page}
        </strong>
      </div>
      {error ? (
        <div className="notice">
          <p>{error}</p>
          <p>
            Use a clean vector PDF with straight edges and one printed scale. Scanned pages can still be
            searched.
          </p>
        </div>
      ) : info ? (
        <Markup
          readFile={readFile}
          info={info}
          path={path + '/takeoff'}
          request={request}
          image={'/api/' + path}
        />
      ) : (
        <p>Reading original lines…</p>
      )}
    </div>
  )
}

function Returned({ path, request, readFile }) {
  const [report, show] = useState(null),
    [error, fail] = useState(''),
    [busy, work] = useState(false)
  async function check(file) {
    show(null)
    fail('')
    if (!file) return
    if (file.size > 20000000) return fail('Choose a PDF up to 20 MB.')
    work(true)
    try {
      show(await request(path, { pdf: await readFile(file) }))
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  return (
    <section>
      <label>
        Compare a returned marked PDF
        <input type="file" accept=".pdf" disabled={busy} onChange={(e) => check(e.target.files[0])} />
      </label>
      {busy && <p>Checking original drawing and annotation geometry…</p>}
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
      {report && (
        <>
          <p>
            {report.unchanged} unchanged · {report.changed.length} changed · {report.added.length} added
            · {report.missing.length} missing
          </p>
          {report.changed.map((c) => (
            <p key={c.id} className="notice">
              {c.id} · {c.before.subject} · {num(c.before.value)} {c.before.unit} → {num(c.after.value)}{' '}
              {c.after.unit}
              <br />
              {c.fields.join(', ')}
            </p>
          ))}
          {report.added.map((m) => (
            <p key={m.id}>
              Added {m.id} · {m.subject} · {num(m.value)} {m.unit}
            </p>
          ))}
          {report.missing.length > 0 && <p className="notice">Missing {report.missing.join(', ')}</p>}
          {report.replies.map((r) => (
            <p key={r.id}>
              {r.author} on {r.parent} · {r.contents}
            </p>
          ))}
          <p>
            Compared against the saved drawing. The returned PDF and comparison are temporary. Original
            quantities stay unchanged.
          </p>
          <a
            download="measurement-comparison.json"
            href={
              'data:application/json;charset=utf-8,' +
              encodeURIComponent(JSON.stringify(report, null, 2))
            }
          >
            Download comparison
          </a>
        </>
      )}
    </section>
  )
}
