// Dark or light theme. The user picks System, Dark or Light (More and Account pages); System follows the device.
// index.html sets the class before the first paint, from the same storage key, so the page does not flash.
import { useEffect, useSyncExternalStore } from 'react'

export type ThemePref = 'system' | 'dark' | 'light'
export type ThemeMode = 'dark' | 'light'

const KEY = 'crease-theme'
const media = () => window.matchMedia('(prefers-color-scheme: light)')
const listeners = new Set<() => void>()

function readPref(): ThemePref {
  try {
    const v = localStorage.getItem(KEY)
    return v === 'dark' || v === 'light' ? v : 'system'
  } catch {
    return 'system'
  }
}

function modeOf(pref: ThemePref): ThemeMode {
  if (pref !== 'system') return pref
  return typeof window !== 'undefined' && media().matches ? 'light' : 'dark'
}

function apply() {
  const mode = modeOf(readPref())
  const root = document.documentElement
  root.classList.toggle('light', mode === 'light')
  root.classList.toggle('dark', mode === 'dark')
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', mode === 'light' ? '#F4F5F7' : '#0B0D12')
  listeners.forEach((l) => l())
}

export function setThemePref(pref: ThemePref) {
  try {
    if (pref === 'system') localStorage.removeItem(KEY)
    else localStorage.setItem(KEY, pref)
  } catch {
    // Private mode: the choice lasts until the page closes.
  }
  apply()
}

function subscribe(cb: () => void) {
  listeners.add(cb)
  return () => listeners.delete(cb)
}

/** The user's choice and the theme that shows now. */
export function useTheme(): { pref: ThemePref; mode: ThemeMode; setPref: (p: ThemePref) => void } {
  const pref = useSyncExternalStore(subscribe, readPref, () => 'system' as ThemePref)
  const mode = useSyncExternalStore(subscribe, () => modeOf(readPref()), () => 'dark' as ThemeMode)
  useEffect(() => {
    const m = media()
    const onChange = () => readPref() === 'system' && apply()
    m.addEventListener('change', onChange)
    return () => m.removeEventListener('change', onChange)
  }, [])
  return { pref, mode, setPref: setThemePref }
}
