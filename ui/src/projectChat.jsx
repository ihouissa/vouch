import { useEffect, useRef, useState } from 'react'
import {
  ArrowUp,
  ChevronRight,
  ChevronsDown,
  ChevronsUp,
  History,
  MessageSquare,
  Paperclip,
  Plus,
  X,
} from 'lucide-react'
import { createPortal } from 'react-dom'
import { Btn, useCompact } from './kit'
import { Note } from './family/react'

// The namespace changes when the server creates a new browser workspace.
// Replies may include short quotes. Never store the cookie, full documents or meshes here.
let workspace = ''
export function setChatWorkspace(id) {
  workspace = id || ''
}
export const tabKey = (kind, project) => 'proven-' + kind + '/' + workspace + '/' + project
const keyFor = (project) => tabKey('chat', project)
function restore(project, seed) {
  try {
    const chats = workspace && JSON.parse(sessionStorage.getItem(keyFor(project)))
    if (
      Array.isArray(chats) &&
      chats.length &&
      chats.every(
        (c) =>
          Array.isArray(c) && c.every((t) => Array.isArray(t?.files) && typeof t.message === 'string'),
      )
    )
      return chats
  } catch {}
  return [seed ? [seed] : []]
}

export function SchemeSwitcher({ host, choices, selected, rev, submit, locked }) {
  if (!host || !choices?.length) return null
  const key = (c) => c.model || c.checksum
  if (selected && !choices.some((c) => key(c) === selected)) return null
  return createPortal(
    <select
      className="fam-input"
      aria-label="Compare schemes"
      disabled={locked}
      value={selected || 'base'}
      onChange={(e) => {
        const i = choices.findIndex((c) => key(c) === e.target.value)
        if (i < 0) submit('Discard preview')
        else submit('Preview option ' + (choices[i].name || i + 1), choices[i])
      }}
    >
      <option value="base">Base · R{rev}</option>
      {choices.map((c, i) => (
        <option key={i} value={key(c) || 'invalid' + i} disabled={!key(c)}>
          Option {c.name || i + 1} · {c.size || c.edit}
        </option>
      ))}
    </select>,
    host,
  )
}

export function ProjectChat({
  project,
  rev,
  selection,
  clearSelection,
  welcome,
  examples,
  send,
  render,
  actions,
  tools,
  busy,
  draft,
  setDraft,
  onFiles,
  hidden,
  collapse,
  status,
  seed,
  controls,
}) {
  const [chats, update] = useState(() => restore(project, seed))
  const compact = useCompact()
  const [expanded, setExpanded] = useState(false)
  useEffect(() => {
    if (hidden || !compact || status === 'Preview') setExpanded(false)
  }, [hidden, compact, status])
  const [history, browse] = useState(false)
  const [input, write] = useState('')
  const [waiting, wait] = useState(null)
  const [files, attach] = useState([])
  const [references, markReference] = useState([])
  const [stored, persisted] = useState(true)
  const [more, expand] = useState(false)
  const log = useRef(),
    field = useRef(),
    picker = useRef()
  const thread = chats[0]
  const attached = status === 'Preview' ? [] : files
  const locked = !!waiting || busy
  const value = draft ?? input
  const change = setDraft || write
  useEffect(() => {
    try {
      if (workspace) sessionStorage.setItem(keyFor(project), JSON.stringify(chats))
    } catch {
      persisted(false)
    }
  }, [chats, project])
  useEffect(() => {
    const el = log.current
    if (!el) return
    const latest = [...el.querySelectorAll('.exchange')].at(-1)
    const start = status === 'Preview' ? latest?.querySelector('.chatAttribution') : latest
    el.scrollTop = !start
      ? 0
      : more
        ? el.scrollHeight
        : Math.min(
            el.scrollHeight - el.clientHeight,
            start.getBoundingClientRect().top - el.getBoundingClientRect().top + el.scrollTop - 10,
          )
  }, [thread, waiting, hidden, status, history, more])
  async function submit(raw, choice) {
    const message = raw.trim() || (attached.length ? 'Build a model from these drawings' : '')
    if (!message || locked) return
    if (attached.length && choice) return
    const turn = { message, rev, selection, files: attached.map((f) => f.name) }
    wait(turn)
    change('')
    browse(false)
    expand(false)
    let outcome
    try {
      outcome = { reply: await send(message, thread, attached, choice, references) }
      if (attached.length) {
        attach([])
        markReference([])
      }
    } catch (e) {
      outcome = { error: e.message }
    } finally {
      update(([active, ...previous]) => [[...active, { ...turn, ...outcome }].slice(-40), ...previous])
      wait(null)
    }
  }
  function switchTo(index) {
    const next = index < 0 ? [] : chats[index]
    update([next, ...chats.filter((c, i) => c.length && i !== index)].slice(0, 8))
    change('')
    attach([])
    markReference([])
    browse(false)
    expand(false)
    field.current?.focus()
  }
  useEffect(() => {
    if (status === 'Preview') browse(false)
  }, [status])
  const turns = waiting ? [...thread, waiting] : thread
  return (
    <>
      {controls?.(thread, submit, locked || !!attached.length)}
      <div
        className="projectChat fam-float"
        aria-label="Project chat"
        role="region"
        hidden={hidden}
        data-expanded={expanded || undefined}
        onKeyDown={(event) => {
          if (event.key === 'Escape') setExpanded(false)
        }}
      >
        <div className="chatHead">
          {!compact && <MessageSquare />}
          <strong>Project chat</strong>
          <span className="chatRev">{status || 'R' + rev}</span>
          {compact && (
            <Btn
              label={expanded ? 'Shrink chat' : 'Expand chat'}
              icon={expanded ? ChevronsDown : ChevronsUp}
              aria-expanded={expanded}
              onClick={() => setExpanded(!expanded)}
            />
          )}
          <Btn
            icon={Plus}
            label="New conversation"
            disabled={locked || status === 'Preview'}
            onClick={() => switchTo(-1)}
          />
          <Btn
            icon={History}
            label="Chat history"
            aria-pressed={history}
            disabled={locked || status === 'Preview'}
            onClick={() => browse(!history)}
          />
          <Btn icon={X} label="Hide chat" onClick={collapse} />
        </div>
        {history ? (
          <div className="chatLog">
            <h3>Conversations in this tab</h3>
            {chats.map((c, i) => (
              <Btn
                className="chatExample"
                key={i}
                aria-pressed={!i}
                disabled={locked || status === 'Preview'}
                onClick={() => switchTo(i)}
              >
                {c[0]?.message || 'New conversation'} <ChevronRight />
              </Btn>
            ))}
            <small>
              Up to eight conversations with the last 40 exchanges each. Closing this tab clears them.
            </small>
          </div>
        ) : (
          <div className="chatLog" ref={log} role="log" aria-live="polite">
            {!turns.length && <div className="chatIntro">{welcome}</div>}
            {turns.map((turn, i) => (
              <div key={i} className="exchange">
                <div className="chatUser">
                  {turn.selection && <span>{turn.selection}</span>}
                  {!!turn.files.length && (
                    <details>
                      <summary>{turn.files.length} attached files</summary>
                      {turn.files.map((name, n) => (
                        <span key={n}>{name}</span>
                      ))}
                    </details>
                  )}
                  {turn.message}
                </div>
                <div className="chatAttribution">
                  Vouch · R{turn.rev}
                  {turn.rev !== rev && ' · Other revision'}
                </div>
                {turn === waiting ? (
                  <p role="status">{attached.length ? 'Reading files…' : 'Checking the project…'}</p>
                ) : turn.error ? (
                  <Note tone="late">
                    {turn.error}
                    <Btn disabled={locked} onClick={() => change(turn.message)}>
                      Edit request
                    </Btn>
                  </Note>
                ) : (
                  turn.reply && render(turn.reply, turn.rev, locked || !!attached.length, submit)
                )}
              </div>
            ))}
            {typeof actions === 'function' ? actions(submit) : actions}
            {(!turns.length || more) && (
              <div className="chatExamples">
                <h3>Try a request</h3>
                {examples.map((example) => (
                  <Btn
                    key={example}
                    className="chatExample"
                    disabled={locked || !!attached.length}
                    onClick={() => submit(example)}
                  >
                    {example}
                    <ChevronRight />
                  </Btn>
                ))}
              </div>
            )}
          </div>
        )}
        <div className="chatFoot">
          {!stored && <small>Tab storage is full. New replies may be lost on refresh.</small>}
          <div className="chatShortcuts">
            {!!turns.length && !history && (
              <Btn className="chatHint" onClick={() => expand(!more)}>
                {more ? 'Hide examples' : 'Show examples'}
              </Btn>
            )}
            {tools}
            {selection && (
              <Btn className="chatChip" icon={X} label="Clear chat selection" onClick={clearSelection}>
                {selection}
              </Btn>
            )}
          </div>
          {!!attached.length && (
            <div className="chatAttachments">
              <small>Tick the PDF drawings to model. Other files are references.</small>
              {attached.map((f, i) => (
                <div className="row" key={i}>
                  {/\.pdf$/i.test(f.name) && (
                    <input
                      className="fam-check"
                      type="checkbox"
                      aria-label={'Model ' + f.name}
                      checked={!references.includes(f)}
                      disabled={locked}
                      onChange={(e) =>
                        markReference(
                          e.target.checked ? references.filter((r) => r !== f) : [...references, f],
                        )
                      }
                    />
                  )}
                  <Btn
                    icon={X}
                    label={'Remove ' + f.name}
                    className="chatChip"
                    disabled={locked}
                    onClick={() => {
                      attach(files.filter((_, j) => j !== i))
                      markReference(references.filter((r) => r !== f))
                    }}
                  >
                    {f.name}
                  </Btn>
                </div>
              ))}
            </div>
          )}
          <form
            onSubmit={(e) => {
              e.preventDefault()
              submit(value)
            }}
          >
            <textarea
              className="fam-input"
              ref={field}
              id="instruction"
              aria-label="Message Vouch"
              placeholder={
                attached.length ? 'Build a model from these drawings' : 'Ask about the project…'
              }
              value={value}
              maxLength={1000}
              rows={2}
              onChange={(e) => change(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  submit(value)
                }
              }}
            />
            <div className="chatBar">
              {onFiles && (
                <>
                  <input
                    ref={picker}
                    hidden
                    type="file"
                    multiple
                    accept=".pdf,.docx,.xlsx,.txt,.csv,.png,.jpg,.jpeg"
                    aria-label="Attach drawings and references"
                    onChange={(e) => {
                      const added = [...e.target.files]
                      attach((existing) => [...existing, ...added])
                      e.target.value = ''
                    }}
                  />
                  <Btn
                    icon={Paperclip}
                    label="Attach drawings and references for a new study"
                    type="button"
                    disabled={locked || !onFiles.enabled}
                    onClick={() => picker.current.click()}
                  />
                </>
              )}
              <small>
                {attached.length
                  ? attached.length + ' files · New study'
                  : 'For review only · no engineering approval'}
              </small>
              <Btn
                kind={status === 'Preview' ? 'plain' : 'main'}
                className="sendChat"
                type="submit"
                icon={ArrowUp}
                label="Send message"
                disabled={locked || (!value.trim() && !attached.length)}
              />
            </div>
          </form>
        </div>
      </div>
    </>
  )
}
