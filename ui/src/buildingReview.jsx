import { useState } from 'react'
import { Btn } from './kit'

const descriptions = {
  submit: 'Submitted',
  question: 'Question',
  resolve: 'Resolved',
  return: 'Changes requested',
  accept: 'Accepted for study',
  reopen: 'Reopened',
}

export function BuildingReview({ request, path, rev, editable, part, choose, mark }) {
  const [record, show] = useState(),
    [action, select] = useState(''),
    [question, refer] = useState('')
  const [author, sign] = useState(''),
    [source, note] = useState(''),
    [error, fail] = useState(''),
    [busy, work] = useState(false)
  const base = path + '/' + rev + '/review'
  const [through, version] = useState(0)
  const issue = (n) =>
    typeof n === 'number' ? record.history[n - 1] : record.inherited.find((i) => i.ref === n)
  async function load(save) {
    work(true)
    fail('')
    try {
      const data = save
        ? {
            seq: record.history.length,
            action,
            author: author.trim(),
            source: source.trim(),
            mark: action === 'question' ? mark : null,
            part: action === 'question' && part ? part : null,
            question:
              action === 'resolve' ? (question.startsWith('R') ? question : Number(question)) : null,
          }
        : undefined
      const result = await request(base, data)
      show(result)
      version(result.history.length)
      select('')
      refer('')
      if (save) {
        note('')
        sign('')
      }
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  return (
    <details
      onToggle={(e) => {
        if (e.currentTarget.open && !record && !busy) load(false)
      }}
    >
      <summary>
        Design review · R{rev}
        {record ? ' · ' + record.status : ''}
      </summary>
      {busy && <p role="status">Checking review…</p>}
      {error && (
        <p className="notice" role="alert">
          {error}{' '}
          <Btn disabled={busy} onClick={() => load(false)}>
            Reload review
          </Btn>
        </p>
      )}
      {record && (
        <>
          <p>{record.warning}</p>
          <strong>
            {record.status} · {record.pending.length} open questions
          </strong>
          {record.submitter && <p>Submitted by {record.submitter}</p>}
          {!record.history.length && record.inherited.length > 0 && (
            <div className="notice">
              <strong>Submission will carry forward unresolved items</strong>
              {record.inherited.map((e) => (
                <p key={e.ref}>
                  {e.ref} · {e.part || 'Whole model'} · {e.source}
                </p>
              ))}
            </div>
          )}
          {record.pending.map((n) => {
            const item = issue(n)
            return (
              <div key={n} className="floorCut">
                <p>
                  #{n} · {item.author} · {item.source}
                </p>
                <div className="row wrap">
                  {item.rev !== rev && (
                    <small>
                      Earlier R{item.rev} · {item.part || 'Whole model'} · Check against this revision
                    </small>
                  )}
                  {item.rev === rev && item.part && (
                    <Btn onClick={() => choose(item.part, item.mark, true)}>Locate {item.part}</Btn>
                  )}
                  {editable && (
                    <Btn
                      disabled={busy}
                      onClick={() => {
                        select('resolve')
                        refer(String(n))
                      }}
                    >
                      Respond to #{n}
                    </Btn>
                  )}
                </div>
              </div>
            )
          })}
          {editable && (
            <fieldset disabled={busy}>
              <div className="rateGrid">
                <label>
                  Review action
                  <select className="fam-input" value={action} onChange={(e) => select(e.target.value)}>
                    <option value="">Choose action</option>
                    {Object.entries(record.actions).map(([value, label]) => (
                      <option key={value} value={value}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Reviewer name
                  <input
                    className="fam-input"
                    maxLength={80}
                    value={author}
                    onChange={(e) => sign(e.target.value)}
                  />
                </label>
              </div>
              {action === 'question' && (
                <p>
                  About {part || 'the whole model'}.{' '}
                  {mark
                    ? 'The marked point and camera view will be attached.'
                    : 'Pick a surface in 3D to attach a point and camera view.'}
                </p>
              )}
              {action === 'resolve' && (
                <label>
                  Question to resolve
                  <select className="fam-input" value={question} onChange={(e) => refer(e.target.value)}>
                    <option value="">Select an open question</option>
                    {record.pending.map((n) => (
                      <option key={n} value={n}>
                        #{n} · {issue(n).source}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {action === 'accept' && (
                <p>
                  A different reviewer must record the decision. Acceptance applies to internal study
                  only.
                </p>
              )}
              <label>
                Review note and basis
                <input
                  className="fam-input"
                  maxLength={500}
                  value={source}
                  onChange={(e) => note(e.target.value)}
                />
              </label>
              <Btn
                className="primary"
                disabled={
                  busy ||
                  !action ||
                  !author.trim() ||
                  !source.trim() ||
                  (action === 'resolve' && !question)
                }
                onClick={() => load(true)}
              >
                {record.actions[action] || 'Record decision'}
              </Btn>
            </fieldset>
          )}
          {!!record.history.length && (
            <>
              <div className="row wrap">
                <label>
                  Review through
                  <select
                    className="fam-input"
                    disabled={busy}
                    value={through}
                    onChange={(e) => version(Number(e.target.value))}
                  >
                    {record.history
                      .slice()
                      .reverse()
                      .map((e) => (
                        <option key={e.seq} value={e.seq}>
                          #{e.seq} · {descriptions[e.action]}
                        </option>
                      ))}
                  </select>
                </label>
                {['pdf', 'docx', 'json'].map((ext) => (
                  <a key={ext} download href={'/api/' + base + '/' + through + '/report.' + ext}>
                    Draft {ext.toUpperCase()}
                  </a>
                ))}
              </div>
              <details>
                <summary>Decision history</summary>
                {record.history
                  .slice()
                  .reverse()
                  .map((e) => (
                    <p key={e.seq}>
                      <strong>
                        #{e.seq} · {descriptions[e.action]} {e.question ? '#' + e.question : ''}
                      </strong>{' '}
                      · {e.author} · {new Date(e.created).toLocaleString()}
                      <br />
                      {e.source}{' '}
                      {e.part && (
                        <Btn className="text" onClick={() => choose(e.part, e.mark, true)}>
                          {e.part}
                        </Btn>
                      )}
                    </p>
                  ))}
              </details>
            </>
          )}
        </>
      )}
    </details>
  )
}
