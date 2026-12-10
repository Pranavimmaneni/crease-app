// Routes. Filters ride along in the query string on every page.
import { BrowserRouter, Link, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import Layout from './components/Layout'
import { PageBoundary, PageTitle } from './components/PageShell'
import { AuthProvider } from './lib/auth'
import About from './pages/About'
import Account from './pages/Account'
import Auction from './pages/Auction'
import AuctionPlan from './pages/AuctionPlan'
import AuctionProof from './pages/AuctionProof'
import Fantasy from './pages/Fantasy'
import Fixtures from './pages/Fixtures'
import GamePlan from './pages/GamePlan'
import More from './pages/More'
import { lazy, Suspense } from 'react'
// The UI kit page is for development only: not in the production bundle.
const DevUi = import.meta.env.DEV ? lazy(() => import('./ui/DevUi')) : null
import Admin from './pages/Admin'
import { Page } from './components/ui'
import Ask from './pages/Ask'
import Home from './pages/Home'
import Matchups from './pages/Matchups'
import Player from './pages/Player'
import Players from './pages/Players'
import SignIn from './pages/SignIn'
import Venue from './pages/Venue'
import Venues from './pages/Venues'

const DEFAULT_MATCHUP = 4196 // Virat Kohli (warehouse ID; 3374 on the midterm copy), the first featured batter with the most balls

function MatchupsHome() {
  const { search } = useLocation()
  return <Navigate to={`/matchups/${DEFAULT_MATCHUP}${search}`} replace />
}

function NotFound() {
  return (
    <Page className="py-5 lg:py-8">
      <h1 className="display text-[34px] uppercase lg:text-[52px]">Not found</h1>
      <p className="mt-2 text-[15px] text-muted">This page does not exist.</p>
      <Link to="/" className="btn btn-primary mt-6 inline-flex">Go to the home page</Link>
    </Page>
  )
}

export default function App() {
  return (
    <AuthProvider>
    <BrowserRouter>
      <PageTitle />
      <PageBoundary>
      <Routes>
        <Route path="signin" element={<SignIn mode="signin" />} />
        <Route path="signup" element={<SignIn mode="signup" />} />
        <Route path="admin" element={<Admin />} />
        <Route element={<Layout />}>
          <Route index element={<Home />} />
          <Route path="ask" element={<Ask />} />
          <Route path="players" element={<Players />} />
          <Route path="players/:id" element={<Player />} />
          <Route path="matchups" element={<MatchupsHome />} />
          <Route path="matchups/:id" element={<Matchups />} />
          <Route path="venues" element={<Venues />} />
          <Route path="venues/:id" element={<Venue />} />
          <Route path="account" element={<Account />} />
          <Route path="auction" element={<Auction />} />
          <Route path="auction/proof" element={<AuctionProof />} />
          <Route path="auction/plan" element={<AuctionPlan />} />
          <Route path="gameplan" element={<GamePlan />} />
          <Route path="fantasy" element={<Fantasy />} />
          <Route path="fixtures" element={<Fixtures />} />
          <Route path="about" element={<About />} />
          <Route path="more" element={<More />} />
          {DevUi && <Route path="dev/ui" element={<Suspense fallback={null}><DevUi /></Suspense>} />}
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
      </PageBoundary>
    </BrowserRouter>
    </AuthProvider>
  )
}
