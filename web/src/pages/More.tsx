// Phone "More" tab: every section that has no bottom tab of its own.
import { Link } from 'react-router-dom'
import { useAuth } from '../lib/auth'
import { Page } from '../components/ui'

const LINKS = [
  { to: '/ask', label: 'Ask', note: 'Ask a stats or rules question' },
  { to: '/matchups', label: 'Matchups', note: 'A batter against each bowler kind and phase' },
  { to: '/gameplan', label: 'Game plan', note: 'Plan a match against an opponent at a ground' },
  { to: '/fantasy', label: 'Fantasy', note: 'Free default team for the next BBL match' },
  { to: '/fixtures', label: 'Fixtures', note: 'Upcoming T20 matches' },
  { to: '/about', label: 'About', note: 'Sources, licences and known limits' },
]

export default function More() {
  const { user } = useAuth()
  const links = [
    ...LINKS,
    user ? { to: '/account', label: 'My account', note: user.email } : { to: '/signin?next=/more', label: 'Sign in', note: 'Free account' },
    ...(user?.role === 'admin' ? [{ to: '/admin', label: 'Admin', note: 'Data health, review, quotas, auction' }] : []),
  ]
  return (
    <Page className="py-6">
      <h1 className="display text-[48px] uppercase">More</h1>
      <ul className="mt-4 divide-y divide-line">
        {links.map((l) => (
          <li key={l.to}>
            <Link to={l.to} className="flex min-h-16 flex-col justify-center py-3 hover:text-volt">
              <span className="display text-[28px] uppercase">{l.label}</span>
              <span className="text-sm text-muted">{l.note}</span>
            </Link>
          </li>
        ))}
      </ul>
    </Page>
  )
}
