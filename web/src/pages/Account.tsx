// My account (F8): email, today's quota, theme, my questions, sign out. Admins also get a link to /admin.
// Spotlight look (spec v2 section 6): one 440 px column in the centre (full width on a phone).
import { useEffect, useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import { Empty, ErrorBox, Loading, Page, SectionTitle } from '../components/ui'
import { getFresh, type HistoryItem } from '../lib/api'
import { useAuth } from '../lib/auth'
import { ThemeSwitch } from '../components/ThemeSwitch'
import { nyTime } from '../lib/format'

const ROUTE: Record<HistoryItem['route'], string> = { saved: 'Saved', template: 'Popular', model: 'New' }
const STATUS: Record<string, string> = {
  ok: 'Answered',
  no_rows: 'No rows',
  failed: 'Failed',
  time_limit: 'Too slow',
  refused: 'Not answered',
}

export default function Account() {
  const { user, quota, ready, signOut, refresh } = useAuth()
  const navigate = useNavigate()
  const [history, setHistory] = useState<HistoryItem[] | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    if (!user) return
    refresh()
    getFresh<{ questions: HistoryItem[] }>('/api/auth/history')
      .then((body) => setHistory(body.questions))
      .catch((e: Error) => setError(e.message))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user?.email])

  if (!ready) return <Loading />
  if (!user) return <Navigate to="/signin?next=/account" replace />

  const leave = async () => {
    navigate('/', { replace: true }) // leave first, so this page does not send you to sign-in
    await signOut()
  }

  return (
    <Page className="py-6 lg:py-10">
      <div className="mx-auto max-w-[440px]">
        <p className="label text-[12px] text-volt">My account</p>
        <h1 className="display mt-2 text-[34px] break-all lowercase lg:text-[44px]">{user.email}</h1>
        <div className="mt-6 flex flex-col gap-3">
          <div className="rounded-card bg-volt p-[18px] text-ink lg:p-[22px]">
            <p className="label text-[11px]">New questions left today</p>
            <p className="display mt-2 text-[56px]">
              {quota && quota.limit === null ? 'No limit' : (quota?.left ?? '–')}
              {quota?.limit != null && <span className="text-[28px]"> of {quota.limit}</span>}
            </p>
            <p className="mt-2 text-[13px]">Resets at midnight New York time. Popular and saved questions don't count.</p>
          </div>
          <section className="card card-pad flex flex-col gap-4">
            <p className="text-sm">
              {user.role === 'admin' ? 'You are an admin.' : user.role === 'analyst' ? 'You are an analyst.' : 'Free account.'} To change your password, ask the Crease
              admin.
            </p>
            <div className="flex flex-wrap gap-2">
              {user.role === 'admin' && (
                <Link to="/admin" className="btn btn-primary">
                  Open admin
                </Link>
              )}
              <button onClick={leave} className="btn btn-secondary">
                Sign out
              </button>
            </div>
          </section>
          <section className="card card-pad">
            <h2 className="label text-[12px]">Theme</h2>
            <p className="mt-1 mb-3 text-[13px] text-muted">System follows the setting of this phone or PC.</p>
            <ThemeSwitch />
          </section>
        </div>

        <SectionTitle note="Your last 50">Your questions</SectionTitle>
        {error && <ErrorBox message={error} />}
        {!history && !error && <Loading />}
        {history && history.length === 0 && <Empty>No questions yet. Ask one from Home.</Empty>}
        {history && history.length > 0 && (
          <ul className="card divide-y divide-line">
            {history.map((item) => (
              <li key={item.query_id}>
                <Link
                  to={`/ask?q=${encodeURIComponent(item.question)}&go=1`}
                  className="flex min-h-14 flex-col justify-center gap-1 px-[18px] py-3 hover:bg-soft lg:px-[22px]"
                >
                  <span className="text-[15px] font-semibold">{item.question}</span>
                  <span className="text-xs text-muted">
                    {ROUTE[item.route]} · {STATUS[item.status] ?? item.status} · {nyTime(item.created_at)}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
        )}
      </div>
    </Page>
  )
}
