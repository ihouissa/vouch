import { useEffect, useRef, useState } from 'react'
import { Ellipsis, ArrowLeft, ChevronRight, Download, Files, Upload } from 'lucide-react'
import { Building } from './building'
import { PaperTakeoff } from './paper'
import { Btn, Brand, ThemeMenu, useCompact } from './kit'
import { title, val } from './views'

import { Cite } from './cite'
import { Button, Menu } from './family/react'

function PackSearch({ pack, study, preview, busy, request, readFile }) {
  const [measure, start] = useState(false)
  const [query, search] = useState(''),
    [file, filter] = useState(''),
    [mode, setMode] = useState('all')
  const [selected, pick] = useState(null),
    [limit, more] = useState(50),
    [zoom, scale] = useState(1)
  const mark = useRef(null),
    paper = useRef(null)
  const docs = pack.documents
  const terms = query.trim().toLowerCase().split(/\s+/)
  const matches = []
  for (const doc of docs) {
    if (file && file !== doc.sha256) continue
    const entries = doc.entries.slice()
    for (const page of doc.pages)
      if (!page.count)
        entries.push({
          text: 'No readable text. Inspect the source image.',
          page: page.page,
          location: 'Page ' + page.page,
          method: page.method,
          warning: 'No readable text',
        })
    if (!entries.length)
      entries.push({ text: 'No readable text', location: 'Document', warning: 'No readable text' })
    for (const entry of entries) {
      const conflict = pack.conflicts.includes(entry.field)
      if (mode === 'issues' && !conflict && !entry.warning) continue
      if (mode === 'facts' && !entry.field) continue
      const haystack = [doc.name, entry.location, entry.text, entry.field, entry.value]
        .join(' ')
        .toLowerCase()
      if (!terms.every((t) => haystack.includes(t))) continue
      matches.push({ doc, entry, conflict })
    }
  }
  const active = matches[selected] || matches[0]
  const { doc, entry, conflict } = active || {}
  const box = entry?.box
  function focus() {
    if (!mark.current) return
    const port = paper.current.parentElement.parentElement
    const rect = mark.current.getBoundingClientRect(),
      outer = port.getBoundingClientRect()
    port.scrollBy(
      rect.left + rect.width / 2 - outer.left - port.clientWidth / 2,
      rect.top + rect.height / 2 - outer.top - port.clientHeight / 2,
    )
  }
  useEffect(() => {
    if (paper.current?.complete) focus()
  }, [entry, zoom])
  if (measure)
    return (
      <PaperTakeoff
        readFile={readFile}
        pack={pack}
        doc={doc}
        page={entry.page}
        request={request}
        close={() => start(false)}
      />
    )
  function reset() {
    pick(null)
    more(50)
    scale(1)
  }
  return (
    <>
      <div className="packFilters">
        <input
          className="fam-input"
          type="search"
          aria-label="Search tender pack"
          placeholder="Search text, file or measurement…"
          value={query}
          onChange={(e) => {
            search(e.target.value)
            reset()
          }}
        />
        <select
          className="fam-input"
          aria-label="Filter by file"
          value={file}
          onChange={(e) => {
            filter(e.target.value)
            reset()
          }}
        >
          <option value="">All {docs.length} files</option>
          {docs.map((d) => (
            <option key={d.sha256} value={d.sha256}>
              {d.name} · {d.sha256.slice(0, 6)}
            </option>
          ))}
        </select>
        <select
          className="fam-input"
          aria-label="Evidence type"
          value={mode}
          onChange={(e) => {
            setMode(e.target.value)
            reset()
          }}
        >
          <option value="all">All evidence</option>
          <option value="facts">Recognised fields</option>
          <option value="issues">Needs review</option>
        </select>
      </div>
      <div className="packEvidence">
        <div className="packHits" key={file + mode + query}>
          <h3>
            {matches.length} {matches.length === 1 ? 'match' : 'matches'}
          </h3>
          {matches.slice(0, limit).map(({ doc: d, entry: e, conflict: c }, i) => (
            <Btn
              className="source"
              key={i}
              aria-pressed={e === entry}
              onClick={() => {
                pick(i)
                if (innerWidth < 781)
                  document.querySelector('.packDetail')?.scrollIntoView({ block: 'start' })
              }}
            >
              <span>
                <small>
                  {d.name} · {e.location}
                </small>
                {e.text.slice(0, 190)}
                {e.text.length > 190 ? '…' : ''}
                {(c || e.warning) && (
                  <small className="flag">{e.warning || 'Different values · ' + title(e.field)}</small>
                )}
              </span>
            </Btn>
          ))}
          {limit < matches.length && <Btn onClick={() => more(limit + 50)}>Show more</Btn>}
        </div>
        <div className="packDetail">
          {entry ? (
            <>
              <div className="row wrap">
                <h2>{doc.name}</h2>
                {doc.kind === 'pdf' && entry.page && (
                  <Btn className="text" onClick={() => start(true)}>
                    Measure PDF
                  </Btn>
                )}
                {entry.page && (
                  <Btn onClick={() => scale(zoom === 1 ? 2 : 1)}>
                    {zoom === 1 ? 'Enlarge' : 'Fit page'}
                  </Btn>
                )}
              </div>
              <p>
                {entry.location} · {entry.method}
                {entry.confidence != null ? ' · OCR score ' + entry.confidence : ''} ·{' '}
                {doc.sha256.slice(0, 12)}
              </p>
              <p className="extract">{entry.text}</p>
              {entry.field && (
                <p>
                  {title(entry.field)} · {val(entry.field, entry.value)}
                </p>
              )}
              {conflict && (
                <p className="notice">
                  Other values appear for this field. Check the element, scope and revision before using
                  it.
                </p>
              )}
              {study.tender?.id === pack.id && study.citable.includes(entry.field) && (
                <Cite
                  key={doc.sha256 + entry.location}
                  entry={entry}
                  file={doc.sha256}
                  index={doc.entries.indexOf(entry)}
                  study={study}
                  preview={preview}
                  busy={busy}
                />
              )}
              {entry.warning && <p className="notice">{entry.warning}</p>}
              {entry.page ? (
                <div className="paper">
                  <div style={{ width: zoom * 100 + '%' }}>
                    <img
                      key={doc.sha256 + entry.page}
                      ref={paper}
                      onLoad={focus}
                      src={'/api/packs/' + pack.id + '/' + doc.sha256 + '/' + entry.page}
                      alt={doc.name + ' page ' + entry.page}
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
              ) : (
                <div>
                  {doc.entries
                    .slice(Math.max(0, doc.entries.indexOf(entry) - 3), doc.entries.indexOf(entry) + 4)
                    .map((other) => (
                      <p key={other.location} className={entry === other ? 'extract' : ''}>
                        <small>{other.location}</small>
                        {other.text}
                      </p>
                    ))}
                </div>
              )}
            </>
          ) : (
            <p>No matching evidence. Try a different term or file.</p>
          )}
        </div>
      </div>
    </>
  )
}

function DrawingSelection({ pack, request, opened }) {
  const [selected, set] = useState([]),
    [busy, work] = useState(false),
    [error, fail] = useState('')
  const choices = pack.documents.filter((d) => d.kind === 'pdf')
  async function build() {
    work(true)
    fail('')
    try {
      opened(await request('projects', { pack: pack.id, selected }))
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  if (!choices.length) return null
  return (
    <details className="createFromPack">
      <summary>Create a study from selected PDFs</summary>
      <p>
        Only selected drawings enter the warehouse model. Check other pack evidence separately. Use
        labelled metric drawings with a sheet number, revision and scale.
      </p>
      <div className="row wrap">
        <Btn disabled={busy} onClick={() => set(choices.map((d) => d.sha256))}>
          Select all PDFs
        </Btn>
        <Btn disabled={busy} onClick={() => set([])}>
          Clear
        </Btn>
      </div>
      {choices.map((d) => (
        <label key={d.sha256}>
          <input
            className="fam-check"
            type="checkbox"
            disabled={busy}
            checked={selected.includes(d.sha256)}
            onChange={(e) =>
              set(e.target.checked ? [...selected, d.sha256] : selected.filter((k) => k !== d.sha256))
            }
          />
          {d.name} ·{' '}
          {d.pages
            .map((p) => (p.sheet ? p.sheet + ' rev ' + (p.revision || '?') : 'Page ' + p.page))
            .join(', ')}
        </label>
      ))}
      <Btn className="primary" disabled={!selected.length || busy} onClick={build}>
        {busy
          ? 'Checking drawings…'
          : 'Create study from ' + selected.length + (selected.length === 1 ? ' PDF' : ' PDFs')}
      </Btn>
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
    </details>
  )
}

export function TenderLibrary({
  request,
  readFile,
  close,
  opened,
  initial,
  study,
  preview,
  previewBusy,
  previewError,
}) {
  const [building, model] = useState(false)
  const [controls, setControls] = useState(null)
  const compact = useCompact()
  const [list, setList] = useState([]),
    [pack, setPack] = useState(null),
    [name, rename] = useState(''),
    [files, choose] = useState([])
  const [busy, work] = useState(false),
    [error, fail] = useState('')
  useEffect(() => {
    if (initial) {
      open(initial)
      return
    }
    request('packs')
      .then(setList)
      .catch((e) => fail(e.message))
  }, [])
  async function open(id) {
    work(true)
    fail('')
    try {
      if (!id && (files.length > 20 || files.reduce((n, f) => n + f.size, 0) > 20000000))
        throw new Error('Use up to 20 files and 20 MB total.')
      const example = id === 'office' || id === 'worked-office'
      const result = example
        ? await request('packs/' + id, {})
        : id
          ? await request('packs/' + id)
          : await request('packs', {
              title: name,
              files: await Promise.all(
                files.map(async (f) => ({ name: f.name, body: await readFile(f) })),
              ),
            })
      setPack(result)
      model(example)
      setList(await request('packs'))
      rename('')
      choose([])
    } catch (e) {
      fail(e.message)
    } finally {
      work(false)
    }
  }
  function goBack() {
    fail('')
    model(false)
    pack ? setPack(null) : close()
  }
  return (
    <div className={building ? 'packLibrary hasStudio' : 'packLibrary'}>
      <div className="row wrap packHeader">
        <div className="row packName">
          {(!building || compact) && <Brand symbol={compact} />}
          {!(building && compact) && (
            <Btn
              label={pack ? 'All tender packs' : 'Back to study'}
              disabled={busy}
              icon={ArrowLeft}
              onClick={goBack}
            />
          )}
          <h1 title={pack?.title}>
            {pack ? (compact && building ? pack.title.split(' · ')[0] : pack.title) : 'Tender packs'}
          </h1>
        </div>
        <div className="row packActions">
          <div ref={setControls} className="row panelControls" />
          <ThemeMenu />
          {pack && compact ? (
            <Menu
              trigger={<Button icon={Ellipsis} kind="quiet" data-icon="" aria-label="Pack actions" />}
              items={[
                {
                  label: building ? 'Search and measure' : 'Building model',
                  onPick: () => model(!building),
                },
                {
                  label: 'Evidence CSV',
                  icon: Download,
                  onPick: () => {
                    window.location.href = '/api/packs/' + pack.id + '/register.csv'
                  },
                },
                ...(building ? [{ label: 'All tender packs', icon: ArrowLeft, onPick: goBack }] : []),
                { label: 'Back to study', onPick: close },
              ]}
            />
          ) : pack ? (
            <div className="row wrap">
              <Btn aria-pressed={building} className="text" onClick={() => model(!building)}>
                {building ? 'Search and measure' : 'Building model'}
              </Btn>
              <a href={'/api/packs/' + pack.id + '/register.csv'} download>
                <Download />
                Evidence CSV
              </a>
              <Btn disabled={busy} onClick={close}>
                Back to study
              </Btn>
            </div>
          ) : (
            <small>{!compact && 'Local files · '}Test data only</small>
          )}
        </div>
      </div>
      {error && (
        <p className="notice" role="alert">
          {error}
        </p>
      )}
      {pack && building ? (
        <Building
          controls={controls}
          pack={pack}
          readFile={readFile}
          request={request}
          back={() => model(false)}
        />
      ) : pack ? (
        <>
          <div className="packSummary">
            <p>
              {pack.documents.length} {pack.documents.length === 1 ? 'file' : 'files'} ·{' '}
              {pack.duplicates.length} {pack.duplicates.length === 1 ? 'duplicate' : 'duplicates'} ·{' '}
              {pack.conflicts.length} {pack.conflicts.length === 1 ? 'field' : 'fields'} with different
              values. Check source pages and OCR before use.
            </p>
            {pack.conflicts.length > 0 && (
              <p className="flag">Review {pack.conflicts.map(title).join(', ')} under Needs review.</p>
            )}
            <DrawingSelection pack={pack} request={request} opened={opened} />
          </div>
          {previewError}
          <PackSearch
            readFile={readFile}
            request={request}
            key={pack.id}
            pack={pack}
            study={study}
            preview={preview}
            busy={previewBusy}
          />
        </>
      ) : (
        <div className="packStart">
          <section className="results rateEditor">
            <h2>Index a tender pack</h2>
            <p>
              Search local PDFs, Word paragraphs and tables, spreadsheet rows and text. Scans and images
              use local OCR. Formulas are shown as text.
            </p>
            <label>
              Pack name
              <input
                className="fam-input"
                disabled={busy}
                value={name}
                maxLength={180}
                onChange={(e) => rename(e.target.value)}
              />
            </label>
            <label>
              Source files
              <input
                type="file"
                accept=".pdf,.png,.jpg,.jpeg,.docx,.xlsx,.csv,.txt"
                multiple
                disabled={busy}
                onChange={(e) => choose([...e.target.files])}
              />
            </label>
            <p>
              Up to 20 files, 20 MB total and 100 PDF pages or images. Use test data only. This browser
              cookie provides access.
            </p>
            <Btn
              className="primary"
              icon={Upload}
              disabled={busy || !name.trim() || !files.length}
              onClick={() => open()}
            >
              {busy ? 'Reading files…' : 'Index files'}
            </Btn>
          </section>
          <section className="results">
            <h2>Worked office</h2>
            <p>
              Compare two designs, inspect the stair, and trace costs to the drawing. Includes a
              programme, sample site records and a gravity study. All data is for training.
            </p>
            <Btn kind="plain" disabled={busy} onClick={() => open('worked-office')}>
              Open worked office
            </Btn>
            <h2>Try a building model</h2>
            <p>
              Explore a two-level office with measured rooms, openings and a flat roof. The example uses
              a synthetic drawing. Changes stay in this browser.
            </p>
            <Btn disabled={busy} onClick={() => open('office')}>
              Open office example
            </Btn>
            <h2>Saved packs</h2>
            {list.map((item) => (
              <Btn
                className="source"
                icon={Files}
                disabled={busy}
                key={item.id}
                onClick={() => open(item.id)}
              >
                <span>
                  {item.title}
                  <small>{item.id.slice(0, 12)}</small>
                </span>
                <ChevronRight />
              </Btn>
            ))}
            {!list.length && <p>Saved packs will appear here.</p>}
          </section>
        </div>
      )}
    </div>
  )
}
