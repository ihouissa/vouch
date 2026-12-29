import { createRoot } from 'react-dom/client'
import { useEffect, useState } from 'react'
import {
  MessageSquare,
  Maximize2,
  Minimize2,
  Ellipsis,
  ChartNoAxesCombined,
  Box,
  Calculator,
  CalendarRange,
  ChevronDown,
  ChevronRight,
  Download,
  Files,
  FileSpreadsheet,
  FileText,
  FolderArchive,
  History,
  PanelRight,
  Redo2,
  Undo2,
  Upload,
  X,
} from 'lucide-react'
import { Btn, Modal, Brand, ThemeMenu, useCompact, useSinglePanel, ViewRail } from './kit'
import { Family, Toasts, Button, Menu, Note, State } from './family/react'
import {
  Drawings,
  Estimate,
  Overview,
  Pair,
  Programme,
  Review,
  Viewer,
  Warnings,
  money,
  num,
  title,
} from './views'
import { Decisions, ConflictReview, SheetChanges, AvailabilityReview } from './sources'
import { CalendarDelta, CalendarEditor, forgetProgramme } from './calendar'
import { RateEditor, RateDelta, forgetRates } from './rates'
import { TenderLibrary } from './tender'
import { ScheduleReview } from './schedule'
import { Analysis } from './analysis'
import { WarehouseChat } from './warehouseChat'
import { setChatWorkspace } from './projectChat'
import './look.css'

const preference = localStorage.getItem('vouch-theme')
if (['auto', 'light', 'dark'].includes(preference)) document.documentElement.dataset.theme = preference

const tabs = {
  Model: Box,
  Drawings: Files,
  Estimate: Calculator,
  Programme: CalendarRange,
  Analysis: ChartNoAxesCombined,
}
const name = (id) => (id === 'demo' ? 'Warehouse study' : 'Study ' + id.slice(0, 6))
const readFile = (file) =>
  new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onerror = () => reject(new Error('Cannot read ' + file.name))
    reader.onload = () => resolve(reader.result.split(',')[1])
    reader.readAsDataURL(file)
  })
async function request(path, data) {
  const response = await fetch(
    '/api/' + path,
    data
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(data),
        }
      : {},
  )
  if (path === 'projects' && !data) setChatWorkspace(response.headers.get('X-Vouch-Workspace'))
  const result = await response.json()
  if (!response.ok) throw new Error(result.error)
  return result
}

function App() {
  const [study, setStudy] = useState(),
    [pending, setPending] = useState()
  const [library, openLibrary] = useState(
    location.hash === '#worked-office' ? 'worked-office' : location.hash === '#packs',
  )
  const [projects, setProjects] = useState([]),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false)
  const [original, compare] = useState(false)
  const [input, setInput] = useState(''),
    [active, tab] = useState(location.hash === '#estimate' ? 'Estimate' : 'Model'),
    [modal, show] = useState()
  const [selected, select] = useState(),
    [doc, choose] = useState(),
    [step, go] = useState(0)
  const [panel, toggle] = useState(false)
  const [schemeHost, setSchemeHost] = useState(null)
  const [view, setView] = useState(null)
  const [chat, showChat] = useState(true)
  const [phoneChat, setPhoneChat] = useState(null)
  const [editPolicy, setEditPolicy] = useState('')
  const s = pending?.result || study
  const compact = useCompact()
  const singlePanel = useSinglePanel()
  const [focus, setFocus] = useState(false)
  const mobile = () => window.innerWidth < 900
  async function run(fn, propagate = false) {
    setBusy(true)
    setError('')
    try {
      return await fn()
    } catch (e) {
      if (propagate) throw e
      setError(e.message)
    } finally {
      setBusy(false)
    }
  }
  function load(result) {
    setFocus(false)
    setView(null)
    setStudy(result)
    toggle(!result.model)
    setPending(null)
    select(null)
    choose(null)
    go(0)
    setInput('')
    show(null)
    localStorage.setItem('study', result.id)
  }
  useEffect(() => {
    run(async () => {
      const ids = await request('projects')
      if (location.hash === '#source-review') {
        const saved = localStorage.getItem('vouch-source-example')
        const pack = await request('packs/source-review', {})
        const result = ids.includes(saved)
          ? await request(saved + '/state')
          : await request('projects', {
              pack: pack.id,
              selected: pack.documents.filter((d) => d.kind === 'pdf').map((d) => d.sha256),
            })
        localStorage.setItem('vouch-source-example', result.id)
        setProjects([...new Set([...ids, result.id])])
        const question = 'Do the documents agree on slab thickness?'
        result.chatSeed = {
          message: 'Training example · ' + question,
          rev: result.rev,
          files: pack.documents.map((d) => d.name),
          reply: await request(result.id + '/evidence', { question, rev: result.rev }),
        }
        load(result)
        return
      }
      setProjects(ids)
      const id = location.hash === '#estimate' ? 'demo' : localStorage.getItem('study')
      load(await request((ids.includes(id) ? id : 'demo') + '/state'))
    })
  }, [])
  useEffect(() => {
    const compact = window.matchMedia('(max-width: 899px)')
    const adjust = () => toggle(false)
    compact.addEventListener('change', adjust)
    return () => compact.removeEventListener('change', adjust)
  }, [])
  function switchTab(key) {
    setFocus(false)
    setPhoneChat(null)
    tab(key)
    if (mobile() && s?.model) toggle(false)
    if (key === 'Programme') select(null)
  }
  function pick(id) {
    select(id)
    if (id && !pending && !chat) toggle(true)
  }
  function openSheet(fact, focus = true) {
    const index = fact ? s.documents.findIndex((d) => d.hash === fact.hash && d.page === fact.page) : 0
    choose({ index, fact })
    setFocus(false)
    tab('Drawings')
    if (focus && mobile()) toggle(false)
  }
  function preview(action, arg, expected, fromChat = false) {
    const op = { rev: study.rev, action, arg, expected }
    return run(async () => {
      const result = await request(study.id + '/preview', op)
      const token = Array.from(crypto.getRandomValues(new Uint32Array(4))).join('-')
      compare(false)
      const sameDocs = result.documents.every(
        (d, i) => d.hash === study.documents[i]?.hash && d.page === study.documents[i]?.page,
      )
      if (!sameDocs) result.previewSources = true
      else result.revSource = study.rev
      openLibrary(false)
      setPending({ result, op: { ...op, checksum: result.checksum, token } })
      select(null)
      choose(null)
      show(null)
      tab(action === 'programme' ? 'Programme' : 'Model')
      setFocus(false)
      toggle(!fromChat || window.innerWidth >= 1360)
      go(0)
      return result
    }, fromChat)
  }
  function save(fromChat = false) {
    return run(async () => {
      load(await request(study.id + '/save', pending.op))
      if (pending.op.action === 'rates') forgetRates(study.id)
      if (pending.op.action === 'programme') forgetProgramme(study.id)
      switchTab(
        pending.op.action === 'rates'
          ? 'Estimate'
          : pending.op.action === 'programme'
            ? 'Programme'
            : 'Model',
      )
    }, fromChat === true)
  }
  function edit(k, label) {
    if (pending) return
    const value = s.model.params[k]
    const field = k === 'length' ? 'slab length' : k === 'width' ? 'slab width' : label.toLowerCase()
    const prefix = 'Set ' + field + ' to ',
      digits = String(k === 'thickness' ? value * 1000 : value)
    showChat(true)
    toggle(false)
    setInput(prefix + digits + (k === 'pitch' ? ' degrees' : k === 'thickness' ? ' mm' : ' m'))
    switchTab('Model')
    requestAnimationFrame(() => {
      const control = document.querySelector('#instruction')
      if (!control) return
      control.focus()
      control.setSelectionRange(prefix.length, prefix.length + digits.length)
    })
  }
  function upload(files, revise = false, fromChat = false, references = [], question = null) {
    if (!files.length) return
    return run(async () => {
      if (files.length > 20 || files.reduce((n, f) => n + f.size, 0) > 20_000_000)
        throw new Error('Select up to 20 files, 20 MB total.')
      const docs = await Promise.all(files.map(readFile))
      if (revise) return preview('sheets', { files: docs, edits: editPolicy })
      let inputs = { files: docs }
      if (fromChat) {
        const drawings = files.filter((f) => /\.pdf$/i.test(f.name) && !references.includes(f))
        if (!drawings.length)
          throw new Error('Tick at least one labelled warehouse PDF to start a study.')
        const ordered = [...drawings, ...files.filter((f) => !drawings.includes(f))]
        const pack = await request('packs', {
          title: 'Study · ' + drawings[0].name.slice(0, 155) + ' · ' + files.length + ' files',
          files: ordered.map((f) => ({ name: f.name, body: docs[files.indexOf(f)] })),
        })
        // Duplicates are removed by the pack reader. Match the selected file contents,
        // including files with identical names from different folders.
        const selected = [...new Set(drawings.map((f) => docs[files.indexOf(f)]))]
        inputs = {
          pack: pack.id,
          selected: pack.documents.slice(0, selected.length).map((d) => d.sha256),
        }
      }
      const result = await request('projects', inputs)
      if (fromChat) {
        const summary =
          result.documents.length +
          ' sheets and ' +
          result.tender.excluded +
          ' reference files. ' +
          (result.model
            ? result.model.elements.length + ' model parts built.'
            : 'Review drawing conflicts before building.')
        let reply = { summary, note: 'Ask “What do the documents say about slab thickness?”' }
        if (question) {
          try {
            const evidence = await request(result.id + '/evidence', { question, rev: result.rev })
            reply = { ...evidence, summary: summary + ' ' + evidence.summary }
          } catch (e) {
            reply.note = e.message
          }
        }
        result.chatSeed = {
          message: fromChat,
          rev: result.rev,
          files: files.map((file) => file.name),
          reply,
        }
      }
      setProjects([...projects, result.id])
      load(result)
      switchTab('Model')
    }, fromChat)
  }
  function dismiss() {
    if (!busy) {
      setError('')
      show(null)
    }
  }
  const alert = error && (
    <Note tone="late" action={<Btn icon={X} label="Dismiss" onClick={() => setError('')} />}>
      {error}
      <Btn onClick={() => location.reload()}>Reload saved study</Btn>
    </Note>
  )
  if (!s) return <div className="loading">{alert || 'Opening the warehouse study…'}</div>
  function packs() {
    show(null)
    openLibrary(true)
  }
  if (library)
    return (
      <TenderLibrary
        study={study}
        preview={preview}
        previewBusy={busy}
        previewError={alert}
        initial={typeof library === 'string' ? library : null}
        request={request}
        readFile={readFile}
        close={() => openLibrary(false)}
        opened={(result) => {
          setProjects([...projects, result.id])
          load(result)
          openLibrary(false)
          switchTab('Model')
        }}
      />
    )
  const canInspect = !!s.model || !pending
  const contentTab = s.model ? active : 'Drawings'
  const cancel = () => {
    setPending(null)
    select(null)
    choose(null)
    go(0)
    setError('')
    switchTab('Model')
    toggle(!study.model)
  }
  const fullView = focus && contentTab === 'Model'
  const showPanel = panel && !fullView
  const toolScreen = compact && contentTab !== 'Model'
  const showConversation =
    (toolScreen ? phoneChat === contentTab : chat) && !fullView && !(showPanel && singlePanel)
  function toggleChat() {
    setFocus(false)
    if (singlePanel) toggle(false)
    if (toolScreen) setPhoneChat(showConversation ? null : contentTab)
    else showChat(!showConversation)
  }
  const reviewProps = { before: study, after: s, busy, apply: save, cancel }
  function reviewPanel() {
    if (pending) {
      if (!study.model || !s.model) return <AvailabilityReview {...reviewProps} />
      return (
        <Review {...reviewProps}>
          <SheetChanges before={study} after={s} />
          {Object.keys({ ...study.citations, ...s.citations }).map((key) => {
            const mark = s.citations[key]
            if (JSON.stringify(mark) === JSON.stringify(study.citations[key])) return null
            return (
              <section key={key}>
                <h3>Tender decision · {title(key)}</h3>
                {mark ? (
                  <>
                    <strong>
                      {mark.name} · {mark.location}
                    </strong>
                    <p>{mark.text}</p>
                    <p>{mark.reason}</p>
                  </>
                ) : (
                  <p>Previous tender choice removed.</p>
                )}
              </section>
            )
          })}
          {s.diff.programme_change && <CalendarDelta before={study} after={s} />}
          {s.diff.price_change && <RateDelta before={study} after={s} />}
        </Review>
      )
    }
    if (!s.model)
      return (
        <ConflictReview key={s.id + s.rev} study={s} inspect={openSheet} preview={preview} busy={busy} />
      )
    return (
      <>
        <Overview
          key={s.id}
          openPack={() => openLibrary(s.tender.id)}
          study={s}
          selected={selected}
          pick={pick}
          tab={switchTab}
          edit={edit}
          openSheet={openSheet}
        />
        <Decisions study={s} openSheet={openSheet} />
        <section>
          <Btn
            className="source"
            icon={Upload}
            onClick={() => {
              setEditPolicy('')
              show('Revised drawings')
            }}
          >
            Add revised drawings
            <ChevronRight />
          </Btn>
        </section>
      </>
    )
  }
  return (
    <>
      <div
        className="fam-shell"
        data-rail=""
        onKeyDown={(e) => {
          if (e.key !== 'Escape' || modal || e.defaultPrevented || e.target.closest('[role="menu"]'))
            return
          if (fullView) setFocus(false)
          else if (showPanel) toggle(false)
        }}
      >
        <ViewRail
          label="Study views"
          current={contentTab}
          views={Object.entries(tabs).map(([id, icon]) => ({
            id,
            icon,
            disabled: (!s.model && id !== 'Drawings') || (!!pending && id === 'Analysis'),
            open: () => switchTab(id),
          }))}
        />
        <div className="fam-main vouchFrame" data-full="">
          <header className="studyHead">
            {compact && <Brand symbol />}
            <Btn className="project" disabled={!!pending || busy} onClick={() => show('Studies')}>
              <span>{compact && s.id === 'demo' ? 'Warehouse' : name(s.id)}</span>
              <ChevronDown />
            </Btn>
            <div className="controls">
              <Btn
                label={showConversation ? 'Hide project chat' : 'Show chat'}
                aria-pressed={showConversation}
                icon={MessageSquare}
                onClick={toggleChat}
              />
              {contentTab === 'Model' && (
                <Btn
                  label={fullView ? 'Restore panels' : 'Hide all panels'}
                  icon={fullView ? Minimize2 : Maximize2}
                  onClick={() => setFocus(!fullView)}
                />
              )}
              {compact ? (
                <Menu
                  trigger={
                    <Button
                      kind="quiet"
                      data-icon=""
                      icon={Ellipsis}
                      aria-label="Study actions"
                      disabled={busy || !!pending}
                    />
                  }
                  items={[
                    ...(s.undo ? [{ label: 'Undo', icon: Undo2, onPick: () => preview('undo') }] : []),
                    ...(s.redo ? [{ label: 'Redo', icon: Redo2, onPick: () => preview('redo') }] : []),
                    { label: 'Revision history', icon: History, onPick: () => show('Revision history') },
                    ...(s.model
                      ? [{ label: 'Export', icon: Download, onPick: () => show('Export') }]
                      : []),
                  ]}
                />
              ) : (
                <>
                  <Btn
                    label="Undo"
                    icon={Undo2}
                    disabled={busy || !!pending || !s.undo}
                    onClick={() => preview('undo')}
                  />
                  <Btn
                    label="Redo"
                    icon={Redo2}
                    disabled={busy || !!pending || !s.redo}
                    onClick={() => preview('redo')}
                  />
                  <Btn
                    label="Revision history"
                    icon={History}
                    disabled={busy || !!pending}
                    onClick={() => show('Revision history')}
                  />
                  <Btn
                    kind="plain"
                    icon={Download}
                    label="Export"
                    disabled={!!pending || busy || !s.model}
                    onClick={() => show('Export')}
                  >
                    Export
                  </Btn>
                </>
              )}
              <ThemeMenu />
              <Btn
                label="Toggle details"
                icon={PanelRight}
                aria-pressed={showPanel}
                onClick={() => {
                  setFocus(false)
                  toggle(!showPanel)
                }}
              />
            </div>
          </header>
          <main
            className="fam-stage workspace"
            data-screen={contentTab}
            data-focus={fullView || undefined}
          >
            <h1 className="fam-hide">
              {name(s.id)} · {contentTab}
            </h1>
            <WarehouseChat
              key={study.id}
              {...{
                study,
                pending,
                selected,
                preview,
                save,
                cancel,
                upload,
                pick,
                openSheet,
                switchTab,
                busy,
                request,
                setView,
                schemeHost,
                choose,
              }}
              draft={input}
              setDraft={setInput}
              panelOpen={showPanel}
              hidden={!showConversation}
              collapse={toggleChat}
              office={() => openLibrary('worked-office')}
            />
            <article>
              {contentTab === 'Model' && (
                <>
                  <div className="schemeSwitcher" ref={setSchemeHost} />
                  <div className="stage">
                    <Viewer
                      view={view}
                      study={s}
                      selected={selected}
                      pick={pick}
                      baseline={pending && study.model ? study : null}
                      original={!!pending && original}
                    />
                  </div>
                  {pending ? (
                    <div className="previewBar">
                      {study.model && (
                        <>
                          <Btn
                            aria-pressed={original}
                            onClick={() => {
                              compare(true)
                              select(null)
                            }}
                          >
                            Before
                          </Btn>
                          <Btn
                            aria-pressed={!original}
                            onClick={() => {
                              compare(false)
                              select(null)
                            }}
                          >
                            After
                          </Btn>
                        </>
                      )}
                      {!panel && (
                        <Btn kind="plain" onClick={() => toggle(true)}>
                          Review changes
                        </Btn>
                      )}
                    </div>
                  ) : null}
                </>
              )}
              {contentTab === 'Drawings' &&
                (canInspect ? (
                  <Drawings
                    study={s}
                    doc={doc}
                    choose={choose}
                    packs={!pending && !busy ? packs : null}
                  />
                ) : (
                  <div className="estimate">
                    <h1>Review drawing conflicts</h1>
                    <p>
                      Save this revision to compare the source sheets. You can return to the current
                      revision at any time.
                    </p>
                  </div>
                ))}
              {!panel && !s.model && (
                <div className="previewBar">
                  <Btn kind="plain" onClick={() => toggle(true)}>
                    Review sources
                  </Btn>
                </div>
              )}
              {contentTab === 'Analysis' && (
                <Analysis
                  key={s.id + ':' + s.rev}
                  study={s}
                  request={request}
                  readFile={readFile}
                  preview={preview}
                  previewBusy={busy}
                />
              )}
              {contentTab === 'Estimate' && (
                <Estimate
                  study={s}
                  inspect={(r) => show(r)}
                  rates={!pending && !busy ? () => show('Project rates') : null}
                />
              )}
              {contentTab === 'Programme' && (
                <Programme
                  study={s}
                  configure={!pending && !busy ? () => show('Programme settings') : null}
                  saved={!pending}
                  step={step}
                  go={(i) => {
                    go(i)
                    select(null)
                  }}
                  pick={pick}
                  selected={selected}
                />
              )}
            </article>
            {showPanel && (
              <aside
                className="fam-float"
                aria-label={pending ? 'Review changes' : 'Study details'}
                key={s.id + ':' + s.rev + ':' + !!pending}
              >
                <Btn
                  className="closeInspector"
                  label="Close details"
                  icon={X}
                  onClick={() => toggle(false)}
                />
                {reviewPanel()}
              </aside>
            )}
          </main>
          <footer>
            <span>
              <State tone={pending || busy ? 'wait' : 'done'}>
                {pending ? 'Unsaved preview' : busy ? 'Working…' : 'Saved locally'}
              </State>
            </span>
            <span>{s.documents.length} sheets</span>
            <span>
              {s.model
                ? (pending && original && contentTab === 'Model' ? study : s).model.elements.length +
                  ' elements'
                : 'Source review required'}
            </span>
            <span className="hint">
              {contentTab === 'Model' ? 'Drag to orbit · Scroll to zoom · Click to inspect' : ''}
            </span>
            <span>For review only · no engineering approval</span>
          </footer>
        </div>
      </div>
      {!modal && alert}
      {modal && (
        <Modal title={modal.label || modal} close={dismiss}>
          {modal === 'Programme settings' && <CalendarEditor study={s} preview={preview} busy={busy} />}
          {modal === 'Project rates' && <RateEditor study={s} preview={preview} busy={busy} />}
          {modal === 'Studies' && (
            <>
              <Btn className="source" icon={Files} disabled={busy} onClick={packs}>
                Tender packs
                <ChevronRight />
              </Btn>
              {projects.map((id) => (
                <Btn
                  className="source"
                  key={id}
                  disabled={busy}
                  onClick={() =>
                    run(async () => {
                      load(await request(id + '/state'))
                      switchTab('Model')
                    })
                  }
                >
                  {name(id)}
                  <ChevronRight />
                </Btn>
              ))}
              <Btn
                className="source"
                icon={Upload}
                onClick={() => {
                  setEditPolicy('')
                  show('Revised drawings')
                }}
              >
                Add revised drawings to this study
                <ChevronRight />
              </Btn>
              <section>
                <h3>Import warehouse drawings</h3>
                <p>
                  Use labelled metric warehouse PDFs with sheet numbers, revisions and plan scales. Up to
                  20 files and 20 MB total.
                </p>
                <p>
                  Use test drawings only. Files stay on this computer. This browser cookie opens your
                  saved studies.
                </p>
                <input
                  type="file"
                  accept="application/pdf"
                  aria-label="Choose PDFs"
                  multiple
                  disabled={busy}
                  onChange={(e) => {
                    upload([...e.target.files])
                    e.target.value = ''
                  }}
                />
                {busy && <p>Reading drawings…</p>}
              </section>
            </>
          )}
          {modal === 'Revised drawings' && (
            <>
              <p>
                Add new sheets or a later revision of an existing sheet. Original PDFs remain in history.
                You can check the effect before saving.
              </p>
              {Object.keys(s.edits).length > 0 && (
                <section>
                  <h3>Current design edits</h3>
                  <p>{Object.keys(s.edits).map(title).join(', ')}</p>
                  <select
                    className="fam-input"
                    aria-label="Design edits"
                    value={editPolicy}
                    onChange={(e) => setEditPolicy(e.target.value)}
                  >
                    <option value="">Choose how to handle edits</option>
                    <option value="keep">Keep design edits over drawing values</option>
                    <option value="reset">Use new drawings and remove all edits</option>
                  </select>
                </section>
              )}
              <section>
                <input
                  type="file"
                  aria-label="Revised PDFs"
                  accept="application/pdf"
                  multiple
                  disabled={busy || (!editPolicy && Object.keys(s.edits).length > 0)}
                  onChange={(e) => {
                    upload([...e.target.files], true)
                    e.target.value = ''
                  }}
                />
                {busy && <p>Checking sheet revisions…</p>}
              </section>
            </>
          )}
          {modal === 'Revision history' &&
            [...s.history].reverse().map((h) => (
              <Btn
                className="source"
                key={h.rev}
                disabled={busy || s.rev === h.rev}
                onClick={() => preview('restore', h.rev)}
              >
                <span>
                  R{h.rev} · {title(h.action)}
                  <small>{h.created} UTC</small>
                </span>
                <strong>{s.rev === h.rev ? 'Current' : 'Preview restore'}</strong>
              </Btn>
            ))}
          {modal === 'Update priced quantities' && (
            <ScheduleReview
              study={s}
              busy={busy}
              review={(file, done) =>
                run(async () => {
                  if (file.size > 2000000) throw new Error('Use a workbook up to 2 MB')
                  done(await request(s.id + '/schedule', { rev: s.rev, workbook: await readFile(file) }))
                })
              }
            />
          )}
          {modal === 'Export' && (
            <>
              <p>
                {name(s.id)} · Revision {s.rev} · For review only
              </p>
              <Warnings study={s} />
              <Btn
                icon={FileSpreadsheet}
                className="source"
                onClick={() => show('Update priced quantities')}
              >
                Update priced quantities <ChevronRight />
              </Btn>
              {[
                [FileSpreadsheet, 'Quantities', 'soq.xlsx', 'Excel · Unpriced measured quantities'],
                [FileText, 'Model drawings', 'drawings.pdf', 'PDF · Plans, elevation and section'],
                [
                  FolderArchive,
                  'Review package',
                  'review.zip',
                  'ZIP · IFC, model, report, schedule and ' +
                    (s.customRates ? 'project rates' : 'sample rates'),
                ],
              ].map(([Icon, label, file, info]) => (
                <a key={file} href={`/api/${s.id}/${s.rev}/${file}`} download>
                  <Icon />
                  <span>
                    {label}
                    <small>{info}</small>
                  </span>
                  <Download />
                </a>
              ))}
            </>
          )}
          {modal.parts && (
            <>
              <Pair label={s.customRates ? 'Project unit rate' : 'Sample unit rate'}>
                {money(modal.rate)} / {modal.unit}
              </Pair>
              <Pair label="Material">{money(modal.build_up.material)}</Pair>
              <Pair label="Waste">{num((modal.build_up.waste || 0) * 100)}%</Pair>
              {['labour', 'plant'].map(
                (k) =>
                  modal.build_up[k + '_h'] != null && (
                    <Pair key={k} label={title(k)}>
                      {num(modal.build_up[k + '_h'])} h × {money(modal.build_up[k + '_rate'])}
                    </Pair>
                  ),
              )}
              <section>
                <h3>Measured parts</h3>
                {modal.parts.map((part) => (
                  <Btn
                    key={part.id}
                    className="source"
                    disabled={!!pending}
                    onClick={() => {
                      show(null)
                      tab('Model')
                      pick(part.id)
                    }}
                  >
                    {part.id}
                    <strong>
                      {num(part.quantity)} {modal.unit}
                    </strong>
                    <ChevronRight />
                  </Btn>
                ))}
              </section>
            </>
          )}
          {alert}
        </Modal>
      )}
    </>
  )
}
createRoot(document.querySelector('#root')).render(
  <Family>
    <Toasts>
      <App />
    </Toasts>
  </Family>,
)
