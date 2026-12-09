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
      <div className="mx-auto max-w-[760px] px-4 py-8 lg:px-8">
        <div role="alert" className="card card-pad border-l-4 border-l-red text-fg">
          <h1 className="display text-[34px] uppercase lg:text-[52px]">This page stopped</h1>
          <p className="mt-2 text-muted">Something went wrong on this page. Your account and the data are not changed.</p>
          <p className="mt-4 flex flex-wrap gap-3">
            <button onClick={() => window.location.reload()} className="btn btn-primary">
              Reload
            </button>
            <a href="/" className="btn btn-secondary">
              Home
            </a>
          </p>
        </div>
      </div>
    )
  }
}

/** A new page starts fresh after an error on the last one. */
export function PageBoundary({ children }: { children: ReactNode }) {
  const { pathname } = useLocation()
  return <Boundary key={pathname}>{children}</Boundary>
}
