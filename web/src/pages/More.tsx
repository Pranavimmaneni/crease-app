// Phone "More" tab (spec v2 mockup 12_more): every section that has no bottom tab of its own, and the theme switch.
import { Link } from 'react-router-dom'
import { useAuth } from '../lib/auth'
import { Page } from '../components/ui'
import { ICONS, type IconName } from '../components/icons'
import { ThemeSwitch } from '../components/ThemeSwitch'

const LINKS: { to: string; label: string; note: string; icon: IconName }[] = [
  { to: '/matchups', label: 'Matchups', note: 'A batter against each bowler kind and phase', icon: 'matchups' },
  { to: '/venues', label: 'Venues', note: 'Grounds: par scores, chasing, pace and spin', icon: 'venues' },
  { to: '/fantasy', label: 'Fantasy', note: 'Free default team for the next BBL match', icon: 'fantasy' },
  { to: '/gameplan', label: 'Game plan', note: 'Plan a match against an opponent at a ground', icon: 'plan' },
  { to: '/fixtures', label: 'Fixtures', note: 'Upcoming T20 matches', icon: 'fixtures' },
]

export default function More() {
  const { user } = useAuth()
  const links = [
    ...LINKS,
    user
      ? { to: '/account', label: 'My account', note: user.email, icon: 'players' as IconName }
      : { to: '/signin?next=/more', label: 'Sign in', note: 'Free account', icon: 'players' as IconName },
    ...(user?.role === 'admin' ? [{ to: '/admin', label: 'Admin', note: 'Data health, review, quotas, auction', icon: 'plan' as IconName }] : []),
    { to: '/about', label: 'About', note: 'Sources, licences and known limits', icon: 'ask' as IconName },
  ]
  return (
    <Page className="py-4">
      <h1 className="display text-[34px] uppercase lg:text-[52px]">More</h1>
      <ul className="card mt-4 divide-y divide-line overflow-hidden">
        {links.map((l) => (
          <li key={l.to}>
            <Link to={l.to} className="flex min-h-16 items-center gap-4 px-4 py-3 hover:bg-soft">
              <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[10px] bg-accent-bg text-accent-text">
                {ICONS[l.icon]}
              </span>
              <span className="flex min-w-0 flex-1 flex-col">
                <span className="text-[16px] font-bold">{l.label}</span>
                <span className="truncate text-[13px] text-muted">{l.note}</span>
              </span>
              <span className="text-muted">{ICONS.chevron}</span>
            </Link>
          </li>
        ))}
      </ul>
      <section className="card card-pad mt-4">
        <h2 className="label text-[12px]">Theme</h2>
        <p className="mt-1 mb-3 text-[13px] text-muted">System follows the setting of this phone or PC.</p>
        <ThemeSwitch />
      </section>
    </Page>
  )
}
