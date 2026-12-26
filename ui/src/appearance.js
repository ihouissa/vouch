// Three.js reads literal CSS colour values. Track the resolved device theme
// separately so switching themes does not reset the camera or current selection.
const system = matchMedia('(prefers-color-scheme: dark)')
const root = document.documentElement
function resolveTheme() {
  const mode = root.dataset.theme
  root.dataset.scene = mode === 'auto' ? (system.matches ? 'dark' : 'light') : mode
  window.dispatchEvent(new Event('vouch-palette'))
}
resolveTheme()
system.addEventListener('change', resolveTheme)
new MutationObserver(resolveTheme).observe(root, { attributes: true, attributeFilter: ['data-theme'] })

export function watchTheme(refresh) {
  window.addEventListener('vouch-palette', refresh)
  return () => window.removeEventListener('vouch-palette', refresh)
}
