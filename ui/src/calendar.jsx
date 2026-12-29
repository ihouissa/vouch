import { useEffect, useState } from 'react'
import { Btn } from './kit'
import { calendarCells, calendarFrom, stageCell, toggleWorkday, workdaysOf } from './programmeDraft'
import { tabKey } from './projectChat'
import { editCell, keepDraft, readDraft, withEdits } from './rateDraft'
import { Pair, num, title } from './views'

const names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const weekdays = (days) => days.map((i) => names[i]).join(' ')
const unit = (metric) => metric.split('_').at(-1).replace('3', '³').replace('2', '²')
const storage = () => sessionStorage
const draftKey = (project) => tabKey('programme', project)
export const forgetProgramme = (project) => keepDraft(storage, draftKey(project), {})

export function CalendarEditor({ study: s, preview, busy, additionalCrews = [] }) {
  const initial = s.programme.calendar
  const base = calendarCells(initial)
  // Only a study has an id. The office programme keeps its edits open during a preview.
  const [draft] = useState(() => (s.id ? readDraft(storage, draftKey(s.id), base).edits : {}))
  const [edits, update] = useState(draft)
  useEffect(() => {
    if (s.id) keepDraft(storage, draftKey(s.id), edits)
  }, [s.id, edits])
  const cells = withEdits(base, edits)
  const { start, source, holidays } = cells.plan
  const days = workdaysOf(cells)
  const off = cells.off
  const set = (group, field, value) => update(editCell(base, edits, group, field, value))
  const edited = Object.keys(edits).length > 0
  const stages = Object.keys(initial.resources)
  const crews = [
    ...new Set(
      [...stages.map((k) => cells[stageCell(k)].crew), ...additionalCrews]
        .map((crew) => crew.trim())
        .filter(Boolean),
    ),
  ]
  const orphan = Object.keys(off).filter((crew) => off[crew] && !crews.includes(crew))
  const [stage, choose] = useState(stages[0])
  const group = cells[stageCell(stage)]
  const tasks = s.programme.tasks.filter((t) => t.stage === stage)
  const measure = unit(
    tasks[0]?.metric ||
      {
        anchors: 'each',
        plates: 'each',
        frame: 'kg',
        walls: 'm2',
        roof: 'm2',
        partition: 'm2',
        ceiling: 'm2',
        door: 'each',
        window: 'each',
      }[stage] ||
      'm3',
  )
  return (
    <div className="rateEditor">
      <p>
        Current basis · {initial.source || 'Sample calendar and daily outputs'}. Review all inherited
        values before saving.
      </p>
      <label>
        Start date
        <input
          className="fam-input"
          type="date"
          value={start}
          disabled={busy}
          onChange={(e) => set('plan', 'start', e.target.value)}
        />
      </label>
      <p>Working days</p>
      <div className="row wrap weekdays">
        {names.map((name, i) => (
          <Btn
            key={i}
            disabled={busy}
            aria-pressed={days.includes(i)}
            onClick={() => set('plan', 'workdays', toggleWorkday(cells, i))}
          >
            {name}
          </Btn>
        ))}
      </div>
      <label>
        Site days off
        <input
          className="fam-input"
          value={holidays}
          disabled={busy}
          onChange={(e) => set('plan', 'holidays', e.target.value)}
        />
      </label>
      <p>Enter days off as YYYY-MM-DD, separated by commas. Leave empty for none.</p>
      <label>
        Activity group
        <select
          className="fam-input"
          value={stage}
          disabled={busy}
          onChange={(e) => choose(e.target.value)}
        >
          {stages.map((k) => (
            <option key={k} value={k}>
              {s.programme.tasks.find((t) => t.stage === k)?.title || title(k)}
            </option>
          ))}
        </select>
      </label>
      <div className="rateGrid">
        <label>
          Crew name
          <input
            className="fam-input"
            value={group.crew}
            disabled={busy}
            maxLength={60}
            onChange={(e) => set(stageCell(stage), 'crew', e.target.value)}
          />
        </label>
        <label>
          Daily output ({measure})
          <input
            className="fam-input"
            type="number"
            step="any"
            min="0"
            disabled={busy}
            value={group.per_day}
            onChange={(e) => set(stageCell(stage), 'per_day', e.target.value)}
          />
        </label>
      </div>
      <p>
        {num(tasks.reduce((sum, t) => sum + t.quantity, 0))} {measure} across {tasks.length} activities.
        Each activity takes whole shifts. A shared crew works on one activity at a time.
      </p>
      {[...crews, ...orphan].map((crew) => (
        <label key={crew}>
          {crew} days off {orphan.includes(crew) && '· Reassign or clear'}
          <input
            className="fam-input"
            disabled={busy}
            value={Object.hasOwn(off, crew) ? off[crew] : ''}
            onChange={(e) => set('off', crew, e.target.value)}
          />
        </label>
      ))}
      <label>
        Programme source
        <input
          className="fam-input"
          disabled={busy}
          maxLength={120}
          value={source}
          onChange={(e) => set('plan', 'source', e.target.value)}
        />
      </label>
      {s.id && edited && (
        <div className="row wrap unsaved">
          <small>Unsaved edits stay in this browser tab.</small>
          <Btn className="text" disabled={busy} onClick={() => update({})}>
            Clear edits
          </Btn>
        </div>
      )}
      <Btn
        className="primary"
        disabled={busy || !start || !days.length || !source.trim() || orphan.length > 0}
        onClick={() => preview('programme', calendarFrom(cells))}
      >
        Preview programme
      </Btn>
      {s.customProgramme && (
        <Btn disabled={busy} onClick={() => preview('programme', null)}>
          Preview sample programme
        </Btn>
      )}
    </div>
  )
}

export function CalendarDelta({ before, after }) {
  const a = before.programme.calendar,
    b = after.programme.calendar
  const setting = (label, x, y) =>
    x !== y && (
      <Pair key={label} label={label}>
        {x || 'None'} → {y || 'None'}
      </Pair>
    )
  const prior = new Map(before.programme.tasks.map((t) => [t.id, t]))
  return (
    <section>
      <h3>Programme changes</h3>
      {setting('Source', a.source || 'Sample', b.source || 'Sample')}
      {setting('Start', a.start, b.start)}
      {setting('Working days', weekdays(a.workdays), weekdays(b.workdays))}
      {setting('Site days off', a.holidays.join(', '), b.holidays.join(', '))}
      {[...new Set([...Object.keys(a.crew_holidays), ...Object.keys(b.crew_holidays)])].map((k) =>
        setting(k + ' days off', a.crew_holidays[k]?.join(', '), b.crew_holidays[k]?.join(', ')),
      )}
      {Object.keys(b.resources).map((k) => {
        const display = (r) => r.crew + ' · ' + r.per_day + '/day'
        return setting(title(k), display(a.resources[k]), display(b.resources[k]))
      })}
      <Pair label="Finish change">{after.diff.calendar_days} calendar days</Pair>
      <details>
        <summary>Review activity dates and shifts</summary>
        {before.programme.tasks
          .filter((t) => !after.programme.tasks.some((a) => a.id === t.id))
          .map((t) => (
            <p key={t.id}>{t.id} · Removed</p>
          ))}
        {after.programme.tasks.map((t) => {
          const show = (r) =>
            r
              ? r.start +
                ' – ' +
                r.end +
                ' · ' +
                r.duration +
                ' shifts · ' +
                (r.critical ? 'critical' : r.float_days + ' float')
              : 'Added'
          return (
            <p key={t.id}>
              <strong>{t.id}</strong>
              <br />
              {show(prior.get(t.id))}
              <br />→ {show(t)}
            </p>
          )
        })}
      </details>
    </section>
  )
}
