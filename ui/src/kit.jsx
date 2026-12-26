import { useState, useSyncExternalStore } from 'react'
import { Monitor, Moon, Sun } from 'lucide-react'
import { Button, Dialog, IconButton, Logo, Menu } from './family/react'

// Keep domain styles and callers while using the same behaviour across all workspaces.
export function Btn({ icon, children, label, className = '', kind, ...props }) {
  const style =
    kind ||
    (className.split(' ').includes('primary')
      ? 'main'
      : /\b(text|chatLink|chatChip)\b/.test(className)
        ? 'plain'
        : 'quiet')
  const shared = { icon, className: 'btn ' + className, kind: style, ...props }
  if (icon && label && !children) return <IconButton label={label} {...shared} />
  return (
    <Button title={label} aria-label={label} {...shared}>
      {children}
    </Button>
  )
}

export function Modal({ title, close, children }) {
  return (
    <Dialog title={title} open onOpenChange={(open) => !open && close()}>
      <div className="dialogBody">{children}</div>
    </Dialog>
  )
}

const modes = {
  auto: ['Device theme', Monitor],
  light: ['Light theme', Sun],
  dark: ['Dark theme', Moon],
}
export function ThemeMenu() {
  const [theme, set] = useState(document.documentElement.dataset.theme)
  return (
    <Menu
      trigger={
        <Button
          kind="quiet"
          data-icon=""
          icon={modes[theme][1]}
          aria-label={'Appearance · ' + modes[theme][0]}
        />
      }
      items={Object.entries(modes).map(([mode, [label, icon]]) => ({
        label,
        icon,
        onPick() {
          document.documentElement.dataset.theme = mode
          localStorage.setItem('vouch-theme', mode)
          set(mode)
        },
      }))}
    />
  )
}

export function Brand({ symbol = false }) {
  return <Logo name="Vouch" app="vouch" kind={symbol ? 'symbol' : 'wordmark'} size={symbol ? 26 : 22} />
}

function mediaQuery(query) {
  const media = matchMedia(query)
  function subscribe(fn) {
    media.addEventListener('change', fn)
    return () => media.removeEventListener('change', fn)
  }
  return function useMediaQuery() {
    return useSyncExternalStore(subscribe, () => media.matches)
  }
}
export const useCompact = mediaQuery('(max-width: 899px)')
export const useSinglePanel = mediaQuery('(max-width: 1120px)')

// Controlled navigation keeps unavailable study views visible and disabled.
export function ViewRail({ label, current, views }) {
  return (
    <nav className="fam-side" aria-label={label}>
      <Brand symbol />
      {views.map(({ id, icon: Icon, title = id, disabled, open }) => (
        <button
          key={id}
          className="fam-nav"
          disabled={disabled}
          aria-current={current === id ? 'page' : undefined}
          onClick={open}
        >
          <Icon className="fam-icon" aria-hidden />
          {title}
        </button>
      ))}
    </nav>
  )
}
