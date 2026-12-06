// What every page needs: a title, a start at the top, and a message instead of a blank screen after a crash.
import { Component, useEffect, type ReactNode } from 'react'
import { useLocation, useNavigationType } from 'react-router-dom'

const TITLES: Record<string, string> = {
  '': 'Crease',
  ask: 'Ask',
  players: 'Players',
  matchups: 'Matchups',
  venues: 'Grounds',
  account: 'My account',
  auction: 'Mock auction',
  gameplan: 'Game plan',
  fantasy: 'Fantasy',
  fixtures: 'Fixtures',
  about: 'About',
  more: 'More',
  admin: 'Admin',
  signin: 'Sign in',
  signup: 'Sign up',
}

export function PageTitle() {
  const { pathname } = useLocation()
  const how = useNavigationType()
  useEffect(() => {
    const name = TITLES[pathname.split('/')[1] ?? '']
    document.title = !name || name === 'Crease' ? 'Crease' : `${name} · Crease`
    if (how !== 'POP') window.scrollTo(0, 0) // Back keeps the place
  }, [pathname, how])
  return null
}

class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() {
    return { failed: true }
  }
  render() {
    if (!this.state.failed) return this.props.children
    return (
      <div role="alert" className="mx-auto max-w-[760px] p-6 text-paper">
        <h1 className="display text-[44px] uppercase">This page stopped</h1>
        <p className="mt-2 text-muted">Something went wrong on this page. Your account and the data are not changed.</p>
        <p className="mt-4 flex flex-wrap gap-3">
          <button onClick={() => window.location.reload()} className="h-12 bg-volt px-5 font-semibold text-ink">
            Reload
          </button>
          <a href="/" className="flex h-12 items-center border border-line-strong px-5 font-semibold">
            Home
          </a>
        </p>
      </div>
    )
  }
}

/** A new page starts fresh after an error on the last one. */
export function PageBoundary({ children }: { children: ReactNode }) {
  const { pathname } = useLocation()
  return <Boundary key={pathname}>{children}</Boundary>
}
