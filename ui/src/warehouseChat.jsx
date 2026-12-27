import { FileDown } from 'lucide-react'
import { ProjectChat, SchemeSwitcher } from './projectChat'
import {
  amount,
  clean,
  evidenceQuestion,
  sourceDecision,
  measured,
  warehouseReply,
  buildRequest,
  lastReply,
  comparison,
  optionIndex,
  warehouseEdits,
  rankOptions,
} from './conversation'
import { Btn } from './kit'
import { State } from './family/react'
import { finish, num, title, val } from './views'
import { Cite } from './cite'

function Evidence({ reply, current, locked, study, openSheet, submit }) {
  const { field, label, modelValue, matches, count } = reply
  return (
    <>
      {modelValue != null && (
        <p>
          Model · {title(label)} ·{' '}
          {field === 'thickness' ? num(modelValue * 1000) + ' mm' : val(field, modelValue)}
        </p>
      )}
      {matches.map((hit, i) => (
        <section className="chatEvidence" key={i}>
          <small>
            {hit.name} · {hit.location} · {hit.role}
            {hit.revision && ' · Rev ' + hit.revision}
            {hit.method === 'ocr' && ' · Scanned text, check the original'}
          </small>
          <p>“{hit.text}”</p>
          {hit.agrees != null && (
            <State tone={hit.agrees ? 'ok' : 'soon'}>
              {hit.agrees ? 'Matches model' : 'Differs from model'}
            </State>
          )}
          {hit.warning && <p>{hit.warning}</p>}
          {current && hit.sheet && (
            <Btn className="chatLink" disabled={locked} onClick={() => openSheet(hit)}>
              Open {hit.sheet}
            </Btn>
          )}
          {current && hit.canPreview && (
            <Cite
              entry={hit}
              file={hit.hash}
              index={hit.index}
              study={study}
              busy={locked}
              preview={(_, citation) =>
                submit('Preview ' + hit.name + ' · ' + hit.location + ' — ' + citation.reason, {
                  citation,
                })
              }
            />
          )}
        </section>
      ))}
      {count > matches.length && (
        <small>
          Showing {matches.length} of {count} matches. Check the full pack for the rest.
        </small>
      )}
    </>
  )
}

const labels = {
  'drawings.pdf': 'Drawing set · PDF',
  'soq.xlsx': 'Quantities · XLSX',
  'project.xml': 'Project · XML',
  'activities.xer': 'Primavera · XER',
  'review.zip': 'Review package · ZIP',
}
export function WarehouseChat({
  study,
  pending,
  panelOpen,
  preview,
  save,
  cancel,
  upload,
  selected,
  pick,
  openSheet,
  switchTab,
  office,
  request,
  setView,
  schemeHost,
  choose,
  ...props
}) {
  const { rev, id, model } = study
  const after = pending?.result
  async function send(message, thread, files, clicked, references) {
    if (files.length) {
      if (pending) throw new Error('Save or discard the preview before starting another study.')
      const question = evidenceQuestion(message)
      if (!buildRequest(message) && !question)
        throw new Error('Ask to build a warehouse model or ask a question about these documents.')
      await upload(files, false, message, references, question)
      return { summary: 'Opened the drawings as a separate study.' }
    }
    const citation = clicked?.citation || (!clicked && sourceDecision(message, lastReply(thread, rev)))
    if (citation) {
      if (pending) throw new Error('Save or discard the current preview first.')
      const result = await preview('cite', citation, undefined, true)
      const { diff } = result
      const source = Object.values(result.citations).find(
        (s) => s.file === citation.file && s.index === citation.index,
      )
      const changes = result.bill.rows.flatMap(({ metric, label, quantity, unit }) => {
        const before = model.totals[metric]
        if (before == null || before === quantity) return []
        const suffix = unit.replace('m3', 'm³').replace('m2', 'm²')
        const cost = diff.cost_items?.[metric]
        return [
          [
            label,
            num(before) +
              ' → ' +
              num(quantity) +
              ' ' +
              suffix +
              (cost == null ? '' : ' · ' + amount(cost)),
          ],
        ]
      })
      return {
        summary: 'Source preview · R' + rev + ' → R' + result.rev,
        preview: result.checksum,
        basis: source.name + ' · ' + source.location + ' · ' + source.text,
        rows: [
          ...changes,
          ['Estimate change', amount(diff.cost)],
          ['Finish', finish(study) + ' → ' + finish(result)],
        ],
        note: (result.customRates ? 'Project rates' : 'Sample rates') + ' · ' + result.bill.scope,
      }
    }
    const q = clean(message)
    const drawing = q.match(/^(?:show|open|view) (?:sheet |drawing )?([a-z]{1,4}-?[0-9]{1,5})$/)
    if (drawing && !pending) {
      const code = drawing[1].toUpperCase()
      const found = study.documents.filter((d) => d.sheet === code && d.state === 'active')
      if (Object.hasOwn(study.sheets, code)) choose({ code })
      else if (found.length === 1) choose({ index: study.documents.indexOf(found[0]) })
      else throw new Error('Choose one available source sheet or generated drawing in Drawings.')
      switchTab('Drawings')
      return { summary: 'Opened ' + code + '.' }
    }
    const choices = comparison(thread, rev)
    const ranked = rankOptions(q, choices)
    if (ranked) return ranked
    const index = optionIndex(q)
    const option = clicked || (index !== null ? choices?.[index] : null)
    if (index !== null && !option)
      throw new Error('Choose an option from a comparison on this revision.')
    if (option && pending && !choices?.some((c) => c.checksum === after.checksum))
      throw new Error('Save or discard the preview before choosing another option.')
    if (
      (after || study).model &&
      /^(?:show|open|switch to|reset) (?:the )?(?:cladding|structure|top view|end view|3d view|model)$/.test(
        q,
      )
    ) {
      const target = q.replace(/^(?:show|open|switch to|reset) (?:the )?/, '')
      switchTab('Model')
      setView({ target })
      pick(null)
      return { summary: 'Showing the ' + target + '.' }
    }
    if (pending && !option) {
      if (
        after.model &&
        (measured(q) ||
          /^(?:show (?:the )?(?:drawings|plans|estimate|programme)|how much (?:slab |pad )?concrete(?: do we need| is in the slabs?)?|show quantities)$/.test(
            q,
          ))
      ) {
        const reply = warehouseReply(after, q, null, null)
        if (reply.view) switchTab(reply.view)
        return {
          ...reply,
          preview: after.checksum,
          summary: 'Preview · ' + reply.summary,
          sources: [],
          files: [],
        }
      }
      if (/^(?:discard|cancel)(?: preview| changes)?$/.test(q)) {
        cancel()
        return { summary: 'Discarded the preview. R' + rev + ' is unchanged.' }
      }
      if (/^(save|apply)( the)?( change| changes| revision| preview)?$/.test(q)) {
        await save(true)
        return { summary: 'Saved R' + after.rev + '.' }
      }
      if (
        /^(?:what (?:does|will|would) (?:this|it|that) cost|check cost and dates|show the impact)$/.test(
          q,
        ) &&
        after.model &&
        study.model
      ) {
        const prior = lastReply(thread, rev)
        if (prior?.preview === after.checksum && prior.metrics) {
          const reply = warehouseReply(after, q, null, prior)
          return { ...reply, preview: after.checksum, summary: 'Preview · ' + reply.summary, files: [] }
        }
        return {
          summary: 'Preview compared with R' + rev + '.',
          rows: [
            ['Measured work', amount(after.bill.total)],
            ['Estimate change', amount(after.diff.cost)],
            ['Finish', finish(after)],
          ],
          note: after.bill.scope,
        }
      }
      throw new Error('Review, save or discard the preview first.')
    }
    const edits = study.model && warehouseEdits(q)
    if (edits) {
      const result = await request(id + '/studies', {
        kind: 'options',
        source: 'Project chat R' + rev,
        inputs: { edits },
        checksum: study.checksum,
      })
      const [base, ...cases] = result.cases
      const alternatives = cases.map(({ name, edit, total, delta, finish, checksum }) => ({
        name,
        edit,
        total,
        delta,
        finish,
        checksum,
      }))
      switchTab('Model')
      return {
        summary: 'Compared ' + cases.length + ' designs with R' + rev + '.',
        alternatives,
        study: result.id,
        rows: [
          ['Base', amount(base.total)],
          ['Planned finish', base.finish],
        ],
        note: result.scope,
      }
    }
    const previous = lastReply(thread, rev)
    const prior = previous?.preview ? null : previous
    const question = !option && evidenceQuestion(message, prior)
    if (question) return request(id + '/evidence', { question, rev })
    const next =
      prior?.metrics?.some((k) => ['slab_m3', 'pads_m3'].includes(k)) &&
      q.match(/^(?:and|how about|what about|just|only) (?:the )?(pads?|slabs?)(?: only)?$/)
    const reply =
      option ||
      warehouseReply(
        study,
        next ? 'How much ' + (next[1].startsWith('pad') ? 'pad' : 'slab') + ' concrete' : message,
        selected,
        prior,
      )
    if (reply.view) switchTab(reply.view)
    if (!reply.edit) return reply
    const op = ['undo', 'redo'].includes(reply.edit) ? reply.edit : 'edit'
    const result = await preview(op, op === 'edit' ? reply.edit : undefined, option?.checksum, true)
    if (!result.model || !study.model) return { summary: 'Check the drawing decisions before saving.' }
    const diff = result.diff
    return {
      summary:
        'Preview calculated from R' +
        rev +
        '. ' +
        diff.added.length +
        ' parts added, ' +
        diff.changed.length +
        ' changed and ' +
        diff.removed.length +
        ' removed.',
      rows: [
        ['Floor area', num(result.model.totals.slab_m2) + ' m²'],
        ['Slab concrete', num(result.model.totals.slab_m3) + ' m³'],
        ['Estimate change', amount(diff.cost)],
        ['Finish', finish(result)],
      ],
      note: (result.customRates ? 'Project rates' : 'Sample rates') + ' · ' + diff.wind,
    }
  }
  function render(reply, version, locked, submit) {
    return (
      <>
        <strong>{reply.summary}</strong>
        {reply.rows?.length > 0 && (
          <div className="table">
            <table>
              <tbody>
                {reply.rows.map(([label, value], i) => (
                  <tr key={i}>
                    <td>{label}</td>
                    <td>{value}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {reply.alternatives && (
          <>
            <div className="table schemeTable">
              <table>
                <thead>
                  <tr>
                    <th>Option</th>
                    <th>Change NZD</th>
                    <th>Finish</th>
                  </tr>
                </thead>
                <tbody>
                  {reply.alternatives.map((item) => (
                    <tr key={item.name}>
                      <td>
                        <Btn
                          disabled={locked || version !== rev || !!pending}
                          onClick={() => submit('Preview option ' + item.name, item)}
                        >
                          {item.name} · {item.edit}
                        </Btn>
                      </td>
                      <td>
                        {item.delta > 0 ? '+' : ''}
                        {amount(item.delta).slice(4)}
                      </td>
                      <td>{item.finish}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <a download href={'/api/' + id + '/studies/' + reply.study + '/review.zip'}>
              Comparison and drawings · ZIP
            </a>
          </>
        )}
        {reply.matches && (
          <Evidence
            {...{ reply, locked, study, openSheet, submit }}
            current={version === rev && !pending}
          />
        )}
        {reply.basis && <p>{reply.basis}</p>}
        {reply.note && <p>{reply.note}</p>}
        {version === rev &&
          !pending &&
          [...new Set(reply.sources)].map((k) => {
            const fact = study.selected[k] || study.facts[k]?.[0]
            return (
              fact && (
                <Btn className="chatLink" key={k} onClick={() => openSheet(fact)}>
                  {fact.sheet} · {title(k)}
                  {k in study.edits ? ' (edited)' : ''}
                </Btn>
              )
            )
          })}
        {reply.files?.map((f) => (
          <a key={f} download href={'/api/' + id + '/' + version + '/' + f}>
            <FileDown />
            {labels[f]}
          </a>
        ))}
      </>
    )
  }
  function controls(thread, submit, locked) {
    return (
      <SchemeSwitcher
        host={schemeHost}
        choices={comparison(thread, rev)}
        selected={after?.checksum}
        {...{ rev, submit, locked }}
      />
    )
  }
  const actions =
    pending &&
    !panelOpen &&
    ((submit) => (
      <div className="chatDecision">
        <strong>
          Preview · R{rev} → R{after.rev}
        </strong>
        <p>Save this revision or return to the original model.</p>
        <div className="row wrap">
          <Btn disabled={props.busy} onClick={() => submit('Discard preview')}>
            Discard
          </Btn>
          <Btn disabled={props.busy} className="primary" onClick={() => submit('Save revision')}>
            Save revision
          </Btn>
        </div>
      </div>
    ))
  return (
    <ProjectChat
      {...props}
      controls={controls}
      project={id}
      seed={study.chatSeed}
      rev={rev}
      selection={selected}
      clearSelection={() => pick(null)}
      status={pending ? 'Preview' : null}
      send={send}
      render={render}
      actions={actions}
      onFiles={{ enabled: !pending }}
      welcome={
        <>
          <h2>{id === 'demo' ? 'Warehouse study' : 'Warehouse drawings'}</h2>
          <p>
            {study.documents.length} sheets ·{' '}
            {model ? model.elements.length + ' model parts' : 'Review the drawing conflicts'}
          </p>
          <p>
            Ask about the drawings or preview a change. Attach warehouse PDFs with specs, spreadsheets or
            images to start a new study.
          </p>
        </>
      }
      examples={
        pending
          ? ['Discard preview']
          : selected
            ? ['Describe this part', 'Where did this come from?']
            : [
                'What do the drawings say about slab thickness?',
                'How much concrete do we need?',
                'Compare slab thickness at 160, 175 and 200 mm',
                'Add another bay',
                'Show cladding',
                'Show the construction sequence',
                'Export deliverables',
              ]
      }
      tools={
        !pending && (
          <Btn disabled={props.busy} className="chatHint" onClick={office}>
            Open worked office
          </Btn>
        )
      }
    />
  )
}
