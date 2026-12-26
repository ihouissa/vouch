// Money for both kinds of client. The sums are plain functions, so an app can test them and use its own.
import { useState, type ReactNode } from 'react'
import { Check } from 'lucide-react'
import { Money, Num, useFamily } from './family'
import { Button, Checkbox } from './controls'
import { Bar, Facts, Hero, Tag } from './pieces'

const cent = (n: number) => Math.round((n + Number.EPSILON) * 100) / 100

export type QuoteLine = { id: string; name: string; price: number }
export function quoteSum({ lines, extras, chosen, tax, deposit }: { lines: QuoteLine[]; extras: QuoteLine[]; chosen: string[]; tax: number; deposit: number }) {
  const sub = cent([...lines, ...extras.filter(e => chosen.includes(e.id))].reduce((s, l) => s + l.price, 0)), t = cent(sub * tax), total = cent(sub + t), now = cent(total * deposit)
  return { sub, tax: t, total, now, later: cent(total - now) }
}
/** A quote for a homeowner or landlord: their photo first, plain words, extras to choose, one clear price. */
export function Quote({ firm, title, intro, photo, lines, extras, chosen: c0 = [], tax, taxName, deposit, when, onAccept, onAsk }: { firm: ReactNode; title: string; intro: string; photo: { src: string; alt: string; at?: string }; lines: QuoteLine[]; extras: QuoteLine[]; chosen?: string[]; tax: number; taxName: string; deposit: number; when: string; onAccept?: (chosen: string[], total: number) => void; onAsk?: () => void }) {
  const { words } = useFamily(), [chosen, setChosen] = useState(c0), [yes, setYes] = useState(false), s = quoteSum({ lines, extras, chosen, tax, deposit })
  return <main className="fam-doc"><p style={{ marginBottom: 12 }}><bdi>{firm}</bdi></p><Hero src={photo.src} alt={photo.alt} at={photo.at}><h1>{title}</h1></Hero>
    <div className="fam-doc-cols"><div><p style={{ fontSize: 'var(--fam-text-large)' }}>{intro}</p><h2 className="fam-group-title">{words.work}</h2><table className="fam-table"><thead className="fam-hide"><tr><th>{words.work}</th><th>{words.price}</th></tr></thead><tbody>{lines.map(l => <tr key={l.id}><td>{l.name}</td><td className="end"><Money value={l.price} /></td></tr>)}</tbody></table>
      {!!extras.length && <><h2 className="fam-group-title">{words.extras}</h2>{extras.map(e => <label key={e.id} className="fam-extra"><Checkbox checked={chosen.includes(e.id)} disabled={yes} onCheckedChange={on => setChosen(on ? [...chosen, e.id] : chosen.filter(x => x !== e.id))} /><span>{e.name}</span><Money value={e.price} /></label>)}</>}</div>
      <aside className="fam-card" aria-label={words.total}><p className="fam-soft">{words.total}</p><p className="fam-figure" aria-live="polite"><Money value={s.total} cents /></p><p className="fam-soft">{when}</p><Facts rows={[{ name: words.beforeTax, value: <Money value={s.sub} cents /> }, { name: taxName, value: <Money value={s.tax} cents /> }, { name: words.payNow, value: <Money value={s.now} cents /> }, { name: words.payEnd, value: <Money value={s.later} cents /> }]} />
        {yes ? <p className="fam-decided" role="status"><Check className="fam-icon" aria-hidden />{words.accepted}<Button kind="quiet" autoFocus onClick={() => setYes(false)}>{words.undo}</Button></p> : <><Button kind="main" wide onClick={() => { setYes(true); onAccept?.(chosen, s.total) }}>{words.accept}</Button><Button wide onClick={onAsk}>{words.ask}</Button></>}</aside></div></main>
}

/** before and now are percentages of the work that is finished. */
export type ClaimLine = { id: string; name: string; price: number; before: number; now: number }
export type Variation = ClaimLine & { agreed: boolean }
export function claimSum({ lines, variations, keep, tax }: { lines: ClaimLine[]; variations: Variation[]; keep: number; tax: number }) {
  const part = (l: ClaimLine) => cent(l.price * (l.now - l.before) / 100), add = (a: ClaimLine[]) => cent(a.reduce((s, l) => s + part(l), 0))
  const work = add(lines), changes = add(variations.filter(v => v.agreed)), gross = cent(work + changes), kept = cent(gross * keep), net = cent(gross - kept), t = cent(net * tax)
  return { part, work, changes, gross, kept, net, tax: t, pay: cent(net + t) }
}
/** A monthly claim to a builder: contract work, then changes to the contract, then money kept back. A change that is not agreed is shown, but not counted. */
export function Claim({ lines, variations, keep, tax, taxName }: { lines: ClaimLine[]; variations: Variation[]; keep: number; tax: number; taxName: string }) {
  const { words: w } = useFamily(), s = claimSum({ lines, variations, keep, tax }), pct = (n: number) => <Num>{n}%</Num>
  const body = (rows: (ClaimLine & { agreed?: boolean })[]) => rows.map(l => { const no = l.agreed === false; return <tr key={l.id}><td>{l.name}{l.agreed != null && <> <Tag tone={no ? 'soon' : undefined}>{no ? w.waiting : w.agreed}</Tag></>}<span className="fam-under fam-soft fam-small">{pct(l.before)} {w.to} {pct(l.now)}</span></td><td className="end fam-wide"><Money value={l.price} /></td><td className="fam-wide" style={{ minWidth: 120 }}>{pct(l.now)}<Bar value={l.now} label={`${l.name}: ${l.now}%`} /></td><td className="end fam-wide fam-soft"><Money value={l.price * l.before / 100} /></td><td className="end">{no ? <span className="fam-soft">{w.notInClaim}</span> : <b><Money value={s.part(l)} /></b>}</td></tr> })
  const head = (t: string) => <tr><th colSpan={5} scope="rowgroup"><b>{t}</b></th></tr>
  return <><table className="fam-table"><thead><tr><th scope="col">{w.work}</th><th scope="col" className="end fam-wide">{w.price}</th><th scope="col" className="fam-wide">{w.done}</th><th scope="col" className="end fam-wide">{w.before}</th><th scope="col" className="end">{w.thisMonth}</th></tr></thead><tbody>{head(w.contract)}{body(lines)}</tbody><tbody>{head(w.variations)}{body(variations)}</tbody></table>
    <div className="fam-sum"><Facts rows={[{ name: w.contract, value: <Money value={s.work} cents /> }, { name: w.variations, value: <Money value={s.changes} cents /> }, { name: <>{w.keptBack}, {pct(keep * 100)}</>, value: <Money value={-s.kept} cents /> }, { name: taxName, value: <Money value={s.tax} cents /> }, { name: w.toBePaid, value: <Money value={s.pay} cents />, total: true }]} /></div></>
}
