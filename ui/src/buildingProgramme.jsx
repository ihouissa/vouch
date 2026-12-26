import { useEffect, useRef, useState } from 'react'
import { Btn } from './kit'
import { BuildingProgress } from './buildingProgress'
import { Activities } from './views'
import { CalendarDelta, CalendarEditor } from './calendar'

const day = 86400000
const days = (a, b) => (Date.parse(b) - Date.parse(a)) / day
const dateAt = (start, n) => new Date(Date.parse(start) + n * day).toISOString().slice(0, 10)

function unsplit(record) {
  const groups = new Map()
  for (const t of record.tasks) {
    const id = t.group || t.id
    if (!groups.has(id))
      groups.set(id, { ...t, id, title: t.title.split(' / Zone')[0], parts: [], quantity: 0 })
    const row = groups.get(id)
    row.parts.push(...t.parts)
    row.quantity += t.quantity
  }
  return [...groups.values()]
}

function ZoneEditor({ groups, zones, update, busy, inspect }) {
  const options = groups.filter((t) => t.parts.length > 1)
  const [id, select] = useState(options[0]?.id)
  if (!options.length) return null
  const task = options.find((t) => t.id === id)
  const current = zones.find((z) => z.task === id)
  const others = zones.filter((z) => z.task !== id)
  function change(fields) {
    const item = {
      task: id,
      crew: task.crew + ' B',
      per_day: task.per_day,
      order: 'parallel',
      parts: [],
      ...current,
      ...fields,
    }
    update(item.parts.length ? [...others, item] : others)
  }
  return (
    <fieldset disabled={busy}>
      <h3>Work zones</h3>
      <p>
        Choose whole parts for zone B. Leave at least one in A. Zone A uses the activity group settings.
        Other activities wait for both zones.
      </p>
      <label>
        Split activity
        <select className="fam-input" value={id} onChange={(e) => select(e.target.value)}>
          {options.map((t) => (
            <option key={t.id} value={t.id}>
              {t.level} · {t.title}
              {zones.some((z) => z.task === t.id) ? ' · split' : ''}
            </option>
          ))}
        </select>
      </label>
      <div className="row wrap">
        {task.parts.map((k) => {
          const chosen = current?.parts.includes(k)
          return (
            <Btn
              key={k}
              aria-pressed={!!chosen}
              disabled={busy || (!chosen && current?.parts.length === task.parts.length - 1)}
              onClick={() =>
                change({
                  parts: chosen ? current.parts.filter((p) => p !== k) : [...(current?.parts || []), k],
                })
              }
            >
              {k} · {chosen ? 'B' : 'A'}
            </Btn>
          )
        })}
      </div>
      {current && (
        <>
          <div className="rateGrid">
            <label>
              Zone B crew
              <input
                className="fam-input"
                maxLength="60"
                value={current.crew}
                onChange={(e) => change({ crew: e.target.value })}
              />
            </label>
            <label>
              Zone B daily output ({task.metric.split('_').at(-1)})
              <input
                className="fam-input"
                type="number"
                min="0"
                step="any"
                value={current.per_day}
                onChange={(e) => change({ per_day: e.target.value })}
              />
            </label>
          </div>
          <label>
            Zone sequence
            <select
              className="fam-input"
              value={current.order}
              onChange={(e) => change({ order: e.target.value })}
            >
              <option value="parallel">Parallel if crews are available</option>
              <option value="A-B">A before B</option>
              <option value="B-A">B before A</option>
            </select>
          </label>
          <div className="row wrap">
            <Btn onClick={() => inspect(task.parts.filter((k) => !current.parts.includes(k)))}>
              Show zone A
            </Btn>
            <Btn onClick={() => inspect(current.parts)}>Show zone B</Btn>
            <Btn onClick={() => inspect(null)}>Restore model</Btn>
            <Btn
              onClick={() => {
                inspect(null)
                update(others)
              }}
            >
              Remove split
            </Btn>
          </div>
        </>
      )}
    </fieldset>
  )
}

function Links({ tasks, extra, set, busy }) {
  const [before, first] = useState(tasks[0].id),
    [after, second] = useState(tasks.at(-1).id)
  const choice = (value, update, label) => (
    <label>
      {label}
      <select
        className="fam-input"
        value={value}
        disabled={busy}
        onChange={(e) => update(e.target.value)}
      >
        {tasks.map((t) => (
          <option key={t.id} value={t.id}>
            {t.level} · {t.title}
          </option>
        ))}
      </select>
    </label>
  )
  return (
    <>
      <h3>Additional dependencies</h3>
      <p>Keep the standard sequence. Add work that must finish before another activity starts.</p>
      <div className="rateGrid">
        {choice(before, first, 'Finish first')}
        {choice(after, second, 'Then start')}
      </div>
      <Btn
        disabled={
          busy || before === after || extra.some((l) => l.before === before && l.after === after)
        }
        onClick={() => set([...extra, { before, after }])}
      >
        Add dependency
      </Btn>
      {extra.map((link, i) => (
        <div className="row wrap" key={link.before + ':' + link.after}>
          {link.before} → {link.after}
          <Btn disabled={busy} onClick={() => set(extra.filter((_, j) => i !== j))}>
            Remove
          </Btn>
        </div>
      ))}
    </>
  )
}

export function BuildingProgramme({ rev, editable, request, path, replay }) {
  const [head, latest] = useState(),
    [record, show] = useState(),
    [preview, review] = useState()
  const [extra, links] = useState([]),
    [busy, work] = useState(false),
    [error, fail] = useState('')
  const [when, date] = useState(''),
    [playing, play] = useState(false)
  const [editing, edit] = useState(false)
  const [zones, split] = useState([])
  const [cycle, space] = useState(0)
  const groups = record ? unsplit(record) : []
  const [progress, track] = useState(false)
  const panel = useRef(),
    chart = useRef()
  const base = path + '/' + rev + '/programme'
  const plan = preview || record
  const tasks = plan?.tasks.slice().sort((a, b) => a.end.localeCompare(b.end))
  const start = plan?.calendar.start
  const finish = plan?.end
  const comparison = plan?.comparison
  function seek(value) {
    date(value)
    replay(value ? new Set(tasks.filter((t) => t.end <= value).flatMap((t) => t.parts)) : null)
  }
  function jump(value) {
    play(false)
    seek(value)
  }
  useEffect(() => {
    if (!playing) return
    const next = tasks.find((t) => t.end > when)
    if (!next) {
      play(false)
      return
    }
    const timer = setTimeout(() => seek(next.end), 1100)
    return () => clearTimeout(timer)
  }, [playing, when, plan])
  async function run(action, arg) {
    work(true)
    fail('')
    jump('')
    try {
      let result
      if (action === 'load') result = await request(base + (arg ? '/' + arg : ''))
      else {
        const save = action === 'save'
        result = await request(path + '/programme', {
          rev,
          version: head.version,
          calendar: save ? preview.calendar : arg,
          extra: save ? preview.extra : extra,
          cycle: save ? preview.cycle : Number(cycle),
          zones: save
            ? preview.zones
            : zones.map((z) => ({ ...z, crew: z.crew.trim(), per_day: Number(z.per_day) })),
          checksum: save ? preview.checksum : null,
        })
        if (!save) {
          review(result)
          return
        }
      }
      if (action === 'save' || !arg) latest(result)
      links(result.extra)
      split(result.zones || [])
      space(result.cycle || 0)
      show(result)
      review(null)
      edit(false)
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
      if (action !== 'load')
        requestAnimationFrame(() => panel.current?.scrollIntoView({ block: 'start' }))
    }
  }
  return (
    <details
      ref={panel}
      onToggle={(e) => {
        if (!e.currentTarget.open) {
          jump('')
          track(false)
        } else if (!plan && !busy) run('load')
      }}
    >
      <summary>Construction programme and 3D playback</summary>
      {busy && <p role="status">Checking programme…</p>}
      {error && (
        <div role="alert" className="notice">
          {error} <Btn onClick={() => run('load')}>Reload programme</Btn>
        </div>
      )}
      {progress && (
        <BuildingProgress
          base={base}
          plan={record}
          editable={editable && record.version === head.version}
          request={request}
          replay={replay}
          close={() => {
            track(false)
            jump('')
          }}
        />
      )}
      {plan && !progress && (
        <>
          <div className="row wrap">
            <strong>
              {preview ? 'Preview · ' : ''}R{rev} · {plan.version ? 'P' + plan.version : 'Draft'} ·{' '}
              {start} to {finish}
            </strong>
            {!preview && !editing && head.version > 1 && (
              <select
                className="fam-input"
                aria-label="Programme version"
                value={record.version}
                disabled={busy}
                onChange={(e) => run('load', e.target.value)}
              >
                {Array.from({ length: head.version }, (_, i) => (
                  <option key={i} value={head.version - i}>
                    P{head.version - i}
                    {i === 0 ? ' · Latest' : ''}
                  </option>
                ))}
              </select>
            )}
          </div>
          {comparison && (
            <p>
              Finish change from R{comparison.rev}{' '}
              {comparison.version ? 'P' + comparison.version : 'draft'} ({comparison.end}) ·{' '}
              {comparison.calendar_days} calendar days
            </p>
          )}
          {!plan.version && comparison && (
            <p className="notice">
              {plan.inherited
                ? 'Uses the previous calendar and outputs.'
                : 'The previous calendar could not be used. Check the sample outputs.'}{' '}
              Review the new quantities and set up zones and dependencies again.
            </p>
          )}
          <div className="row wrap">
            <Btn
              onClick={() => {
                if (!playing && (!when || when === finish)) seek(tasks[0].end)
                play(!playing)
              }}
            >
              {playing ? 'Pause' : 'Play sequence'}
            </Btn>
            <Btn disabled={!when} onClick={() => jump('')}>
              Show full model
            </Btn>
            {!preview && !editing && record.version > 0 && (
              <Btn
                disabled={busy}
                onClick={() => {
                  jump('')
                  track(true)
                }}
              >
                Compare site progress
              </Btn>
            )}
            {when && (
              <strong>
                {when} · {tasks.filter((t) => t.end <= when).length} of {tasks.length} activities
                complete
              </strong>
            )}
          </div>
          <input
            aria-label="Programme day"
            type="range"
            min="0"
            max={days(start, finish)}
            value={when ? days(start, when) : days(start, finish)}
            onChange={(e) => jump(dateAt(start, Number(e.target.value)))}
          />
          {when && (
            <p>
              Working today ·{' '}
              {tasks
                .filter((t) => t.shifts.includes(when))
                .map((t) => t.level + ' ' + t.title)
                .join(', ') || 'No shifts'}
              . The model shows completed work only.
            </p>
          )}
          <details ref={chart}>
            <summary>Activities, quantities and critical path</summary>
            <Activities
              study={{ programme: plan }}
              tasks={tasks}
              focus={(i) => {
                jump(tasks[i].end)
                chart.current.open = false
                panel.current
                  .closest('.buildingView')
                  .querySelector('.bimCanvas')
                  .scrollIntoView({ block: 'start' })
              }}
            />
          </details>
          {plan.extra.length > 0 && (
            <p>Additional links · {plan.extra.map((l) => l.before + ' → ' + l.after).join(', ')}</p>
          )}
          {plan.cycle > 0 && (
            <p>
              Minimum floor cycle · {plan.cycle} site working days between slab starts. Draft scheduling
              files include a separate start milestone for each cycle.
            </p>
          )}
          {plan.zones?.map((z) => (
            <p key={z.task}>
              {z.task} ·{' '}
              {z.order === 'parallel' ? 'Parallel if available' : z.order.replace('-', ' before ')} ·
              Zone B · {z.crew} · {z.per_day}/day · {z.parts.join(', ')}
            </p>
          ))}
          <p>{plan.warning}</p>
          {preview && (
            <>
              <CalendarDelta
                before={{ programme: record }}
                after={{ programme: preview, diff: { calendar_days: days(record.end, preview.end) } }}
              />
              <div className="row wrap">
                <Btn className="primary" disabled={busy} onClick={() => run('save')}>
                  Save programme P{preview.version}
                </Btn>
                <Btn
                  disabled={busy}
                  onClick={() => {
                    jump('')
                    review(null)
                    fail('')
                  }}
                >
                  Return to edits
                </Btn>
              </div>
            </>
          )}
          {editable && record.version === head.version && (
            <div hidden={!!preview}>
              {!editing ? (
                <Btn disabled={busy} onClick={() => edit(true)}>
                  Edit calendar and dependencies
                </Btn>
              ) : (
                <>
                  {groups.filter((t) => t.stage === 'slab').length > 1 && (
                    <>
                      <label>
                        Minimum floor cycle (site working days)
                        <input
                          className="fam-input"
                          type="number"
                          min="0"
                          max="365"
                          step="1"
                          value={cycle}
                          disabled={busy}
                          onChange={(e) => space(e.target.value)}
                        />
                      </label>
                      <p>
                        Use zero for no minimum. The interval starts with the last slab zone to start on
                        the lower floor. Site closures extend the cycle. Earlier work and crew
                        availability can delay the next slab.
                      </p>
                    </>
                  )}
                  <ZoneEditor
                    groups={groups}
                    zones={zones}
                    update={(next) => {
                      jump('')
                      split(next)
                    }}
                    busy={busy}
                    inspect={(ids) => {
                      jump('')
                      if (ids) {
                        replay(new Set(ids))
                        panel.current
                          .closest('.buildingView')
                          .querySelector('.bimCanvas')
                          .scrollIntoView({ block: 'start' })
                      }
                    }}
                  />
                  {groups.length > 1 && <Links tasks={groups} extra={extra} set={links} busy={busy} />}
                  <CalendarEditor
                    study={{ programme: { ...record, tasks: groups } }}
                    additionalCrews={zones.map((z) => z.crew)}
                    busy={busy}
                    preview={(_, cal) => run('preview', cal)}
                  />
                  <Btn
                    disabled={busy}
                    onClick={() => {
                      jump('')
                      split(record.zones || [])
                      space(record.cycle || 0)
                      links(record.extra)
                      edit(false)
                      fail('')
                    }}
                  >
                    Cancel programme edits
                  </Btn>
                </>
              )}
            </div>
          )}
          {!preview && record.version > 0 && (
            <>
              <div className="row wrap">
                {Object.entries({
                  'activities.csv': 'Activity list',
                  'project.xml': 'Project XML',
                  'activities.xer': 'P6 XER',
                  'programme.json': 'Full programme',
                }).map(([file, name]) => (
                  <a key={file} download href={'/api/' + base + '/' + record.version + '/' + file}>
                    {name}
                  </a>
                ))}
              </div>
              <small>
                Draft exchange files. XER omits crew calendars and exceptions. Check dates after import.
              </small>
            </>
          )}
        </>
      )}
    </details>
  )
}
