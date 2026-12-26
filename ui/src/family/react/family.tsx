// What every part needs to know: words, money, direction. Put <Family> once around the app.
import { createContext, useContext, type ReactNode } from 'react'
import { DirectionProvider } from '@base-ui/react/direction-provider'
import { Tooltip } from '@base-ui/react/tooltip'

export const cx = (...c: (string | false | null | undefined)[]) => c.filter(Boolean).join(' ')

export const english = {
  approve: 'Approve', change: 'Change', reject: 'Reject', undo: 'Undo', close: 'Close', cancel: 'Cancel', back: 'Back', send: 'Send', retry: 'Try again', write: 'Write a message',
  approved: 'Approved by you', changed: 'Sent back for a change', rejected: 'Rejected by you', suggested: 'Suggested by AI', menu: 'Main', less: 'Less', more: 'More', loading: 'Loading', dismiss: 'Close this message',
  work: 'Work', price: 'Price', extras: 'Add if you like', total: 'Total', beforeTax: 'Before tax', payNow: 'To pay now', payEnd: 'At the end', accept: 'Accept the quote', ask: 'Ask a question', accepted: 'You accepted this quote',
  contract: 'Contract work', variations: 'Changes to the contract', done: 'Done', before: 'Claimed before', thisMonth: 'This month', keptBack: 'Money kept back', toBePaid: 'To be paid', agreed: 'Agreed', waiting: 'Not agreed yet', notInClaim: 'Not in this claim', to: 'to', panel: 'Show', hide: 'Hide', open: 'Show', plan: 'Allowed', actual: 'So far',
}
export type Words = typeof english
export const arabic: Words = {
  approve: 'موافقة', change: 'تعديل', reject: 'رفض', undo: 'تراجع', close: 'إغلاق', cancel: 'إلغاء', back: 'رجوع', send: 'إرسال', retry: 'حاول مرة أخرى', write: 'اكتب رسالة',
  approved: 'تمت موافقتك', changed: 'أُعيد للتعديل', rejected: 'رفضته أنت', suggested: 'اقتراح من الذكاء الاصطناعي', menu: 'الرئيسية', less: 'أقل', more: 'أكثر', loading: 'جارٍ التحميل', dismiss: 'إغلاق هذه الرسالة',
  work: 'العمل', price: 'السعر', extras: 'إضافات اختيارية', total: 'المجموع', beforeTax: 'قبل الضريبة', payNow: 'يُدفع الآن', payEnd: 'عند الانتهاء', accept: 'قبول عرض السعر', ask: 'اطرح سؤالًا', accepted: 'لقد قبلت عرض السعر',
  contract: 'أعمال العقد', variations: 'تغييرات العقد', done: 'المنجز', before: 'المطالبات السابقة', thisMonth: 'هذا الشهر', keptBack: 'المبلغ المحتجز', toBePaid: 'المستحق للدفع', agreed: 'متفق عليه', waiting: 'لم يُتفق عليه بعد', notInClaim: 'خارج هذه المطالبة', to: 'إلى', panel: 'عرض', hide: 'إخفاء', open: 'إظهار', plan: 'المسموح', actual: 'حتى الآن',
}

type Setup = { words: Words; locale: string; currency: string; dir: 'ltr' | 'rtl' }
const Ctx = createContext<Setup>({ words: english, locale: 'en-NZ', currency: 'NZD', dir: 'ltr' })
export const useFamily = () => useContext(Ctx)

export function Family({ children, ...p }: Partial<Setup> & { children: ReactNode }) {
  const v = { words: english, locale: 'en-NZ', currency: 'NZD', dir: 'ltr' as const, ...p }
  return <Ctx value={v}><DirectionProvider direction={v.dir}><Tooltip.Provider>{children}</Tooltip.Provider></DirectionProvider></Ctx>
}

/** Money, always the same. Cents show when there are some, or when you ask. The number never breaks or turns round in Arabic. */
export function Money({ value, cents = !Number.isInteger(value) }: { value: number; cents?: boolean }) {
  const { locale, currency } = useFamily(), d = cents ? 2 : 0
  return <span className="fam-num">{new Intl.NumberFormat(locale, { style: 'currency', currency, currencyDisplay: 'narrowSymbol', minimumFractionDigits: d, maximumFractionDigits: d }).format(value)}</span>
}
export const Num = ({ children }: { children: ReactNode }) => <span className="fam-num">{children}</span>

/** The logo slot. It shows the files in pack/logos; replace the files to change the logo. `base` is where the app serves them. */
export function Logo({ app, name, kind = 'wordmark', size = 22, base = '/logos' }: { app: string; name: string; kind?: 'symbol' | 'wordmark' | 'app-icon'; size?: number; base?: string }) {
  return <span className="fam-logo" style={{ ['--fam-logo' as string]: `${size}px` }}>
    <img className="on-light" src={`${base}/${app}/${kind}.svg`} alt={name} /><img className="on-dark" src={`${base}/${app}/${kind}-dark.svg`} alt={name} />
  </span>
}
