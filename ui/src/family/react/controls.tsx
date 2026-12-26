// Controls on Base UI. The look is in family.css; here is only behaviour and words.
import type { ComponentProps, ReactNode } from 'react'
import { Button as B } from '@base-ui/react/button'
import { Checkbox as C } from '@base-ui/react/checkbox'
import { Dialog as D } from '@base-ui/react/dialog'
import { Field as F } from '@base-ui/react/field'
import { Menu as M } from '@base-ui/react/menu'
import { NumberField as N } from '@base-ui/react/number-field'
import { Radio } from '@base-ui/react/radio'
import { RadioGroup } from '@base-ui/react/radio-group'
import { Select as S } from '@base-ui/react/select'
import { Switch as W } from '@base-ui/react/switch'
import { Tabs as T } from '@base-ui/react/tabs'
import { Toast } from '@base-ui/react/toast'
import { Toggle } from '@base-ui/react/toggle'
import { ToggleGroup } from '@base-ui/react/toggle-group'
import { Tooltip } from '@base-ui/react/tooltip'
import { Check, ChevronDown, CircleAlert, Minus, Plus, X, type LucideIcon } from 'lucide-react'
import { cx, useFamily } from './family'

type Kind = 'main' | 'plain' | 'quiet' | 'danger'
export function Button({ kind = 'plain', icon: I, wide, busy, className, children, ...p }: Omit<ComponentProps<typeof B>, 'className'> & { kind?: Kind; icon?: LucideIcon; wide?: boolean; busy?: boolean; className?: string }) {
  return <B className={cx('fam-btn', className)} data-kind={kind} data-wide={wide || undefined} aria-busy={busy || undefined} {...p}>{I && <I className="fam-icon" aria-hidden />}{children}</B>
}
/** A button with only an icon. It always has a name, and shows it as a tip. */
export function IconButton({ label, icon: I, kind = 'quiet', className, ...p }: Omit<ComponentProps<typeof B>, 'className' | 'children'> & { label: string; icon: LucideIcon; kind?: Kind; className?: string }) {
  return <Tip text={label}><B className={cx('fam-btn', className)} data-kind={kind} data-icon aria-label={label} {...p}><I className="fam-icon" aria-hidden /></B></Tip>
}
export function Tip({ text, children }: { text: string; children: React.ReactElement }) {
  return <Tooltip.Root><Tooltip.Trigger render={children} /><Tooltip.Portal><Tooltip.Positioner sideOffset={8} style={{ zIndex: 70 }}><Tooltip.Popup className="fam-tip">{text}</Tooltip.Popup></Tooltip.Positioner></Tooltip.Portal></Tooltip.Root>
}

/** A name, a control, help and a fault message, joined for screen readers. */
export function Field({ label, help, error, children }: { label: string; help?: string; error?: string; children: ReactNode }) {
  return <F.Root className="fam-field" invalid={!!error}><F.Label className="fam-label">{label}</F.Label>{children}{help && <F.Description className="fam-help">{help}</F.Description>}{error && <F.Error match className="fam-error"><CircleAlert className="fam-icon" aria-hidden />{error}</F.Error>}</F.Root>
}
export const Input = ({ className, ...p }: Omit<ComponentProps<typeof F.Control>, 'className'> & { className?: string }) => <F.Control className={cx('fam-input', className)} {...p} />
export const TextArea = ({ className, ...p }: Omit<ComponentProps<'textarea'>, 'ref' | 'defaultValue' | 'value' | 'onChange'> & { defaultValue?: string }) => <F.Control className={cx('fam-input', className)} {...(p as object)} render={<textarea />} />
export function NumberInput({ label, step = 1, ...p }: Omit<ComponentProps<typeof N.Root>, 'className'> & { label?: string }) {
  const { words, locale } = useFamily()
  return <N.Root step={step} locale={locale} {...p}><N.Group className="fam-group"><N.Decrement aria-label={words.less}><Minus className="fam-icon" aria-hidden /></N.Decrement><N.Input aria-label={label} /><N.Increment aria-label={words.more}><Plus className="fam-icon" aria-hidden /></N.Increment></N.Group></N.Root>
}

export type Choice = { value: string; label: string }
export function Select({ items, label, ...p }: { items: Choice[]; label?: string; value?: string; defaultValue?: string; onValueChange?: (v: string | null) => void; disabled?: boolean; name?: string }) {
  return <S.Root items={items} {...p}><S.Trigger className="fam-input" aria-label={label}><S.Value /><S.Icon><ChevronDown className="fam-icon" aria-hidden /></S.Icon></S.Trigger>
    <S.Portal><S.Positioner sideOffset={6} alignItemWithTrigger={false} style={{ zIndex: 60 }}><S.Popup className="fam-popup"><S.List>{items.map(i => <S.Item key={i.value} value={i.value} className="fam-item"><S.ItemText>{i.label}</S.ItemText><S.ItemIndicator render={<Check className="fam-icon" aria-hidden />} /></S.Item>)}</S.List></S.Popup></S.Positioner></S.Portal></S.Root>
}
export const Checkbox = ({ className, ...p }: Omit<ComponentProps<typeof C.Root>, 'className'> & { className?: string }) =>
  <C.Root className={cx('fam-check', className)} {...p}><C.Indicator render={<span />}>{p.indeterminate ? <Minus className="fam-icon" aria-hidden /> : <Check className="fam-icon" aria-hidden />}</C.Indicator></C.Root>
export const Switch = ({ className, ...p }: Omit<ComponentProps<typeof W.Root>, 'className'> & { className?: string }) => <W.Root className={cx('fam-switch', className)} {...p} />
/** A tick box or switch with its words. The whole line can be pressed. */
export const Option = ({ children, control }: { children: ReactNode; control: ReactNode }) => <label className="fam-option">{control}<span>{children}</span></label>
export function Radios({ items, label, ...p }: { items: Choice[]; label: string; value?: string; defaultValue?: string; onValueChange?: (v: string) => void }) {
  return <RadioGroup aria-label={label} {...p} onValueChange={v => p.onValueChange?.(v as string)}>{items.map(i => <label key={i.value} className="fam-option"><Radio.Root value={i.value} className="fam-radio" /><span>{i.label}</span></label>)}</RadioGroup>
}
/** Choose one of a few. One is always on. */
export function Segmented({ items, label, value, onChange }: { items: (Choice & { icon?: LucideIcon })[]; label: string; value: string; onChange: (v: string) => void }) {
  return <ToggleGroup className="fam-seg" aria-label={label} value={[value]} onValueChange={v => v[0] && onChange(v[0] as string)}>{items.map(i => <Toggle key={i.value} value={i.value}>{i.icon && <i.icon className="fam-icon" aria-hidden />}{i.label}</Toggle>)}</ToggleGroup>
}
export function Tabs({ items, label, defaultValue }: { items: (Choice & { panel: ReactNode })[]; label: string; defaultValue?: string }) {
  return <T.Root defaultValue={defaultValue ?? items[0].value} className="fam-stack"><T.List className="fam-seg" aria-label={label} style={{ justifySelf: 'start' }}>{items.map(i => <T.Tab key={i.value} value={i.value}>{i.label}</T.Tab>)}</T.List>{items.map(i => <T.Panel key={i.value} value={i.value}>{i.panel}</T.Panel>)}</T.Root>
}

export function Menu({ trigger, items }: { trigger: React.ReactElement; items: { label: string; icon?: LucideIcon; danger?: boolean; onPick?: () => void }[] }) {
  return <M.Root><M.Trigger render={trigger} /><M.Portal><M.Positioner sideOffset={6} align="end" style={{ zIndex: 60 }}><M.Popup className="fam-popup">{items.map(i => <M.Item key={i.label} className="fam-item" data-kind={i.danger ? 'danger' : undefined} onClick={i.onPick}>{i.icon && <i.icon className="fam-icon" aria-hidden />}<span>{i.label}</span></M.Item>)}</M.Popup></M.Positioner></M.Portal></M.Root>
}
/** A question or a short form. `wide` is for a list or a table. `side="end"` makes a panel at the edge. On a phone a dialog comes from the bottom. */
export function Dialog({ trigger, title, text, side, wide, children, foot, open, onOpenChange }: { trigger?: React.ReactElement; title: string; text?: string; side?: 'end'; wide?: boolean; children?: ReactNode; foot?: ReactNode; open?: boolean; onOpenChange?: (o: boolean) => void }) {
  const { words } = useFamily()
  return <D.Root open={open} onOpenChange={onOpenChange}>{trigger && <D.Trigger render={trigger} />}<D.Portal><D.Backdrop className="fam-backdrop" /><D.Popup className="fam-dialog" data-side={side} data-wide={wide || undefined}>
    <div className="fam-dialog-head"><D.Title>{title}</D.Title><D.Close className="fam-btn" data-kind="quiet" data-icon aria-label={words.close}><X className="fam-icon" aria-hidden /></D.Close></div>
    {text && <D.Description className="fam-soft">{text}</D.Description>}{children}{foot && <div className="fam-dialog-foot">{foot}</div>}
  </D.Popup></D.Portal></D.Root>
}
export const DialogClose = ({ kind = 'plain', children }: { kind?: Kind; children: ReactNode }) => <D.Close className="fam-btn" data-kind={kind}>{children}</D.Close>

/** Short news at the edge of the screen. Wrap the app in <Toasts>, then call useToast()('Saved'). */
export function Toasts({ children }: { children: ReactNode }) { return <Toast.Provider>{children}<ToastList /></Toast.Provider> }
function ToastList() {
  const { toasts } = Toast.useToastManager(), { words } = useFamily()
  return <Toast.Portal><Toast.Viewport className="fam-toasts">{toasts.map(t => <Toast.Root key={t.id} toast={t} className="fam-toast"><Toast.Content render={<div />}><Toast.Title render={<b />} /><Toast.Description /></Toast.Content>{t.actionProps && <Toast.Action className="fam-btn" />}<Toast.Close className="fam-btn" data-icon aria-label={words.dismiss}><X className="fam-icon" aria-hidden /></Toast.Close></Toast.Root>)}</Toast.Viewport></Toast.Portal>
}
export function useToast() {
  const m = Toast.useToastManager(), { words } = useFamily()
  return (title: string, o: { text?: string; undo?: () => void } = {}) => { const id: string = m.add({ title, description: o.text, ...(o.undo ? { actionProps: { children: words.undo, onClick: () => { o.undo?.(); m.close(id) } } } : {}) }); return id }
}
