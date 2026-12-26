import { useState, useEffect, useRef } from 'react'
import { Download, Play } from 'lucide-react'
import { Btn } from './kit'
import { Pair, num, title } from './views'
import { StudyQuantities } from './schedule'
import { CameraPanel } from './cameraPanel'
import { bimScene } from './bimScene'

const modes = {
  current: 'Check current model',
  inspect: 'Open an IFC',
  combine: 'Coordinate with current model',
  compare: 'Compare two IFC versions',
}
const number = (v) => (v === '' ? null : Number(v))
export function BimForm({ study, run, busy, readFile, fail }) {
  const [mode, setMode] = useState('current')
  const [placement, place] = useState(['', '', '', ''])
  const [evidence, cite] = useState(''),
    [gap, setGap] = useState('0')
  const [file, upload] = useState(),
    [prior, previous] = useState()
  const needFile = mode !== 'current'
  async function prepare() {
    const inputs = { mode, clearance: number(gap) }
    const files = mode === 'compare' ? [prior, file] : needFile ? [file] : []
    if (files.some((f) => !f || f.size > 10000000)) throw new Error('Select IFC files up to 10 MB each.')
    if (needFile) inputs.file = await readFile(file)
    if (mode === 'compare') inputs.previous = await readFile(prior)
    if (mode === 'combine') Object.assign(inputs, { placement: placement.map(number), evidence })
    return {
      kind: 'ifc',
      inputs,
      checksum: study.checksum,
      source: files.map((f) => f.name).join(' → ') || 'Model from the saved drawings',
    }
  }
  return (
    <>
      <label>
        Review type
        <select
          className="fam-input"
          value={mode}
          disabled={busy}
          onChange={(e) => {
            setMode(e.target.value)
            upload(null)
            previous(null)
            place(['', '', '', ''])
            cite('')
            fail('')
          }}
        >
          {Object.entries(modes).map(([k, v]) => (
            <option key={k} value={k}>
              {v}
            </option>
          ))}
        </select>
      </label>
      {needFile && (
        <div key={mode}>
          <p>Supported IFC2X3, IFC4 and IFC4.3 ADD2 solids. Up to 10 MB per file.</p>
          {mode === 'compare' && (
            <label>
              Earlier IFC
              <input
                type="file"
                accept=".ifc"
                disabled={busy}
                onChange={(e) => previous(e.target.files[0])}
              />
            </label>
          )}
          <label>
            {mode === 'compare' ? 'Revised IFC' : 'Incoming IFC'}
            <input
              type="file"
              accept=".ifc"
              disabled={busy}
              onChange={(e) => {
                upload(e.target.files[0])
                cite('')
                place(['', '', '', ''])
              }}
            />
          </label>
        </div>
      )}
      {mode === 'combine' && (
        <>
          <p>
            Rotate about the incoming origin, then translate into the current local grid. Only pairs
            across models are checked.
          </p>
          {['X offset (m)', 'Y offset (m)', 'Z offset (m)', 'Rotation about Z (°)'].map((label, i) => (
            <label key={label}>
              {label}
              <input
                className="fam-input"
                type="number"
                step="any"
                disabled={busy}
                value={placement[i]}
                onChange={(e) => place(placement.map((v, j) => (j === i ? e.target.value : v)))}
              />
            </label>
          ))}
          <label>
            Alignment evidence
            <input
              className="fam-input"
              disabled={busy}
              maxLength={200}
              value={evidence}
              onChange={(e) => cite(e.target.value)}
            />
          </label>
        </>
      )}
      <label>
        Required clearance (mm)
        <input
          className="fam-input"
          type="number"
          min="0"
          max="10000"
          step="any"
          disabled={busy}
          value={gap}
          onChange={(e) => setGap(e.target.value)}
        />
      </label>
      <Btn
        className="primary"
        icon={Play}
        disabled={
          busy ||
          gap === '' ||
          (needFile && !file) ||
          (mode === 'compare' && !prior) ||
          (mode === 'combine' && (!evidence.trim() || placement.includes('')))
        }
        onClick={() => run(null, prepare)}
      >
        {busy ? 'Checking geometry…' : 'Run IFC review'}
      </Btn>
    </>
  )
}

export function Scene({
  path,
  compare,
  before = false,
  ids,
  pick,
  hidden = [],
  cameras,
  marker,
  scope,
  clearScope,
}) {
  const host = useRef(),
    api = useRef(),
    [error, fail] = useState('')
  const [isolate, set] = useState(false)
  const [loaded, ready] = useState(false)
  const latest = useRef()
  latest.current = { ids, isolate, pick, before, hidden, scope }
  useEffect(() => {
    const abort = new AbortController()
    fail('')
    ready(false)
    bimScene(host.current, path, compare, (id, mark) => latest.current.pick(id, mark), abort.signal)
      .then((view) => {
        if (!view) return
        if (abort.signal.aborted) {
          view.dispose()
          return
        }
        api.current = view
        ready(true)
        view.update(
          latest.current.ids,
          latest.current.isolate,
          latest.current.before,
          latest.current.hidden,
          latest.current.scope,
        )
      })
      .catch((e) => {
        if (!abort.signal.aborted) fail(e.message)
      })
    return () => {
      abort.abort()
      api.current?.dispose()
      api.current = null
    }
  }, [path, compare])
  const key = JSON.stringify([ids, hidden, scope])
  useEffect(() => {
    if (!ids.length || scope) set(false)
    api.current?.update(ids, isolate, before, hidden, scope)
  }, [key, isolate, before])
  useEffect(() => {
    if (!loaded || !cameras || !api.current) return
    api.current.mark(marker?.mark.point)
    if (marker?.restore) {
      api.current.show(marker.mark.camera)
      host.current.scrollIntoView({ block: 'center' })
    }
  }, [marker, loaded])
  return (
    <>
      <div className="bimCanvas" ref={host}>
        {error && <p role="alert">{error}</p>}
      </div>
      <div className="row wrap">
        <small>Drag to orbit · Scroll to zoom · Select a solid</small>
        <Btn
          onClick={() => {
            set(false)
            clearScope?.()
            api.current?.reset()
          }}
        >
          Reset view
        </Btn>
        <Btn aria-pressed={isolate} disabled={!ids.length || !!scope} onClick={() => set(!isolate)}>
          {isolate ? 'Show context' : 'Isolate selection'}
        </Btn>
      </div>
      {cameras && loaded && (
        <CameraPanel {...cameras} api={api} host={host} change={JSON.stringify([key, isolate])} />
      )}
    </>
  )
}

function Decision({ topic, save }) {
  const [author, sign] = useState(''),
    [comment, write] = useState(''),
    [status, change] = useState(topic.status)
  const [busy, work] = useState(false),
    [error, fail] = useState('')
  async function submit() {
    work(true)
    fail('')
    try {
      await save({ topic: topic.topic, author, comment, status })
      write('')
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  return (
    <div className="decision">
      <p>{topic.description}</p>
      {topic.comments.map((c) => (
        <p key={c.guid}>
          <strong>{c.author}</strong> · {new Date(c.date).toLocaleString()}
          <br />
          {c.text}
        </p>
      ))}
      <div className="row wrap">
        <label>
          Reviewer
          <input
            className="fam-input"
            maxLength={120}
            disabled={busy}
            value={author}
            onChange={(e) => sign(e.target.value)}
          />
        </label>
        <label>
          Status
          <select
            className="fam-input"
            disabled={busy}
            value={status}
            onChange={(e) => change(e.target.value)}
          >
            {['Open', 'In progress', 'Resolved'].map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
        </label>
      </div>
      <label>
        Review comment
        <textarea
          className="fam-input"
          disabled={busy}
          maxLength={1000}
          value={comment}
          onChange={(e) => write(e.target.value)}
        />
      </label>
      <Btn className="primary" disabled={busy || !comment.trim() || !author.trim()} onClick={submit}>
        Save review
      </Btn>
      {error && <p role="alert">{error}</p>}
    </div>
  )
}

const label = (e) => e.ifc_name || e.id
function Element({ element: e, delta }) {
  if (!e) return null
  return (
    <section>
      <h3>{label(e)}</h3>
      <small>
        {e.id} · {e.ifc_class || e.type} {e.material && ' · ' + e.material}
      </small>
      {e.origin && <Pair label="Origin (m)">{e.origin.map(num).join(', ')}</Pair>}
      {e.size && <Pair label="Size (m)">{e.size.map(num).join(' × ')}</Pair>}
      {e.body_volume_m3 != null && <Pair label="Solid volume">{num(e.body_volume_m3)} m³</Pair>}
      {delta?.translation_m && (
        <Pair label="Movement (m)">{delta.translation_m.map(num).join(', ')}</Pair>
      )}
      {delta?.body_volume_delta_m3 != null && (
        <Pair label="Volume change">{num(delta.body_volume_delta_m3)} m³</Pair>
      )}
      <details>
        <summary>Product data</summary>
        <pre>{JSON.stringify(e, null, 2)}</pre>
      </details>
      {delta && (
        <details>
          <summary>Changed fields</summary>
          <pre>{JSON.stringify(delta, null, 2)}</pre>
        </details>
      )}
    </section>
  )
}

export function BimResults({ record: r, base, request, current }) {
  const path = base + '/' + r.id + '/'
  const endpoint = r.project + '/studies/' + r.id + '/topics'
  const issues = r.report.issues
  const [reviews, load] = useState(),
    [error, fail] = useState('')
  const [issue, choose] = useState(issues[0]),
    [selected, pick] = useState(null)
  const [before, flip] = useState(false),
    [filter, search] = useState('')
  useEffect(() => {
    if (issues.length)
      request(endpoint)
        .then(load)
        .catch((e) => fail(e.message))
  }, [endpoint])
  const elements = before ? r.previousElements : r.elements
  const byId = new Map(elements.map((e) => [e.id, e]))
  const topics = new Map(reviews?.topics.map((t) => [t.topic, t]))
  const topic = topics.get(issue?.bcf_topic)
  const ids = issue?.elements || (selected ? [selected] : [])
  const d = r.changes
  function select(id) {
    choose(null)
    pick(id)
  }
  function focus(hit) {
    choose(hit)
    pick(null)
    flip(false)
    document.querySelector('.bimCanvas')?.scrollIntoView({ block: 'center' })
  }
  const visible = issues.filter((i) =>
    [...i.elements, i.kind, topics.get(i.bcf_topic)?.status]
      .join(' ')
      .toLowerCase()
      .includes(filter.toLowerCase()),
  )
  return (
    <div className="results bim">
      <div className="row wrap">
        <h2>
          {modes[r.inputs.mode]} · R{r.rev}
        </h2>
        <div className="row wrap">
          <a download href={path + 'model.ifc'}>
            <Download />
            IFC
          </a>
          {!!issues.length && (
            <a download href={path + 'reviewed.bcf'}>
              <Download />
              Latest BCF
            </a>
          )}
          <a download href={path + 'review.zip'}>
            <Download />
            Original ZIP
          </a>
        </div>
      </div>
      {r.rev !== current && (
        <div className="notice">
          This review belongs to R{r.rev}. The current model is R{current}.
        </div>
      )}
      <small>
        {r.source} · {r.inputs.source?.schema || 'Local model'} · {num(r.inputs.clearance)} mm clearance
      </small>
      {r.inputs.evidence && (
        <p>
          {r.inputs.evidence} · XYZ offset (m) {r.inputs.placement.slice(0, 3).map(num).join(', ')} ·{' '}
          {r.inputs.placement[3]}°
        </p>
      )}
      <p>{r.scope}</p>
      {r.warnings.map((v, i) => (
        <small key={i}>{v}</small>
      ))}
      <div className="analysisMetrics">
        <Pair label="Products">{r.elements.length}</Pair>
        <Pair label="Review candidates">{issues.length}</Pair>
        {reviews && (
          <Pair label="Resolved">{reviews.topics.filter((t) => t.status === 'Resolved').length}</Pair>
        )}
        {d && (
          <>
            <Pair label="Added">{d.added.length}</Pair>
            <Pair label="Changed">{Object.keys(d.changed).length}</Pair>
            <Pair label="Removed">{d.removed.length}</Pair>
            <Pair label="Unchanged">{d.unchanged}</Pair>
          </>
        )}
      </div>
      {d && (
        <>
          <div className="row wrap">
            <select
              className="fam-input"
              aria-label="Version changes"
              value={selected || ''}
              onChange={(e) => {
                select(e.target.value)
                flip(d.removed.includes(e.target.value))
              }}
            >
              <option value="">Select a change</option>
              {[
                ['Added', d.added],
                ['Changed', Object.keys(d.changed)],
                ['Removed', d.removed],
              ].map(([tag, keys]) =>
                keys.map((k) => (
                  <option key={k} value={k}>
                    {tag} · {k}
                  </option>
                )),
              )}
            </select>
            <Btn
              onClick={() => {
                flip(!before)
                choose(null)
                if (!(before ? r.elements : r.previousElements).some((e) => e.id === selected))
                  pick(null)
              }}
            >
              {before ? 'Show revised' : 'Show earlier'}
            </Btn>
          </div>
          <p>
            {before ? 'Earlier model' : 'Revised model'} · Candidate checks apply to the revised version
            only.
          </p>
          <details>
            <summary>All differences including project data</summary>
            <pre>{JSON.stringify(d, null, 2)}</pre>
          </details>
        </>
      )}
      <Scene path={path} before={before} compare={!!d} ids={ids} pick={select} />
      <select
        className="fam-input"
        aria-label="Inspect product"
        value={selected || ''}
        onChange={(e) => select(e.target.value)}
      >
        <option value="">Select a product</option>
        {elements.map((e) => (
          <option key={e.id} value={e.id}>
            {label(e)} · {e.type}
          </option>
        ))}
      </select>
      {ids.map((id) => (
        <Element key={id} element={byId.get(id)} delta={d?.changed[id]} />
      ))}
      {['inspect', 'compare'].includes(r.inputs.mode) && (
        <Takeoff
          record={r}
          request={request}
          inspect={(id) => {
            flip(false)
            select(id)
            document.querySelector('.bimCanvas')?.scrollIntoView({ block: 'center' })
          }}
        />
      )}
      {issues.length > 0 ? (
        <section>
          <h3>Review candidates · {issues.length}</h3>
          <input
            className="fam-input"
            type="search"
            placeholder="Filter by product, status or check"
            aria-label="Filter candidates"
            value={filter}
            onChange={(e) => search(e.target.value)}
          />
          <div className="candidates">
            {!visible.length && <p>No matching candidates.</p>}
            {visible.map((i) => (
              <Btn
                key={i.id}
                className="source"
                aria-pressed={issue?.id === i.id}
                onClick={() => focus(i)}
              >
                <span>
                  {title(i.kind)} · {num((i.gap_m ?? i.depth_m) * 1000)} mm ·{' '}
                  {topics.get(i.bcf_topic)?.status}
                  <small>{i.elements.join(' / ')}</small>
                </span>
              </Btn>
            ))}
          </div>
          {topic && (
            <>
              <h3>
                {topic.title} · {topic.status}
              </h3>
              <Decision
                key={topic.topic}
                topic={topic}
                save={async (data) =>
                  load(await request(endpoint, { ...data, checksum: reviews.checksum }))
                }
              />
            </>
          )}
          {error && <p role="alert">{error}</p>}
        </section>
      ) : (
        <p>No candidates found for the checked solids and clearance.</p>
      )}
    </div>
  )
}

function Takeoff({ record: r, request, inspect }) {
  const [filter, search] = useState(''),
    [selected, select] = useState(new Set())
  const available = r.elements.filter((e) => e.type !== 'space' && e.body_volume_m3 > 0)
  const shown = available.filter((e) =>
    [e.id, e.ifc_name, e.type, e.material].join(' ').toLowerCase().includes(filter.trim().toLowerCase()),
  )
  const total = available.reduce((v, e) => v + (selected.has(e.id) ? e.body_volume_m3 : 0), 0)
  function modify(items, include) {
    const next = new Set(selected)
    items.forEach((e) => (include ? next.add(e.id) : next.delete(e.id)))
    select(next)
  }
  return (
    <details className="takeoff">
      <summary>
        Quantities · {selected.size} of {available.length} solids selected
      </summary>
      <p>
        One unpriced line per selected solid{r.changes ? ' in the revised file' : ''}. Overlaps count in
        each solid. Check the scope before import. Spaces are excluded.
      </p>
      <input
        className="fam-input"
        type="search"
        aria-label="Find solids"
        placeholder="Filter by name, material or type"
        value={filter}
        onChange={(e) => search(e.target.value)}
      />
      <div className="row wrap">
        <Btn disabled={!shown.length} onClick={() => modify(shown, true)}>
          Select matches ({shown.length})
        </Btn>
        <Btn disabled={!selected.size} onClick={() => select(new Set())}>
          Clear all
        </Btn>
      </div>
      <div className="candidates">
        {shown.map((e) => (
          <div key={e.id} className="row">
            <label>
              <input
                className="fam-check"
                type="checkbox"
                checked={selected.has(e.id)}
                onChange={(evt) => modify([e], evt.target.checked)}
              />
              <span>
                {label(e)}
                <small>
                  {e.type} · {e.material || 'Unspecified'} ·{' '}
                  {e.body_volume_m3.toLocaleString('en-NZ', { maximumSignificantDigits: 9 })} m³
                </small>
              </span>
            </label>
            <Btn onClick={() => inspect(e.id)}>Inspect</Btn>
          </div>
        ))}
      </div>
      <Pair label={selected.size + ' selected · all filters'}>
        {total.toLocaleString('en-NZ', { maximumSignificantDigits: 9 })} m³
      </Pair>
      {selected.size > 1998 && <p role="alert">Select up to 1,998 solids per workbook.</p>}
      <StudyQuantities record={r} request={request} selected={[...selected]} />
    </details>
  )
}
