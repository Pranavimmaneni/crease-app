// My account (F8): email, today's quota, my questions, sign out. Admins also get a link to /admin.
import { useEffect, useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import { Empty, ErrorBox, Loading, Page, SectionTitle } from '../components/ui'
import { getFresh, type HistoryItem } from '../lib/api'
import { useAuth } from '../lib/auth'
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
    <Page className="py-8">
      <p className="label text-[12px] text-volt">My account</p>
      <h1 className="display mt-2 text-[44px] break-all lowercase lg:text-[64px]">{user.email}</h1>
      <div className="mt-6 grid gap-3 sm:grid-cols-2 lg:max-w-[880px]">
        <div className="bg-volt p-5 text-ink">
          <p className="label text-[11px]">New questions left today</p>
          <p className="display mt-2 text-[64px]">
            {quota && quota.limit === null ? 'No limit' : (quota?.left ?? '–')}
            {quota?.limit != null && <span className="text-[28px]"> of {quota.limit}</span>}
          </p>
          <p className="mt-2 text-[13px]">Resets at midnight New York time. Popular and saved questions don't count.</p>
        </div>
        <div className="flex flex-col justify-between gap-3 bg-surface p-5">
          <p className="text-sm text-paper/85">
            {user.role === 'admin' ? 'You are an admin.' : user.role === 'analyst' ? 'You are an analyst.' : 'Free account.'} To change your password, ask the Crease
            admin.
          </p>
          <div className="flex flex-wrap gap-2">
            {user.role === 'admin' && (
              <Link to="/admin" className="label flex min-h-11 items-center bg-blue px-4 text-[12px] text-white">
                Open admin
              </Link>
            )}
            <button onClick={leave} className="label min-h-11 border border-line-strong px-4 text-[12px] hover:border-paper">
              Sign out
            </button>
          </div>
        </div>
      </div>

      <SectionTitle note="Your last 50">Your questions</SectionTitle>
      {error && <ErrorBox message={error} />}
      {!history && !error && <Loading />}
      {history && history.length === 0 && <Empty>No questions yet. Ask one from Home.</Empty>}
      {history && history.length > 0 && (
        <ul className="divide-y divide-line border-y border-line lg:max-w-[880px]">
          {history.map((item) => (
            <li key={item.query_id}>
              <Link
                to={`/ask?q=${encodeURIComponent(item.question)}&go=1`}
                className="flex min-h-14 flex-wrap items-center justify-between gap-x-4 gap-y-1 py-3 hover:text-volt"
              >
                <span className="text-[15px]">{item.question}</span>
                <span className="text-xs text-muted">
                  {ROUTE[item.route]} · {STATUS[item.status] ?? item.status} · {nyTime(item.created_at)}
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Page>
  )
}
