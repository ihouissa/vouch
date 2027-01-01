import { useEffect, useState } from 'react'
import { Download, FileText, Play, Plus, Minus } from 'lucide-react'
import { Btn } from './kit'
import { tabKey } from './projectChat'
import { dropStudy, keepStudy, openStudy, readStudies } from './studyDraft'
import { Pair, num, title } from './views'

import { StudyQuantities } from './schedule'
import { DetailForm, DetailResults } from './details'
import { PadInputs, PadResults, padFields } from './footings'
import { OptionsForm, OptionsResults } from './options'
import { BimForm, BimResults } from './bim'
const labels = {
  gravity: 'Frame gravity',
  pressure: 'Wind pressure',
  footings: 'Pad footings',
  rebar: 'Reinforcement',
  formwork: 'Formwork',
  earthworks: 'Earthworks',
  ifc: 'IFC review',
  options: 'Design options',
}
const faces = ['south_wall', 'south_roof', 'north_roof', 'north_wall']
const sample = { south_wall: -570, south_roof: 510, north_roof: 770, north_wall: 230 }
const sampleSite = 'x,y,z\n-20,-10,-1.1\n50,-10,0.3\n50,40,0.3\n-20,40,-1.1'
const storage = () => sessionStorage
const unit = (value, scale, suffix) => num(value * scale) + ' ' + suffix
function Results({ record: r, base, request }) {
  const [frame, setFrame] = useState('surface')
  const [zoom, setZoom] = useState(1)
  const path = base + '/' + r.id + '/'
  const file =
    r.kind === 'earthworks'
      ? 'plan.png'
      : r.kind === 'gravity'
        ? 'gravity.svg'
        : frame.toLowerCase() + '.svg'
  const f = r.frames?.[frame]
  const q = r.values
  const pdf = r.kind === 'earthworks' ? 'civil.pdf' : 'review.pdf'
  return (
    <div className="results">
      <div className="row wrap">
        <h2>
          {labels[r.kind]} · R{r.rev}
        </h2>
        <div className="row">
          <a href={path + pdf} download>
            <FileText />
            PDF
          </a>
          <a href={path + 'review.zip'} download>
            <Download />
            Files
          </a>
        </div>
      </div>
      <small>{r.source}</small>
      {r.kind === 'earthworks' && <StudyQuantities record={r} request={request} />}
      {r.kind === 'footings' ? (
        <PadResults record={r} />
      ) : (
        <>
          <div className="analysisMetrics">
            {r.kind === 'gravity' && (
              <>
                <Pair label="Downward load">{unit(-q.applied_vertical_N, 0.001, 'kN')}</Pair>
                <Pair label="Left reaction">{unit(q.left_vertical_N, 0.001, 'kN')}</Pair>
                <Pair label="Right reaction">{unit(q.right_vertical_N, 0.001, 'kN')}</Pair>
                <Pair label="Ridge movement">{unit(q.ridge_vertical_m, 1000, 'mm')}</Pair>
              </>
            )}
            {r.kind === 'pressure' && (
              <>
                <Pair label="Total horizontal">{unit(r.balance.applied.transverse_N, 0.001, 'kN')}</Pair>
                <Pair label="Total vertical">{unit(r.balance.applied.vertical_N, 0.001, 'kN')}</Pair>
                {f && (
                  <>
                    <Pair label="Ridge, horizontal">{unit(f.ridge[0], 1000, 'mm')}</Pair>
                    <Pair label="Ridge, vertical">{unit(f.ridge[1], 1000, 'mm')}</Pair>
                    <Pair label="Left vertical reaction">{unit(f.left[1], 0.001, 'kN')}</Pair>
                    <Pair label="Right vertical reaction">{unit(f.right[1], 0.001, 'kN')}</Pair>
                  </>
                )}
              </>
            )}
            {r.kind === 'earthworks' && (
              <>
                <Pair label="Cut">{num(q.cut_m3)} m³</Pair>
                <Pair label="Fill">{num(q.fill_m3)} m³</Pair>
                <Pair label="Net cut">{num(q.net_cut_m3)} m³</Pair>
                <Pair label="Formation level">{num(r.level)} m</Pair>
                <Pair label="Survey points">{r.points}</Pair>
                <Pair label="Ground triangles">{r.triangles}</Pair>
              </>
            )}
          </div>
          <div className="row wrap">
            {r.frames ? (
              <select
                className="fam-input"
                aria-label="Pressure view"
                value={frame}
                onChange={(e) => setFrame(e.target.value)}
              >
                <option value="surface">Pressure map</option>
                {Object.entries(r.frames).map(([id, f]) => (
                  <option key={id} value={id}>
                    {id} · {num(f.distance)} m from east
                  </option>
                ))}
              </select>
            ) : (
              <strong>{r.kind === 'earthworks' ? 'Earthworks plan' : 'Deflected frame'}</strong>
            )}
            <div className="row">
              <Btn icon={Minus} label="Zoom out" onClick={() => setZoom(Math.max(0.5, zoom - 0.25))} />
              {num(zoom * 100)}%
              <Btn icon={Plus} label="Zoom in" onClick={() => setZoom(Math.min(4, zoom + 0.25))} />
            </div>
          </div>
          <div className="calcImage">
            <img
              src={path + file}
              alt={labels[r.kind] + ' review drawing'}
              style={{ width: zoom * 100 + '%' }}
            />
          </div>
        </>
      )}
      <p>{r.scope}</p>
    </div>
  )
}
export function Analysis({ study: s, request, readFile, preview, previewBusy }) {
  const draftKey = tabKey('studies', s.id)
  const [drafts, remember] = useState(() => readStudies(storage, draftKey))
  const [kind, setKind] = useState(() => {
      const last = Object.keys(drafts).at(-1)
      return last in labels ? last : 'gravity'
    }),
    [runs, history] = useState([])
  const [result, show] = useState(null),
    [error, fail] = useState(''),
    [busy, work] = useState(false)
  const [opened, reopen] = useState(() => openStudy(drafts, kind, s.checksum))
  const [inputs, change] = useState(opened.inputs),
    [source, cite] = useState(opened.source)
  const base = '/api/' + s.id + '/studies'
  const list = () => request(s.id + '/studies')
  const archived = result && result.rev !== s.rev
  useEffect(() => {
    let active = true
    list()
      .then((rows) => {
        if (active) history(rows)
      })
      .catch((e) => {
        if (active) fail(e.message)
      })
    return () => {
      active = false
    }
  }, [s.id, s.rev])
  function select(value, from = drafts) {
    const draft = openStudy(from, value, s.checksum)
    setKind(value)
    show(null)
    fail('')
    reopen(draft)
    change(draft.inputs)
    cite(draft.source)
  }
  function clear() {
    const rest = dropStudy(storage, draftKey, drafts, kind)
    remember(rest)
    select(kind, rest)
  }
  function edit(next, from = source) {
    show(null)
    change(next)
    cite(from)
    remember(
      keepStudy(storage, draftKey, drafts, kind, { inputs: next, source: from, checksum: s.checksum }),
    )
  }
  const update = (patch) => edit({ ...inputs, ...patch })
  function sampleData() {
    fail('')
    if (kind === 'footings') {
      edit(
        { unit_weight: 24, additional_load: 0, pressure_limit: 80 },
        'Synthetic concrete and pressure trial only',
      )
    } else if (kind === 'earthworks') {
      edit({ csv: sampleSite, drop: 0.15 }, 'Synthetic sloping ground for testing only')
    } else {
      edit(sample, 'Synthetic net pressures for testing only')
    }
  }
  async function calculate(key, prepare) {
    try {
      work(true)
      fail('')
      show(null)
      const values = Object.fromEntries(
        Object.entries(inputs).map(([k, v]) => [
          k,
          k === 'csv' ? v : v == null || v === '' ? null : Number(v),
        ]),
      )
      const record = key
        ? await request(s.id + '/studies/' + key + '/summary')
        : await request(
            s.id + '/studies',
            prepare ? await prepare() : { kind, inputs: values, source, checksum: s.checksum },
          )
      if (record.checksum !== s.history.find((h) => h.rev === record.rev)?.checksum)
        throw new Error('The study does not match this model history.')
      if (!key) remember(dropStudy(storage, draftKey, drafts, kind, drafts[kind]))
      setKind(record.kind)
      reopen({})
      cite(record.source)
      change(record.inputs)
      show(record)
      requestAnimationFrame(() =>
        document.querySelector('.analysis .results')?.scrollIntoView({ block: 'nearest' }),
      )
      history(await list())
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  const a = s.model.analysis
  return (
    <div className="analysis">
      <div className="row wrap">
        <h1>Analysis</h1>
        <span className="badge">R{s.rev} · Review only</span>
      </div>
      <div className="analysisTabs">
        {Object.entries(labels).map(([k, label]) => (
          <Btn key={k} disabled={busy} aria-pressed={k === kind} onClick={() => select(k)}>
            {label}
          </Btn>
        ))}
      </div>
      <div className="calcLayout">
        <div className="calcForm">
          <h3>Study inputs · R{result?.rev ?? s.rev}</h3>
          {opened.back && !result && drafts[kind] && (
            <p role="status">
              Your unsaved inputs are back.
              {opened.changed && ' The model changed. Check them and the source before you run the study.'}
            </p>
          )}
          {kind === 'rebar' || kind === 'formwork' ? (
            <DetailForm
              key={kind + (result?.id || 'new')}
              study={s}
              kind={kind}
              busy={busy}
              result={result}
              inputs={inputs}
              source={source}
              change={edit}
              edit={() => {
                show(null)
                fail('')
                cite('')
              }}
              run={calculate}
            />
          ) : kind === 'options' ? (
            result ? (
              <>
                <p>{result.source}</p>
                <Btn className="text" onClick={() => select('options')}>
                  New comparison
                </Btn>
              </>
            ) : (
              <OptionsForm
                study={s}
                run={calculate}
                busy={busy}
                runs={runs}
                labels={labels}
                inputs={inputs}
                source={source}
                change={edit}
              />
            )
          ) : kind === 'ifc' ? (
            result ? (
              <>
                <p>{result.source}</p>
                <Btn className="text" onClick={() => select('ifc')}>
                  New IFC review · R{s.rev}
                </Btn>
              </>
            ) : (
              <BimForm study={s} run={calculate} busy={busy} fail={fail} readFile={readFile} />
            )
          ) : archived ? (
            <div className="notice">
              Saved result for R{result.rev}. The model is now R{s.rev}.
              {kind === 'gravity' ? (
                <p>Use the current frame and load for a new calculation.</p>
              ) : (
                <>
                  <p>
                    Check the inputs against the changed geometry. Enter a fresh source before running.
                  </p>
                  <details>
                    <summary>Saved inputs</summary>
                    {Object.entries(result.inputs).map(([name, value]) => (
                      <p key={name}>
                        {result.kind === 'footings' ? padFields[name] : title(name)} · {value ?? 'Unset'}{' '}
                        {kind === 'pressure' ? 'Pa' : name === 'drop' ? 'm' : ''}
                      </p>
                    ))}
                  </details>
                </>
              )}
              <Btn
                className="text"
                disabled={busy}
                onClick={() => {
                  show(null)
                  cite('')
                  fail('')
                }}
              >
                {kind === 'gravity' ? 'Use current frame' : 'Review inputs'} for R{s.rev}
              </Btn>
            </div>
          ) : (
            <>
              {kind === 'gravity' ? (
                <>
                  <p>One transverse frame under the rafter line load from the drawings.</p>
                  {a.status === 'calculated' ? (
                    <>
                      <Pair label="Line load">{unit(a.inputs.line_load, 0.001, 'kN/m')}</Pair>
                      <Pair label="Bay spacing">{num(s.model.params.bay)} m</Pair>
                      <Pair label="Support">{title(a.inputs.support)}</Pair>
                    </>
                  ) : (
                    <div className="notice">
                      Missing or unsupported properties. {[...a.missing, ...a.issues].join(', ')}
                    </div>
                  )}
                </>
              ) : (
                <>
                  {kind === 'footings' ? (
                    <PadInputs model={s.model} inputs={inputs} update={update} busy={busy} />
                  ) : kind === 'pressure' ? (
                    <>
                      <p>
                        Enter signed net pressures in Pa. Positive acts outwards. The case excludes
                        gravity, openings and end walls. It cannot determine code wind loads.
                      </p>
                      {faces.map((k) => (
                        <label key={k}>
                          {title(k)} (Pa)
                          <input
                            className="fam-input"
                            type="number"
                            step="any"
                            value={inputs[k] ?? ''}
                            disabled={busy}
                            onChange={(e) => update({ [k]: e.target.value })}
                          />
                        </label>
                      ))}
                    </>
                  ) : (
                    <>
                      <p>
                        Use a local survey in metres. The slab top is z = 0. Cover x ={' '}
                        {num(s.model.bounds.west)} to {num(s.model.bounds.east)} and y = 0 to{' '}
                        {num(s.model.params.width)}.
                      </p>
                      <label>
                        Survey CSV (x,y,z)
                        <input
                          type="file"
                          accept=".csv"
                          disabled={busy}
                          onChange={async (e) => {
                            const file = e.target.files[0]
                            if (!file) return
                            if (file.size > 100000) return fail('Use a CSV up to 100 KB')
                            edit({ ...inputs, csv: await file.text() }, file.name)
                          }}
                        />
                        <textarea
                          className="fam-input"
                          rows={5}
                          aria-label="Survey points"
                          disabled={busy}
                          value={inputs.csv || ''}
                          onChange={(e) => update({ csv: e.target.value })}
                        />
                      </label>
                      <label>
                        Depth below slab underside (m)
                        <input
                          className="fam-input"
                          type="number"
                          min="0"
                          step="any"
                          disabled={busy}
                          value={inputs.drop ?? ''}
                          onChange={(e) => update({ drop: e.target.value })}
                        />
                      </label>
                    </>
                  )}
                  <label>
                    Input source
                    <input
                      className="fam-input"
                      disabled={busy}
                      maxLength={200}
                      value={source}
                      onChange={(e) => edit(inputs, e.target.value)}
                    />
                  </label>
                  <Btn className="text" disabled={busy} onClick={sampleData}>
                    Use example inputs
                  </Btn>
                </>
              )}
              <Btn
                className="primary"
                icon={Play}
                onClick={() => calculate()}
                disabled={
                  busy ||
                  (kind === 'footings' && (a.status !== 'calculated' || !s.model.totals.pads_each)) ||
                  (kind === 'gravity' ? a.status !== 'calculated' : !source.trim())
                }
              >
                {busy ? 'Checking inputs…' : 'Run study'}
              </Btn>
            </>
          )}
          {error && (
            <div className="notice" role="alert">
              {error}
            </div>
          )}
          {drafts[kind] && !result && (
            <Btn className="text" disabled={busy} onClick={clear}>
              Clear inputs
            </Btn>
          )}
          <section>
            <h3>Saved studies</h3>
            {drafts[kind] && result && (
              <Btn className="source" disabled={busy} onClick={() => select(kind)}>
                <span>
                  Unsaved inputs · {labels[kind]}
                  <small>{drafts[kind].source || 'No source yet'}</small>
                </span>
              </Btn>
            )}
            {runs.length === 0 && <small>No saved calculations.</small>}
            {runs.map((row) => (
              <Btn
                key={row.id}
                className="source"
                aria-pressed={result?.id === row.id}
                disabled={busy}
                onClick={() => calculate(row.id)}
              >
                <span>
                  R{row.rev} · {labels[row.kind]}
                  <small>{row.source}</small>
                  <small>{row.created} UTC</small>
                </span>
              </Btn>
            ))}
          </section>
        </div>
        {result?.kind === 'rebar' || result?.kind === 'formwork' ? (
          <DetailResults key={result.id} record={result} base={base} request={request} />
        ) : result?.kind === 'options' ? (
          <OptionsResults
            key={result.id}
            record={result}
            base={base}
            current={s.rev}
            preview={preview}
            busy={previewBusy}
          />
        ) : result?.kind === 'ifc' ? (
          <BimResults key={result.id} record={result} base={base} request={request} current={s.rev} />
        ) : result ? (
          <Results key={result.id} record={result} base={base} request={request} />
        ) : (
          <div className="results">
            <h2>
              {labels[kind]} · R{s.rev}
            </h2>
            <p>
              {kind === 'rebar'
                ? 'Lay out straight bars on one slab or pad. Check cover, clearance and available lengths. This study does not check structural capacity.'
                : kind === 'formwork'
                  ? 'Choose contact faces and a finite stock of sheets. Inspect panel areas, layout and shortages. Supports and pressure design are outside this study.'
                  : kind === 'options'
                    ? 'Compare quantities, measured costs and programme dates against one baseline. Choose any saved trials to recalculate. All alternatives use the current rates and crew calendar.'
                    : kind === 'footings'
                      ? 'Inspect the pressure distribution under both gravity supports. This trial cannot establish soil capacity.'
                      : kind === 'ifc'
                        ? 'Check the current model, open an independent IFC, compare two versions or coordinate a second model with this revision. Review candidates in 3D and download BCF comments.'
                        : kind === 'earthworks'
                          ? 'The survey is triangulated and clipped to the slab footprint. Cut and fill are measured separately at the formation level.'
                          : 'Inspect the applied loads, reactions and displacement against the current building geometry.'}
            </p>
            {kind !== 'ifc' && (
              <div className="calcImage">
                <img
                  alt="Current model reference drawing"
                  src={
                    'data:image/svg+xml;base64,' +
                    (s.sheets[['earthworks', 'formwork', 'rebar'].includes(kind) ? 'GA-01' : 'GA-04'] ||
                      s.sheets['GA-01'])
                  }
                />
              </div>
            )}
            <p>
              Each result is saved with the exact inputs and revision. Obtain independent engineering
              review before use.
            </p>
          </div>
        )}
      </div>
    </div>
  )
}
