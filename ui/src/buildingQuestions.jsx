import { ProjectChat, SchemeSwitcher } from './projectChat'
import {
  clean,
  buildingView,
  buildingChange,
  comparison,
  optionIndex,
  buildingDates,
  buildingPrice,
  lastReply,
  amount,
  rankOptions,
} from './conversation'
import { BuildingImpact } from './buildingImpact'
import { BuildingDownload } from './buildingDownload'
import { Btn } from './kit'

function Alternatives({ answer, preview, busy }) {
  const { baseline, alternatives } = answer
  return (
    <>
      <p>
        {baseline.estimate
          ? 'E' +
            baseline.estimate +
            ' · ' +
            amount(baseline.subtotal) +
            ' · ' +
            baseline.missing.length +
            ' unpriced'
          : 'No saved estimate.'}
        <br />
        {baseline.programme
          ? 'P' + baseline.programme + ' · Finish ' + baseline.finish
          : 'No saved programme.'}
      </p>
      <div className="table schemeTable">
        <table>
          <thead>
            <tr>
              <th>Option</th>
              {baseline.estimate && <th>Change NZD</th>}
              {baseline.programme && <th>Finish</th>}
            </tr>
          </thead>
          <tbody>
            {alternatives.map((item, i) => (
              <tr key={item.size}>
                <td>
                  {preview && item.model ? (
                    <Btn disabled={busy} onClick={() => preview(item)}>
                      {i + 1} · {item.size}
                    </Btn>
                  ) : (
                    i + 1 + ' · ' + item.size
                  )}
                </td>
                {item.error ? (
                  <td colSpan={2} className="notice">
                    {item.error}
                  </td>
                ) : (
                  <>
                    {baseline.estimate && (
                      <td>
                        {item.delta == null
                          ? 'Incomplete'
                          : (item.delta > 0 ? '+' : '') + amount(item.delta).slice(4)}
                      </td>
                    )}
                    {baseline.programme && <td>{item.finish}</td>}
                  </>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <details>
        <summary>Quantities, rates and exclusions</summary>
        <p>{[baseline.source, baseline.calendar].filter(Boolean).join(' · ')}</p>
        {alternatives.map(
          (item, i) =>
            !item.error && (
              <p key={i}>
                <strong>
                  {i + 1} · {item.size}
                </strong>
                <br />
                Slabs {Number(item.totals.volume.toFixed(6))} m³ · Outer walls{' '}
                {Number(item.totals.wall_area.toFixed(6))} m²
                {baseline.estimate && (
                  <>
                    <br />
                    Priced {amount(item.subtotal)}
                    {item.delta == null &&
                      ' · Check ' + [...new Set([...baseline.missing, ...item.excluded])].join(', ')}
                  </>
                )}
                {item.finish && (
                  <>
                    <br />
                    {item.days > 0 ? '+' : ''}
                    {item.days} calendar days
                  </>
                )}
              </p>
            ),
        )}
      </details>
    </>
  )
}

function Response({ answer, rev, preview, busy, request, path, choose, openSource }) {
  return (
    <>
      <strong>{answer.summary}</strong>
      {answer.basis && <p>{answer.basis}</p>}
      {answer.alternatives && <Alternatives answer={answer} preview={preview} busy={busy} />}
      {answer.handoff && (
        <BuildingDownload path={path} rev={rev} request={request} snapshot={answer.handoff} />
      )}
      {answer.programme && (
        <a
          download
          href={'/api/' + path + '/' + rev + '/programme/' + answer.programme + '/activities.csv'}
        >
          P{answer.programme} activity schedule CSV
        </a>
      )}
      {answer.estimate && (
        <a download href={'/api/' + path + '/' + rev + '/estimate/' + answer.estimate + '.xlsx'}>
          E{answer.estimate} priced quantity workbook
        </a>
      )}
      {answer.gravity && (
        <a download href={'/api/' + path + '/' + rev + '/gravity/' + answer.gravity + '.csv'}>
          G{answer.gravity} product loads CSV
        </a>
      )}
      {!!answer.rows?.length && (
        <div className="table">
          <table>
            <tbody>
              {answer.rows.map((row, i) => (
                <tr key={i}>
                  <td>{row.label}</td>
                  <td>{row.value}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {answer.removed?.length > 0 && <p>Removed · {answer.removed.join(', ')}</p>}
      {choose && answer.parts?.length > 0 && (
        <label>
          Locate answer in model
          <select className="fam-input" value="" onChange={(e) => choose(e.target.value)}>
            <option value="" disabled>
              {answer.parts.length === 1
                ? 'Show the affected part'
                : 'Choose from ' + answer.parts.length + ' parts'}
            </option>
            {answer.parts.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
      )}
      {answer.sources?.map((s) => (
        <div key={s.ref}>
          <Btn className="chatLink" onClick={() => openSource(s)}>
            View {s.subject} · {s.file_name} p{s.page}
          </Btn>
          <a
            href={
              '/api/' +
              path.split('/building')[0] +
              '/' +
              s.file +
              '/' +
              s.page +
              '/takeoff/' +
              s.receipt +
              '/measured.pdf'
            }
            download
          >
            Marked PDF · {s.mark} · 1:{s.scale}
          </a>
        </div>
      ))}

      {answer.files?.map(([label, file]) => (
        <a key={file} download href={'/api/' + path + '/' + rev + '/' + file}>
          {label}
        </a>
      ))}
      {answer.scope && !answer.handoff && <small>{answer.scope}</small>}
    </>
  )
}

export function BuildingChat({
  head,
  result,
  path,
  request,
  part,
  choose,
  busy,
  run,
  impact,
  level,
  openSource,
  openPlans,
  showModel,
  changeView,
  schemeHost,
  ...props
}) {
  const pending = !!result?.mesh
  const rev = pending || !result ? head?.rev || 0 : result.rev
  const current = !!head && head === result
  const examples = !result
    ? ['Preview the model']
    : pending
      ? head
        ? ['Check cost and dates', 'Discard preview']
        : ['Save model only']
      : [
          ...(!current ? ['Return to current'] : []),
          ...(part ? ['Describe this part', 'When is this part due?'] : []),
          'Compare slab thickness on ' + level + ' at 155, 175 and 200 mm',
          'How much concrete is in the slabs?',
          ...(current ? ['Increase slab thickness on ' + level + ' by 10 mm'] : []),
          'Show only ' + level,
          'Show drawings',
          'Show the construction sequence',
          'Export deliverables',
        ]
  const act = (action, value, option) => run(action, value, option, true)
  async function send(text, thread, files, clicked) {
    const q = clean(text)
    if (!result) {
      if (/^(?:preview|build|create)(?: the)? (?:model|changes)$/.test(q)) {
        const checked = await act('preview')
        return {
          summary: 'Previewed ' + checked.floors.length + ' levels. Check the model before saving.',
        }
      }
      throw new Error('Ask to preview the model first.')
    }
    const revision = q.match(
      /^(?:open|show|load|return to) (?:the )?(?:r(?:evision )?([1-9][0-9]{0,6})|current(?: model| revision)?)$/,
    )
    if (revision && head && !pending) {
      const n = revision[1] ? Number(revision[1]) : head.rev
      if (n > head.rev) throw new Error('Reload the project to check for a newer revision.')
      await act('open', n)
      return {
        summary:
          'Opened R' +
          n +
          (n === head.rev
            ? ' · current model.'
            : ' · earlier model. The current revision is unchanged.'),
      }
    }
    const view = buildingView(q, result.rows)
    if (view) {
      changeView({ ...view, result })
      showModel()
      return { summary: view.summary }
    }
    const select = q.match(/^(?:select|locate|show) (?:part )?(l[0-9]+-[a-z0-9-]+)$/)
    if (select) {
      const id = Object.keys(result.parts).find((key) => key.toLowerCase() === select[1])
      if (!id) throw new Error('Use a part ID from the open model.')
      choose(id)
      return { summary: 'Selected ' + id + '.' }
    }
    const option = optionIndex(q)
    const choices = comparison(thread, rev)
    const ranked = rankOptions(q, choices)
    if (ranked) return ranked
    const prior = lastReply(thread, rev)
    const change = !pending && buildingChange(q, result.rows, part, result.parts?.[part]?.type, prior)
    if (change?.clarifySlab && current) return change
    if (option !== null || clicked || change) {
      const choice = clicked || (option !== null ? choices?.[option] : null)
      if (option !== null && !choice?.model)
        throw new Error('Choose a calculated alternative from the last comparison.')
      if (!current && !(pending && choice && choices?.some((c) => c.model === result.model_hash)))
        throw new Error('Return to the current saved model before choosing another design.')
      const command = choice?.change.instruction || change
      const preview = await act('preview', command, choice)
      return {
        summary: 'Calculated a preview from R' + rev + '. No changes saved.',
        rows: preview.change.adjustments.map((a) => ({
          label: a.target + ' · ' + a.dimension,
          value: a.before + ' → ' + a.after + ' ' + a.unit,
        })),
      }
    }
    if (/^(?:show|open|view) (?:the )?(?:3d )?model$/.test(q)) {
      showModel()
      return { summary: 'Opened the ' + (pending ? 'preview' : 'saved model') + '.' }
    }
    if (pending) {
      if (/^(discard|cancel)( preview| changes)?$/.test(q) && head) {
        await act('open', head.rev)
        return { summary: 'Discarded the preview. R' + head.rev + ' is unchanged.' }
      }
      if (
        /^(check cost and dates|how much (?:does|will|would) (?:that|this|it) cost|what (?:will|would|does) (?:that|this|it) cost|show the impact)$/.test(
          q,
        ) &&
        head
      ) {
        const report = await act('impact')
        return {
          summary: 'Checked the preview against R' + report.rev + '.',
          rows: [
            ...(report.prices
              ? [
                  {
                    label: 'Cost change',
                    value:
                      report.prices.change == null ? 'Incomplete prices' : amount(report.prices.change),
                  },
                ]
              : []),
            ...(report.finish ? [{ label: 'Finish', value: report.finish }] : []),
          ],
        }
      }
      if (
        /^(?:save|apply)(?: the)?(?: changes| preview| revision| model only| with studies)?$/.test(q)
      ) {
        if (q.endsWith('with studies') && !impact)
          throw new Error('Check cost and dates before saving the studies.')
        if (head && !q.endsWith('with studies') && !q.endsWith('model only'))
          throw new Error(
            impact
              ? 'Choose Save with studies or Save model only.'
              : 'Check cost and dates to keep linked studies, or choose Save model only.',
          )
        const saved = await act('save', q.endsWith('with studies') ? impact.checksum : undefined)
        return {
          summary:
            'Saved R' +
            saved.rev +
            (saved.impact ? ' with the recalculated studies.' : ' as a model only.'),
        }
      }
      throw new Error('Check cost and dates, save the preview or discard it before another request.')
    }
    if (/^(?:show|open|view|generate|create) (?:the )?(?:drawings|plans|drawing set|sheets)$/.test(q)) {
      const { pages } = await request(path + '/' + rev + '/plans')
      openPlans(pages)
      return {
        summary: 'Opened ' + pages + ' drawing sheets for R' + rev + '.',
        files: [['Plans and schedules · PDF', 'plans.pdf']],
      }
    }
    if (
      /^(?:export|download|generate) (?:the )?(?:programme|schedule|xer|xml|project xml|p6 xer)$/.test(q)
    ) {
      const data = await request(path + '/' + rev + '/handoff')
      if (!data.programme) throw new Error('Save a programme on this revision first.')
      const prefix = 'programme/' + data.programme + '/'
      return {
        summary: 'Draft programme P' + data.programme + ' for R' + rev + '.',
        files: [
          ['Microsoft Project · XML', prefix + 'project.xml'],
          ['Primavera · XER', prefix + 'activities.xer'],
          ['Activities · CSV', prefix + 'activities.csv'],
        ],
      }
    }
    if (
      /^(?:export|download|create|generate) (?:the )?(?:drawings|plans|drawing set|model|ifc|quantities)$/.test(
        q,
      )
    ) {
      return {
        summary: 'Saved files for R' + rev + '.',
        files: [
          ['Plans and schedules · PDF', 'plans.pdf'],
          ['Model · IFC', 'model.ifc'],
          ['3D model · GLB', 'model.glb'],
          ['Unpriced quantities · XLSX', 'quantities.xlsx'],
        ],
      }
    }
    let question = q
    const pricedFile = /^(?:export|download) (?:the )?(?:priced )?(?:quantity workbook|estimate)$/.test(
      q,
    )
    const price = pricedFile ? 'priced subtotal' : buildingPrice(q, part, prior)
    if (price) {
      const data = await request(path + '/' + rev + '/handoff')
      if (!data.estimate) throw new Error('Save an estimate in Project tools before asking for a price.')
      if (pricedFile)
        return {
          summary: 'Saved estimate E' + data.estimate + ' for R' + rev + '.',
          estimate: data.estimate,
        }
      question = price + ' in E' + data.estimate
    }
    const follow = q.match(/^(?:and |what about |how about )(?:on |for )?(.+)$/)
    if (follow && prior?.quantity) question = prior.quantity.split(' on ')[0] + ' on ' + follow[1]
    if (/^(?:show |what is )?(?:the )?(?:schedule|programme)$/.test(q))
      question = 'show the construction sequence'
    question = buildingDates(q, part) || question
    const answer = await request(path + '/' + rev + '/ask', { question, part: part || null })
    if (answer.alternatives) showModel()
    return answer
  }
  function render(answer, version, locked, submit) {
    if (answer.clarifySlab)
      return (
        <>
          <strong>{answer.summary}</strong>
          {version === rev &&
            current &&
            answer.levels.map((row) => (
              <Btn
                className="chatExample"
                key={row.id}
                disabled={locked}
                onClick={() => submit('Set slab thickness on ' + row.id + ' to ' + answer.clarifySlab)}
              >
                {row.id} · {row.name}
              </Btn>
            ))}
        </>
      )
    return (
      <Response
        {...{ answer, path, request, openSource }}
        rev={version}
        busy={locked}
        choose={result && !pending && version === rev ? choose : null}
        preview={
          current && version === rev
            ? (item) => submit('Preview option ' + (answer.alternatives.indexOf(item) + 1), item)
            : null
        }
      />
    )
  }
  function controls(thread, submit, locked) {
    if (!current && !pending) return null
    return (
      <SchemeSwitcher
        host={schemeHost}
        choices={comparison(thread, rev)}
        selected={pending ? result.model_hash : null}
        {...{ rev, submit, locked }}
      />
    )
  }
  function actions(submit) {
    if (!pending) return null
    return (
      <div className="chatDecision">
        {impact && (
          <BuildingImpact report={impact} busy={busy} save={() => submit('Save with studies')} />
        )}
        {!impact && head && (
          <Btn disabled={busy} onClick={() => submit('Check cost and dates')}>
            Check cost and dates
          </Btn>
        )}
        <div className="row wrap">
          {head && (
            <Btn disabled={busy} onClick={() => submit('Discard preview')}>
              Discard
            </Btn>
          )}
          <Btn
            className={impact ? '' : 'primary'}
            disabled={busy}
            onClick={() => submit('Save model only')}
          >
            Save model only
          </Btn>
        </div>
      </div>
    )
  }
  return (
    <ProjectChat
      {...props}
      {...{ rev, send, render, actions, busy, examples, controls }}
      project={path}
      selection={part}
      clearSelection={() => choose('')}
      status={pending ? 'Preview' : !result ? 'Editing' : null}
      welcome={
        <>
          <h2>Explore the building</h2>
          <p>
            {result
              ? result.floors.length + ' levels · ' + Object.keys(result.parts).length + ' model parts'
              : 'Preview the level inputs to see the building.'}
          </p>
          <p>Ask about the model, compare designs or select a part to trace it to the drawing.</p>
        </>
      }
    />
  )
}
