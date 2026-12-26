import { useState } from 'react'
import { Check, FileSearch, ChevronRight } from 'lucide-react'
import { Btn } from './kit'
import { title, val, money, num, Pair } from './views'

export function Decisions({ study: s, openSheet }) {
  if (!Object.keys(s.selected).length) return null
  return (
    <section>
      <h3>Source decisions</h3>
      {Object.entries(s.selected).map(([key, mark]) => (
        <div key={key}>
          <Btn className="source" onClick={() => openSheet(mark)}>
            <span>
              {title(key)}
              <small>
                {mark.sheet} · Rev {mark.revision} · Page {mark.page}
              </small>
            </span>
            <strong>{val(key, mark.value)}</strong>
            <ChevronRight />
          </Btn>
          <p>{s.decisions[key].reason}</p>
          {key in s.edits && <p>Design edit now uses {val(key, s.edits[key])}.</p>}
        </div>
      ))}
    </section>
  )
}

export function ConflictReview({ study: s, inspect, preview, busy }) {
  const [choices, change] = useState(s.decisions)
  const keys = Object.keys(s.conflicts)
  const ready = keys.every((k) => choices[k]?.index != null && choices[k]?.reason?.trim())
  function update(k, patch) {
    change((old) => ({ ...old, [k]: { ...old[k], ...patch } }))
  }
  return (
    <>
      <h2>Review conflicting drawings</h2>
      <p>
        Select the source to use for each value. The model and exports stay on hold until you save a
        decision.
      </p>
      {keys.map((k) => (
        <section key={k}>
          <h3>{title(k)}</h3>
          {s.conflicts[k].map((m, i) => (
            <div className="candidate" key={i}>
              <label>
                <input
                  className="fam-radio"
                  type="radio"
                  name={k}
                  checked={choices[k]?.index === i}
                  onChange={() => {
                    update(k, { value: m.value, index: i })
                    inspect(m, false)
                  }}
                />
                <span>
                  <strong>{val(k, m.value)}</strong> · {m.sheet} · Rev {m.revision}
                  <small>
                    {m.text} · Page {m.page}
                  </small>
                </span>
              </label>
              <Btn
                icon={FileSearch}
                label={'View ' + m.sheet + ' source for ' + title(k)}
                onClick={() => inspect(m, true)}
              />
            </div>
          ))}
          <label className="reason">
            Reason for {title(k).toLowerCase()}
            <textarea
              className="fam-input"
              rows={2}
              value={choices[k]?.reason || ''}
              maxLength={500}
              onChange={(e) => update(k, { reason: e.target.value })}
              placeholder="Why does this source apply?"
            />
          </label>
          {k in s.edits && (
            <div className="notice">
              The current design edit overrides this source with {val(k, s.edits[k])}.
            </div>
          )}
        </section>
      ))}
      <div className="actions">
        <Btn className="primary" disabled={!ready || busy} onClick={() => preview('resolve', choices)}>
          Preview model
        </Btn>
      </div>
    </>
  )
}

export function SheetChanges({ before, after }) {
  const changes = after.documents.filter(
    (d) =>
      d.state === 'active' &&
      !before.documents.some((o) => o.hash === d.hash && o.page === d.page && o.state === 'active'),
  )
  if (!changes.length) return null
  return (
    <section>
      <h3>Revised sources</h3>
      {changes.map((d, i) => {
        const prior = before.documents.find((o) => o.sheet === d.sheet && o.state === 'active')
        return (
          <Pair key={i} label={d.sheet}>
            {prior ? 'Rev ' + prior.revision + ' → ' : ''}Rev {d.revision}
          </Pair>
        )
      })}
      {Object.keys(before.edits).length > 0 && (
        <p>
          {Object.keys(after.edits).length
            ? 'Existing design edits retained.'
            : 'Existing design edits removed.'}
        </p>
      )}
    </section>
  )
}

export function AvailabilityReview({ before, after, busy, apply, cancel }) {
  return (
    <>
      <h2>{after.model ? 'Review rebuilt model' : 'Model on hold'}</h2>
      <SheetChanges before={before} after={after} />
      {after.model ? (
        <section>
          <Pair label="Floor area">{num(after.model.totals.slab_m2)} m²</Pair>
          <Pair label="Slab volume">{num(after.model.totals.slab_m3)} m³</Pair>
          <Pair label={after.customRates ? 'Project estimate' : 'Sample estimate'}>
            {money(after.bill.total)}
          </Pair>
          {Object.entries(after.selected).map(([k, m]) => (
            <div key={k}>
              <Pair label={title(k)}>
                {val(k, m.value)} · {m.sheet}
              </Pair>
              <p>{after.decisions[k].reason}</p>
            </div>
          ))}
        </section>
      ) : (
        <>
          <p>
            Saving this revision will put calculations and exports on hold. Resolve the conflicts or
            restore a saved revision to continue.
          </p>
          {after.issues.map((issue) => (
            <p key={issue}>{issue}</p>
          ))}
        </>
      )}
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
