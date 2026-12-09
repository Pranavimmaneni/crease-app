// System / Dark / Light. On the More and Account pages. System follows the phone or PC setting.
import { useTheme, type ThemePref } from '../lib/theme'

const OPTIONS: { id: ThemePref; label: string }[] = [
  { id: 'system', label: 'System' },
  { id: 'dark', label: 'Dark' },
  { id: 'light', label: 'Light' },
]

export function ThemeSwitch() {
  const { pref, setPref } = useTheme()
  return (
    <div role="group" aria-label="Theme" className="flex flex-wrap items-center gap-2">
      {OPTIONS.map((o) => (
        <button key={o.id} type="button" aria-pressed={pref === o.id} onClick={() => setPref(o.id)} className="pill min-h-11">
          {o.label}
        </button>
      ))}
    </div>
  )
}
