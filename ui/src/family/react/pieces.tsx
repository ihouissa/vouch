// Shared pieces: page frame, lists, suggestion, chat, states, photos, charts, the big stage, and the site screens.
import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowLeft, Bell, Check, CircleCheck, Clock, PanelLeftClose, PanelLeftOpen, PanelRightClose, PanelRightOpen, Pencil, Send, Sparkles, TriangleAlert, Undo2, X, type LucideIcon } from 'lucide-react'
import { cx, Logo, Num, useFamily } from './family'
import { Button, IconButton, Segmented, TextArea } from './controls'

/** With `onPress` the item is a button, for something that opens on the same page. Without it, it is a link. */
export type NavItem = { id: string; label: string; icon: LucideIcon; href?: string; onPress?: () => void; disabled?: boolean; count?: number }
/** The frame of every page. Computer: menu at the side. Phone: menu at the bottom, so keep it to 5 items. `full` is for a stage. */
export function Shell({ app, name, nav, current, onNav, foot, full, logoBase, children }: { app: string; name: string; nav: NavItem[]; current: string; onNav?: (id: string) => void; foot?: ReactNode; full?: boolean; logoBase?: string; children: ReactNode }) {
  const { words } = useFamily()
  return <div className="fam-shell" data-rail={full || undefined}><nav className="fam-side" aria-label={words.menu}><Logo app={app} name={name} base={logoBase} kind={full ? 'symbol' : 'wordmark'} size={full ? 26 : 22} />
    {nav.map(n => { const here = n.id === current ? 'page' as const : undefined, inside = <><n.icon className="fam-icon" aria-hidden />{n.label}{!!n.count && <span className="fam-tag" data-tone="new"><Num>{n.count}</Num></span>}</>
      return n.onPress ? <button key={n.id} type="button" className="fam-nav" aria-current={here} disabled={n.disabled} onClick={n.onPress}>{inside}</button> : <a key={n.id} className="fam-nav" href={n.href ?? `#${n.id}`} aria-current={here} onClick={onNav && (e => { e.preventDefault(); onNav(n.id) })}>{inside}</a> })}
    {foot && <div className="fam-side-foot">{foot}</div>}</nav>
    <main className="fam-main" data-full={full || undefined}>{full ? children : <div className="fam-page">{children}</div>}</main></div>
}
export const PageHead = ({ title, text, children }: { title: ReactNode; text?: ReactNode; children?: ReactNode }) => <header className="fam-head"><div><h1>{title}</h1>{text && <p className="fam-soft">{text}</p>}</div>{children && <div className="fam-line">{children}</div>}</header>

/** ok, done: ink. wait: grey. soon, late: colour, because a person must look. */
export type Tone = 'ok' | 'done' | 'wait' | 'soon' | 'late'
const toneIcon = { ok: CircleCheck, done: CircleCheck, wait: Clock, soon: Bell, late: TriangleAlert }
export function State({ tone, children }: { tone: Tone; children: ReactNode }) { const I = toneIcon[tone]; return <span className="fam-state" data-tone={tone}><I className="fam-icon" aria-hidden /><span>{children}</span></span> }
export const Tag = ({ tone, children }: { tone?: 'soon' | 'late' | 'new'; children: ReactNode }) => <span className="fam-tag" data-tone={tone}>{children}</span>
export function Note({ tone, icon, children, action }: { tone?: 'soon' | 'late'; icon?: LucideIcon; children: ReactNode; action?: ReactNode }) { const I = icon ?? (tone === 'late' ? TriangleAlert : Bell); return <div className="fam-note" data-tone={tone} role={tone === 'late' ? 'alert' : 'status'}><I className="fam-icon" aria-hidden /><div>{children}</div>{action}</div> }
export const Bar = ({ value, label }: { value: number; label: string }) => <span className="fam-bar" role="progressbar" aria-label={label} aria-valuenow={Math.round(value)} aria-valuemin={0} aria-valuemax={100}><span style={{ width: `${value}%` }} /></span>

export type RowData = { id: string; title: string; text?: ReactNode; state?: { tone: Tone; text: string }; end?: ReactNode; photo?: string }
/** A list. `tight` is for a narrow panel. With `onPick` each row is a button. */
export function List({ rows, tight, current, onPick, label }: { rows: RowData[]; tight?: boolean; current?: string; onPick?: (id: string) => void; label?: string }) {
  return <ul className="fam-list" data-tight={tight || undefined} aria-label={label}>{rows.map(r => { const inside = <>{r.photo && <img src={r.photo} alt="" />}<span><b>{r.title}</b>{r.text && <span className="fam-soft">{r.text}</span>}</span>{r.state && <span data-under><State tone={r.state.tone}>{r.state.text}</State></span>}{r.end != null && <span>{r.end}</span>}</>
    return <li key={r.id}>{onPick ? <button className="fam-row" data-photo={r.photo ? '' : undefined} aria-pressed={current === undefined ? undefined : current === r.id} onClick={() => onPick(r.id)}>{inside}</button> : <div className="fam-row" data-photo={r.photo ? '' : undefined}>{inside}</div>}</li> })}</ul>
}
export const Facts = ({ rows }: { rows: { name: ReactNode; value: ReactNode; total?: boolean }[] }) => <dl className="fam-facts">{rows.flatMap((r, i) => [<dt key={'t' + i} data-total={r.total || undefined}>{r.name}</dt>, <dd key={'d' + i} data-total={r.total || undefined}>{r.value}</dd>])}</dl>
export const Numbers = ({ rows }: { rows: { name: string; value: ReactNode }[] }) => <dl className="fam-numbers">{rows.map(r => <div key={r.name}><dt>{r.name}</dt><dd>{r.value}</dd></div>)}</dl>

export type Answer = 'approve' | 'change' | 'reject'
/** Something is suggested; a person decides. It always says who suggests it and from what. The answer can be undone. */
export function Suggestion({ title, why, source, facts, onAnswer, plain, heading: H = 'h2' }: { title: string; why: ReactNode; source?: string; facts?: { name: ReactNode; value: ReactNode }[]; onAnswer?: (a: Answer | null) => void; plain?: boolean; heading?: 'h2' | 'h3' }) {
  const { words } = useFamily(), [a, setA] = useState<Answer | null>(null), first = useRef<HTMLButtonElement>(null)
  const say = (x: Answer | null) => { setA(x); onAnswer?.(x); if (!x) setTimeout(() => first.current?.focus()) }
  const [Icon, word] = a === 'approve' ? [Check, words.approved] as const : a === 'change' ? [Pencil, words.changed] as const : [X, words.rejected] as const
  return <section className={plain ? 'fam-stack' : 'fam-card'} aria-label={title} style={plain ? { gap: 12 } : undefined}><p className="fam-by"><Sparkles className="fam-icon" aria-hidden />{words.suggested}{source && `. ${source}`}</p><H>{title}</H><div>{why}</div>{facts && <Facts rows={facts} />}
    {a ? <p className="fam-decided" role="status"><Icon className="fam-icon" aria-hidden />{word}<Button kind="quiet" icon={Undo2} autoFocus onClick={() => say(null)}>{words.undo}</Button></p>
      : <div className="fam-decide"><Button ref={first} kind="main" icon={Check} onClick={() => say('approve')}>{words.approve}</Button><Button onClick={() => say('change')}>{words.change}</Button><Button onClick={() => say('reject')}>{words.reject}</Button></div>}</section>
}

export type Message = { who: string; text: ReactNode; me?: boolean; at?: string }
export function Chat({ messages, onSend, label }: { messages: Message[]; onSend?: (t: string) => void; label: string }) {
  const { words } = useFamily(), form = useRef<HTMLFormElement>(null)
  return <section className="fam-stack" aria-label={label}><div className="fam-chat" role="log" aria-label={label}>{messages.map((m, i) => <div key={i} className="fam-say" data-me={m.me || undefined}><span className="fam-small fam-soft">{m.who}{m.at && `, ${m.at}`}</span><div>{m.text}</div></div>)}</div>
    {onSend && <form ref={form} className="fam-write" onSubmit={e => { e.preventDefault(); const f = e.currentTarget, t = String(new FormData(f).get('t') ?? '').trim(); if (t) { onSend(t); f.reset() } }}><TextArea name="t" rows={1} aria-label={words.write} placeholder={words.write} onKeyDown={e => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); form.current?.requestSubmit() } }} /><IconButton type="submit" kind="main" icon={Send} label={words.send} /></form>}</section>
}

export const Empty = ({ icon: I, title, text, children }: { icon: LucideIcon; title: string; text: string; children?: ReactNode }) => <div className="fam-empty"><I className="fam-icon" aria-hidden /><h3>{title}</h3><p>{text}</p>{children}</div>
export function Broken({ title, text, onRetry }: { title: string; text: string; onRetry: () => void }) { const { words } = useFamily(); return <div role="alert"><Empty icon={TriangleAlert} title={title} text={text}><Button onClick={onRetry}>{words.retry}</Button></Empty></div> }
export function Loading({ rows = 3 }: { rows?: number }) { const { words } = useFamily(); return <div role="status"><span className="fam-hide">{words.loading}</span><ul className="fam-list" aria-hidden>{Array.from({ length: rows }, (_, i) => <li key={i} className="fam-row"><span><span className="fam-ghost" style={{ width: `${70 - i * 9}%` }} /><span className="fam-ghost" style={{ width: '40%', marginTop: 8 }} /></span><span className="fam-ghost" /><span className="fam-ghost" style={{ width: 64 }} /></li>)}</ul></div> }

export type Photo = { src: string; text: string }
export const Hero = ({ src, alt, at, children }: { src: string; alt: string; at?: string; children?: ReactNode }) => <figure className="fam-hero" style={at ? { ['--at' as string]: at } : undefined}><img src={src} alt={alt} />{children && <figcaption>{children}</figcaption>}</figure>
export const Photos = ({ items }: { items: Photo[] }) => <div className="fam-photos">{items.map(p => <figure key={p.src + p.text}><img src={p.src} alt="" /><figcaption>{p.text}</figcaption></figure>)}</div>

/** Allowed against used. A bar over its line turns red and says so in words. */
export function BarChart({ rows, format, label, over }: { rows: { name: string; value: number; plan?: number }[]; format: (n: number) => ReactNode; label: string; over: string }) {
  const { words } = useFamily(), max = Math.max(...rows.flatMap(r => [r.value, r.plan ?? 0])) * 1.04
  return <figure className="fam-chart" aria-label={label}>{rows.map(r => { const o = r.plan != null && r.value > r.plan; return <div key={r.name} className="fam-chart-row"><span>{r.name}{o && <State tone="late">{over}</State>}</span><span className="fam-chart-bar"><i data-over={o || undefined} style={{ width: `${r.value / max * 100}%` }} />{r.plan != null && <u style={{ insetInlineStart: `${r.plan / max * 100}%` }} />}</span><span>{format(r.value)}</span></div> })}
    {rows.some(r => r.plan != null) && <figcaption className="fam-key"><span><i />{words.actual}</span><span><i data-line />{words.plan}</span></figcaption>}</figure>
}
export function ColumnChart({ rows, format, label, height = 120 }: { rows: { name: string; value: number; now?: boolean }[]; format: (n: number) => ReactNode; label: string; height?: number }) {
  const max = Math.max(...rows.map(r => r.value))
  return <figure className="fam-columns" aria-label={label}>{rows.map(r => <div key={r.name} data-now={r.now || undefined}><span>{format(r.value)}</span><i style={{ height: r.value / max * height }} /><span>{r.name}</span></div>)}</figure>
}

export type StagePanel = 'start' | 'end' | 'none'
export type StageHidden = { start?: boolean; end?: boolean }
const recall = (key?: string): StageHidden => { try { return key ? JSON.parse(localStorage.getItem(key) ?? '{}') ?? {} : {} } catch { return {} } }
/** The model, plan or map fills the screen. Panels float on it.
    Phone: one panel shows at a time, under the picture. The app can choose it: give `show` and `onShow`. Or give only `defaultShow`.
    Computer: a person can hide each panel, and a button waits in its place. `remember` is a name under which this browser keeps that.
    The app can also decide: give `hidden` and `onHidden`. The two do not touch each other. */
export function Stage({ title, view, start, end, tools, startName, endName, viewName, show, defaultShow = 'end', onShow, hidden, onHidden, remember }: { title: string; view: ReactNode; start?: ReactNode; end?: ReactNode; tools?: ReactNode; startName: string; endName: string; viewName: string; show?: StagePanel; defaultShow?: StagePanel; onShow?: (p: StagePanel) => void; hidden?: StageHidden; onHidden?: (h: StageHidden) => void; remember?: string }) {
  const { words } = useFamily(), [ownShow, setShow] = useState(defaultShow), [ownHidden, setHidden] = useState(() => recall(remember)), box = useRef<HTMLDivElement>(null), used = useRef<'start' | 'end' | null>(null)
  const now = show ?? ownShow, off = hidden ?? ownHidden, pick = (p: StagePanel) => { setShow(p); onShow?.(p) }
  const put = (p: 'start' | 'end', h: boolean) => { const next = { ...off, [p]: h }; used.current = p; setHidden(next); onHidden?.(next); if (remember) try { localStorage.setItem(remember, JSON.stringify(next)) } catch { /* private window */ } }
  // The button that a person used is gone. Go to its partner, so that the keyboard does not lose its place.
  useEffect(() => { const p = used.current; used.current = null; if (p) box.current?.querySelector<HTMLElement>(`[data-panel="${p}"]`)?.focus({ preventScroll: true }) }, [off.start, off.end])
  const icons = { start: [PanelLeftClose, PanelLeftOpen], end: [PanelRightClose, PanelRightOpen] } as const
  const panel = (p: 'start' | 'end', name: string, body: ReactNode) => { const [Shut, Open] = icons[p]
    return <><section className={`fam-float fam-stage-${p}`} aria-label={name} tabIndex={0}><div className="fam-stage-head"><span>{name}</span>{!off[p] && <Button kind="quiet" data-icon="" data-panel={p} aria-label={`${words.hide}: ${name}`} onClick={() => put(p, true)}><Shut className="fam-icon fam-flip" aria-hidden /></Button>}</div>{body}</section>
      {off[p] && <div className="fam-float fam-stage-open" data-side={p}><Button data-panel={p} aria-label={`${words.open}: ${name}`} onClick={() => put(p, false)}><Open className="fam-icon fam-flip" aria-hidden />{name}</Button></div>}</> }
  return <div ref={box} className="fam-stage" data-show={now} data-hide={[off.start && 'start', off.end && 'end'].filter(Boolean).join(' ') || undefined}><h1 className="fam-hide">{title}</h1><div className="fam-stage-switch"><Segmented label={words.panel} value={now} onChange={v => pick(v as StagePanel)} items={[...(start ? [{ value: 'start', label: startName }] : []), { value: 'none', label: viewName }, ...(end ? [{ value: 'end', label: endName }] : [])]} /></div>
    <div className="fam-stage-view">{view}</div>{start && panel('start', startName, start)}{tools && <div className="fam-stage-tools"><div className="fam-float" role="toolbar" aria-label={viewName}>{tools}</div></div>}{end && panel('end', endName, end)}</div>
}

/** One question on the whole screen, for a phone on site. Two large answers, and one more under them. */
export function Ask({ step, of, question, text, picture, yes, no, other, onAnswer, onBack }: { step: number; of: number; question: string; text?: ReactNode; picture?: ReactNode; yes: string; no: string; other?: string; onAnswer: (a: 'yes' | 'no' | 'other') => void; onBack?: () => void }) {
  const { words } = useFamily()
  return <div className="fam-ask" data-density="site"><div className="fam-ask-top">{onBack && <Button data-icon="" aria-label={words.back} onClick={onBack}><ArrowLeft className="fam-icon fam-flip" aria-hidden /></Button>}<Bar value={step / of * 100} label={`${step} / ${of}`} /><Num>{step} / {of}</Num></div>
    <h1>{question}</h1>{text && <p>{text}</p>}{picture}
    <div className="fam-ask-answers"><Button kind="main" onClick={() => onAnswer('yes')}>{yes}</Button><Button onClick={() => onAnswer('no')}>{no}</Button>{other && <Button kind="quiet" wide onClick={() => onAnswer('other')}>{other}</Button>}</div></div>
}
/** The large buttons at the bottom of a site screen. The first one is the main one. */
export const Actions = ({ items, className }: { items: { label: string; icon: LucideIcon; onPress?: () => void }[]; className?: string }) => <div className={cx('fam-actions', className)}>{items.map((a, i) => <Button key={a.label} kind={i ? 'plain' : 'main'} icon={a.icon} onClick={a.onPress}>{a.label}</Button>)}</div>
