import { useEffect, useRef, useState } from 'react'
import {
  Box,
  SlidersHorizontal,
  Check,
  ChevronRight,
  Columns3,
  FileText,
  Focus,
  Layers,
  Minus,
  Plus,
  Ruler,
  Scan,
  X,
} from 'lucide-react'
import { EstimateDownload } from './estimateDownload'
import { warehouseFile } from './estimateFile'
import { Inspect, defaults } from './inspector'
import { createScene } from './scene'
import { Btn, useCompact } from './kit'
import { lengthText, sizeText } from './measure'
import { Button, Menu, Note } from './family/react'

export const num = (n) => n.toLocaleString('en-NZ', { maximumFractionDigits: 3 })
export const money = (n) => n == null ? 'Unpriced' : n.toLocaleString('en-NZ', { style: 'currency', currency: 'NZD' })
export const date = (d) =>
  new Date(d + 'T12:00:00').toLocaleDateString('en-NZ', { day: 'numeric', month: 'short' })
export const finish = (s) =>
  s.programme.tasks
    .map((t) => t.end)
    .sort()
    .at(-1)
export const title = (k) => k.replaceAll('_', ' ').replace(/^./, (s) => s.toUpperCase())
const labels = {
  slab: 'Floor slab',
  footing: 'Pad footing',
  bolt: 'Anchor bolt',
  plate: 'Base plate',
  rafter: 'Rafter',
  column: 'Column',
  roof: 'Roof cover',
  wall: 'Cladding',
}
const units = {
  pitch: '°',
  elastic_modulus: ' Pa',
  section_area: ' m²',
  inertia: ' m⁴',
  line_load: ' N/m',
  mass_per_m: ' kg/m',
  density: ' kg/m³',
  bolt_count: '',
  plates_per_column: '',
  pads_per_column: '',
}
export const val = (k, n) =>
  n == null
    ? 'Missing'
    : typeof n === 'number'
      ? k in units
        ? (k === 'inertia' || k === 'section_area' ? String(n) : num(n)) + units[k]
        : lengthText(k, n)
      : title(n)
const sizes = {
  length: 'Length',
  width: 'Width',
  height: 'Eaves height',
  bay: 'Bay spacing',
  pitch: 'Roof pitch',
  thickness: 'Slab thickness',
  pad_width: 'Pad width',
  pad_length: 'Pad length',
  pad_depth: 'Pad depth',
}
export function Pair({ label, children }) {
  return (
    <div className="pair">
      <span>{label}</span>
      <strong>{children}</strong>
    </div>
  )
}

export function Viewer({ view, study, selected, pick, visible, baseline, original }) {
  const ref = useRef(),
    scene = useRef(),
    callback = useRef()
  callback.current = pick
  const compact = useCompact()
  const [inspect, setInspect] = useState(defaults)
  function update(patch) {
    setInspect((old) => ({ ...old, points: [], ...patch }))
  }
  useEffect(() => setInspect(defaults), [study, original])
  const [skin, setSkin] = useState(false),
    [dims, setDims] = useState(true),
    [fallback, setFallback] = useState(false)
  useEffect(() => {
    try {
      scene.current = createScene(
        ref.current,
        study.model,
        (id) => callback.current(id),
        baseline?.model,
      )
    } catch (err) {
      console.error(err)
      setFallback(true)
    }
    return () => scene.current?.dispose()
  }, [study, baseline])
  useEffect(
    () =>
      scene.current?.update({
        selected,
        inspect: {
          ...inspect,
          measuring: inspect.tool === 'Measure',
          onPoint: (p) =>
            setInspect((old) => ({
              ...old,
              points: old.points.length === 2 ? [p] : [...old.points, p],
            })),
        },
        envelope: skin,
        visible,
        added: baseline && !original ? study.diff.added : null,
        dimensions: dims,
        original,
      }),
    [study, selected, skin, visible, dims, baseline, original, inspect],
  )
  useEffect(() => {
    if (!view) return
    update(defaults)
    if (view.target === 'cladding' || view.target === 'structure') setSkin(view.target === 'cladding')
    else scene.current?.view(view.target.split(' ')[0])
  }, [view])
  const cameraTools = [
    { label: 'Zoom in', icon: Plus, onPick: () => scene.current.view(1.25) },
    { label: 'Zoom out', icon: Minus, onPick: () => scene.current.view(0.8) },
    { label: 'Reset 3D view', icon: Focus, onPick: () => scene.current.view() },
    { label: 'Top view', icon: Scan, onPick: () => scene.current.view('top') },
    { label: 'End view', icon: Columns3, onPick: () => scene.current.view('end') },
    { label: 'Show dimensions', icon: Ruler, onPick: () => setDims(!dims), pressed: dims },
  ]
  if (fallback)
    return (
      <div className="fallback">
        <p>3D needs WebGL 2. Showing the floor plan.</p>
        <img src={'data:image/svg+xml;base64,' + study.sheets['GA-01']} />
      </div>
    )
  return (
    <>
      <div ref={ref} className="scene" aria-label="Warehouse model. Drag to orbit and scroll to zoom.">
        <svg className="dimensions" />
        <svg className="dimensions markers" />
        <svg className="axes" viewBox="-42 -42 84 84" />
      </div>
      {!visible && (
        <div className="seg floating">
          {['Structure', 'Cladding'].map((name, i) => (
            <Btn
              key={name}
              icon={i ? Layers : Box}
              aria-pressed={skin === !!i}
              onClick={() => {
                update({ hidden: [] })
                setSkin(!!i)
                pick(null)
              }}
            >
              {name}
            </Btn>
          ))}
          <Btn
            aria-pressed={!!inspect.tool}
            onClick={() => {
              pick(null)
              update(inspect.tool ? defaults : { tool: 'Measure' })
            }}
          >
            Inspect
          </Btn>
        </div>
      )}
      {inspect.tool && scene.current && (
        <Inspect
          state={inspect}
          update={update}
          scene={scene.current}
          model={original ? baseline.model : study.model}
          labels={labels}
          skin={skin}
        />
      )}
      <div className="tools floating">
        {compact ? (
          <Menu
            trigger={
              <Button kind="quiet" data-icon="" icon={SlidersHorizontal} aria-label="Camera controls" />
            }
            items={cameraTools.map((t) => (t.pressed ? { ...t, label: 'Hide dimensions' } : t))}
          />
        ) : (
          cameraTools.map(({ label, icon, onPick, pressed }) => (
            <Btn key={label} label={label} icon={icon} aria-pressed={pressed} onClick={onPick} />
          ))
        )}
      </div>
    </>
  )
}

export function Warnings({ study }) {
  const messages = study.model.warnings.filter((w) => !w.startsWith('Member solids show'))
  if (!messages.length) return null
  return (
    <Note tone="soon">
      <strong>Check the drawing set</strong>
      {messages.map((w, i) => (
        <p key={i}>{w}</p>
      ))}
    </Note>
  )
}

export function Overview({ study: s, selected, pick, openSheet, edit, tab, openPack }) {
  const m = s.model,
    p = m.params,
    t = m.totals
  const el = m.elements.find((e) => e.id === selected)
  const [list, setList] = useState(false)
  const [query, setQuery] = useState('')
  if (el)
    return (
      <>
        <div className="row">
          <h2>{labels[el.type]}</h2>
          <Btn icon={X} label="Clear selection" onClick={() => pick(null)} />
        </div>
        <code>{el.id}</code>
        <section>
          <Pair label="Material">{el.material.toUpperCase()}</Pair>
          <Pair label="Local size (m)">{sizeText(el.size)}</Pair>
          {Object.entries(el.quantities).map(([key, n]) => (
            <Pair key={key} label={title(key.split('_').slice(0, -1).join(' '))}>
              {num(n)} {key.split('_').at(-1).replace('3', '³').replace('2', '²')}
            </Pair>
          ))}
          {el.representation && <p>Section envelope only. See source for member properties.</p>}
        </section>
        <section>
          <h3>Source measurements</h3>
          {el.sources.map((k) => {
            const fact = s.selected[k] || s.facts[k][0]
            return (
              <Btn className="source" key={k} onClick={() => openSheet(fact)}>
                <span>
                  {title(k)}
                  <small>
                    {fact.sheet} · {k in s.edits ? 'Edited from ' + val(k, fact.value) : fact.method}
                  </small>
                </span>
                <strong>{val(k, p[k])}</strong>
                <ChevronRight />
              </Btn>
            )
          })}
        </section>
      </>
    )
  if (list)
    return (
      <>
        <div className="row">
          <h2>Elements</h2>
          <Btn icon={X} label="Back to overview" onClick={() => setList(false)} />
        </div>
        <input
          className="fam-input"
          type="search"
          placeholder="Find by type or ID"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        {m.elements
          .filter((e) => (e.id + ' ' + labels[e.type]).toLowerCase().includes(query.toLowerCase()))
          .map((e) => (
            <Btn className="source" key={e.id} onClick={() => pick(e.id)}>
              {labels[e.type]}
              <code>{e.id}</code>
              <ChevronRight />
            </Btn>
          ))}
      </>
    )
  return (
    <>
      <div className="row">
        <h2>Project overview</h2>
        <span className="badge">R{s.rev}</span>
      </div>
      {s.tender && (
        <section>
          <Btn className="source" onClick={openPack}>
            <span>
              Original tender pack<small>{s.tender.title}</small>
            </span>
            <ChevronRight />
          </Btn>
          <small>
            {s.tender.selected.length} PDFs selected · {s.tender.excluded} other files excluded
          </small>
          {Object.entries(s.citations).map(([k, mark]) => (
            <details key={k}>
              <summary>
                {title(k)} · {mark.name}
              </summary>
              <p>
                {mark.location} · {mark.text}
              </p>
              <p>{mark.reason}</p>
            </details>
          ))}
          {s.tender.conflicts.length > 0 && (
            <p className="notice">
              Check differing pack values for {s.tender.conflicts.map(title).join(', ')}.
            </p>
          )}
        </section>
      )}
      <Warnings study={s} />
      <section>
        <h3>Dimensions</h3>
        {Object.entries(sizes)
          .filter(([k]) => p[k] != null)
          .map(([k, name]) => (
            <Btn
              key={k}
              className="source field"
              label={'Edit ' + name.toLowerCase()}
              onClick={() => edit(k, name)}
            >
              {name}
              <strong>{val(k, p[k])}</strong>
            </Btn>
          ))}
      </section>
      <section>
        <h3>Quantities</h3>
        <Pair label="Floor area">{num(t.slab_m2)} m²</Pair>
        <Pair label="Slab concrete">{num(t.slab_m3)} m³</Pair>
        {t.pads_m3 != null && <Pair label="Pad concrete">{num(t.pads_m3)} m³</Pair>}
        {m.frames.length > 0 && <Pair label="Portal frames">{m.frames.length}</Pair>}
        {t.frame_kg != null && <Pair label="Frame steel">{num(t.frame_kg / 1000)} t</Pair>}
        {t.roof_m2 != null && <Pair label="Roof cover">{num(t.roof_m2)} m²</Pair>}
      </section>
      <section className="links">
        <Btn icon={Box} className="source" onClick={() => setList(true)}>
          Model elements<strong>{m.elements.length}</strong>
          <ChevronRight />
        </Btn>
        <Btn icon={FileText} className="source" onClick={() => openSheet()}>
          Source sheets<strong>{s.documents.length}</strong>
          <ChevronRight />
        </Btn>
      </section>
      <section>
        <h3>Study estimate · NZD</h3>
        <Btn className="big" onClick={() => tab('Estimate')}>
          {money(s.bill.total)}
          <ChevronRight />
        </Btn>
        <small>{s.customRates ? s.bill.basis : 'Sample rates for measured items only'}</small>
      </section>
      <details>
        <summary>Engineering limits</summary>
        <p>{m.analysis.scope}</p>
        {m.analysis.summary && (
          <Pair label="Ridge movement">{num(m.analysis.summary.ridge_vertical_m * 1000)} mm</Pair>
        )}
        <p>Wind check blocked. {m.analysis.wind.reason}</p>
        {m.warnings.map((w) => (
          <p key={w}>{w}</p>
        ))}
      </details>
    </>
  )
}

export function Review({ before, after, busy, apply, cancel, children }) {
  const d = after.diff,
    delta = (n) => (n > 0 ? '+' : '') + num(n)
  return (
    <>
      <div className="row">
        <h2>Review changes</h2>
        <span className="badge">
          R{before.rev} → R{after.rev}
        </span>
      </div>
      {children}
      <section>
        {Object.entries(d.parameters).map(([k, [a, b]]) => (
          <Pair key={k} label={sizes[k] || title(k)}>
            {val(k, a)} → {val(k, b)}
          </Pair>
        ))}
        <Pair label="Elements added">{d.added.length}</Pair>
        <Pair label="Changed / removed">
          {d.changed.length} / {d.removed.length}
        </Pair>
      </section>
      <section>
        <h3>Quantity changes</h3>
        <Pair label="Floor area">{delta(d.quantities.slab_m2 || 0)} m²</Pair>
        {after.bill.rows
          .filter((r) => d.quantities[r.metric] || r.metric === 'slab_m3')
          .map((r) => (
            <Pair key={r.metric} label={r.label}>
              {delta(d.quantities[r.metric] || 0)} {r.unit.replace('3', '³').replace('2', '²')}
            </Pair>
          ))}
      </section>
      <section>
        <h3>Impact · {after.customRates ? 'project rates' : 'sample rates'}</h3>
        <Pair label="Estimate change">
          {d.cost > 0 ? '+' : ''}
          {money(d.cost)}
        </Pair>
        <Pair label="New estimate">{money(after.bill.total)}</Pair>
        <Pair label="Finish">
          {finish(before)} → {finish(after)}
        </Pair>
        <p>{d.wind}</p>
      </section>
      <div className="actions">
        <Btn disabled={busy} onClick={cancel}>
          Discard
        </Btn>
        <Btn className="primary" icon={Check} disabled={busy} onClick={apply}>
          Save revision
        </Btn>
      </div>
    </>
  )
}

const names = {
  'GA-01': 'Floor plan',
  'GA-02': 'Roof framing',
  'GA-03': 'East elevation',
  'GA-04': 'Section A–A',
}
export function Drawings({ study: s, doc, choose, packs }) {
  const [zoom, setZoom] = useState(1)
  const index = doc?.index ?? (s.model ? undefined : 0),
    sheet = s.documents[index]
  const code = doc?.code || 'GA-01',
    box = doc?.fact?.box
  const mark = useRef()
  useEffect(() => {
    mark.current?.scrollIntoView({ block: 'center', inline: 'center' })
  }, [doc, zoom])
  const image = sheet
    ? `/api/${s.id}/source/${index}/${s.revSource ?? s.rev}`
    : 'data:image/svg+xml;base64,' + s.sheets[code]
  return (
    <div className="drawings">
      <div className="row wrap">
        {packs && (
          <Btn className="text" onClick={packs}>
            Tender packs
          </Btn>
        )}
        <select
          className="fam-input"
          aria-label="Drawing"
          value={sheet ? index : code}
          onChange={(e) => {
            const v = e.target.value
            choose(v.startsWith('GA') ? { code: v } : { index: Number(v) })
            setZoom(1)
          }}
        >
          <optgroup label={'Model drawings · R' + s.rev}>
            {Object.keys(s.sheets).map((k) => (
              <option key={k} value={k}>
                {k} · {names[k]}
              </option>
            ))}
          </optgroup>
          {!s.previewSources && (
            <optgroup label="Original sources">
              {s.documents.map((d, i) => (
                <option key={i} value={i}>
                  {d.sheet} · {title(d.kind)} · Rev {d.revision} {d.state === 'active' ? '' : d.state}
                </option>
              ))}
            </optgroup>
          )}
        </select>
        <div className="row">
          <Btn label="Zoom out" icon={Minus} onClick={() => setZoom(Math.max(1, zoom - 0.5))} />
          {num(zoom * 100)}%
          <Btn label="Zoom in" icon={Plus} onClick={() => setZoom(Math.min(5, zoom + 0.5))} />
        </div>
      </div>
      {doc?.fact && (
        <p>
          Original source · {doc.fact.text} · {doc.fact.method}
        </p>
      )}
      <div className="paper">
        <div style={{ width: zoom * 100 + '%' }}>
          <img
            onLoad={() => mark.current?.scrollIntoView({ block: 'center', inline: 'center' })}
            src={image}
            alt={sheet ? sheet.kind : names[code]}
          />
          {box && (
            <i
              ref={mark}
              style={{
                left: box[0] * 100 + '%',
                top: box[1] * 100 + '%',
                width: (box[2] - box[0]) * 100 + '%',
                height: (box[3] - box[1]) * 100 + '%',
              }}
            />
          )}
        </div>
      </div>
    </div>
  )
}

export function Estimate({ study: s, inspect, rates }) {
  return (
    <div className="estimate">
      <div className="row wrap">
        <h1>Bill of quantities</h1>
        {rates && (
          <Btn className="text" onClick={rates}>
            Project rates
          </Btn>
        )}
      </div>
      <p>
        Revision {s.rev} · NZD · {s.customRates ? s.bill.basis : 'Sample rates'} · {s.bill.scope}
      </p>
      <Warnings study={s} />
      <div className="table">
        <table>
          <thead>
            <tr>
              {['Trade', 'Description', 'Qty', 'Unit', 'Rate', 'Amount'].map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {s.bill.rows.map((r) => (
              <tr key={r.metric}>
                <td>{r.trade}</td>
                <td>
                  <Btn kind="quiet" className="estimateItem" onClick={() => inspect(r)}>
                    {r.label}
                  </Btn>
                </td>
                <td>{num(r.quantity)}</td>
                <td>{r.unit.replace('3', '³').replace('2', '²')}</td>
                <td>{money(r.rate)}</td>
                <td>{r.quantity > 0 ? money(r.cost) : 'Missing quantity'}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <td colSpan="5">{s.bill.total == null ? 'Priced subtotal · incomplete' : 'Measured items'}</td>
              <td>{money(s.bill.priced_subtotal)}</td>
            </tr>
          </tfoot>
        </table>
      </div>
      <p>
        Select a description to see its rate and the measured parts. The spreadsheet export includes
        quantities only.
      </p>
      {rates && <EstimateDownload key={s.rev} revision={s.rev} prepare={() => warehouseFile(s)} />}
    </div>
  )
}
export function Programme({ study: s, step, go, pick, selected, configure, saved }) {
  const [grid, setGrid] = useState(false)
  const tasks = [...s.programme.tasks].sort((a, b) => a.end.localeCompare(b.end)),
    current = tasks[step]
  const steps = useRef()
  useEffect(() => {
    steps.current?.children[step]?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [step])
  const visible = new Set(tasks.filter((t) => t.end <= current.end).flatMap((t) => t.parts))
  return (
    <div className="programme">
      <div className="row wrap planTools">
        <div className="row">
          <Btn aria-pressed={!grid} onClick={() => setGrid(false)}>
            3D sequence
          </Btn>
          <Btn aria-pressed={grid} onClick={() => setGrid(true)}>
            Activities
          </Btn>
        </div>
        {configure && (
          <Btn className="text" onClick={configure}>
            Programme settings
          </Btn>
        )}
      </div>
      {grid ? (
        <Activities
          study={s}
          tasks={tasks}
          focus={(i) => {
            go(i)
            setGrid(false)
          }}
        />
      ) : (
        <div className="stage">
          <Viewer study={s} pick={pick} selected={selected} visible={visible} />
        </div>
      )}
      <div className="timeline">
        <div className="row">
          <h2>Built by {date(current.end)}</h2>
          <span>
            Finish {date(finish(s))} · {finish(s).slice(0, 4)}
          </span>
        </div>
        <input
          aria-label="Build stage"
          type="range"
          min={0}
          max={tasks.length - 1}
          value={step}
          onChange={(e) => go(Number(e.target.value))}
        />
        <div ref={steps} className="steps">
          {tasks.map((t, i) => (
            <Btn key={t.id} aria-pressed={i === step} onClick={() => go(i)}>
              {t.title} {t.zone !== 'all' ? t.zone : ''}
              <small>
                {date(t.start)} – {date(t.end)} · {t.crew}
              </small>
            </Btn>
          ))}
        </div>
        <p>
          {current.duration} shifts ·{' '}
          {current.critical ? 'Critical' : current.float_days + ' shifts float'} ·{' '}
          {s.programme.calendar.source || 'Sample programme'} · {s.programme.warning}
        </p>
        {saved && (
          <div className="row wrap">
            <a download href={'/api/' + s.id + '/' + s.rev + '/project.xml'}>
              Project XML
            </a>
            <a download href={'/api/' + s.id + '/' + s.rev + '/activities.xer'}>
              XER · dates and links only
            </a>
          </div>
        )}
      </div>
    </div>
  )
}

export function Activities({ study: s, tasks, focus }) {
  const start = Date.parse(s.programme.calendar.start)
  const offset = (iso) => (Date.parse(iso) - start) / 86400000
  const length = offset(tasks.at(-1).end) + 1
  return (
    <div className="activityGrid">
      <p>
        {s.programme.calendar.source || 'Sample programme'} · {tasks.filter((t) => t.critical).length}{' '}
        critical activities. Select an activity to see the model at completion.
      </p>
      <div className="table">
        <table>
          <thead>
            <tr>
              {[
                'Activity',
                'Working shifts',
                'Quantity',
                'Start',
                'Finish',
                'Crew',
                'Output / day',
                'Shifts',
                'Float',
                'Predecessors',
              ].map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {tasks.map((t, i) => (
              <tr key={t.id}>
                <td>
                  <Btn className="text" onClick={() => focus(i)}>
                    {t.level ? t.level + ' · ' + t.title : t.id}
                  </Btn>
                  {t.level && <small>{t.id}</small>}
                </td>
                <td>
                  <svg
                    viewBox="0 0 300 16"
                    width="300"
                    height="16"
                    role="img"
                    aria-label={t.duration + ' shifts. ' + (t.critical ? 'Critical' : 'Has float')}
                  >
                    <rect width="300" height="16" fill="var(--hover)" />
                    <path
                      fill={t.critical ? 'var(--action)' : 'var(--fam-edge)'}
                      d={t.shifts
                        .map(
                          (d) =>
                            'M' +
                            (offset(d) * 300) / length +
                            ' 1h' +
                            (300 / length) * 0.95 +
                            'v14H' +
                            (offset(d) * 300) / length +
                            'Z',
                        )
                        .join('')}
                    />
                  </svg>
                </td>
                <td>
                  {num(t.quantity)} {t.metric.split('_').at(-1)}
                </td>
                <td>{t.start}</td>
                <td>{t.end}</td>
                <td>{t.crew}</td>
                <td>
                  {t.per_day} {t.metric.split('_').at(-1)}
                </td>
                <td>{t.duration}</td>
                <td>{t.critical ? 'Critical' : t.float_days}</td>
                <td>
                  {[
                    ...t.links,
                    ...Object.entries(t.start_links || {}).map(
                      ([key, n]) => key + ' start + ' + n + ' days',
                    ),
                  ].join(', ') || '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
