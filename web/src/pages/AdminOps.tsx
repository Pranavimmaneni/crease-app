// Phase 3 admin panels (PRD v2 section 4.7): users and roles, settings and spend, data coverage, evals and
// the mock auction. Each panel is a tab inside the admin page (light look, as in pages/Admin.tsx).
// Every route needs an admin session; each POST goes through postJson, which sends the CSRF header.
// Emails, plan text and eval lines come from users, files and code: React renders them as plain text, never HTML.
import { useCallback, useEffect, useMemo, useState, type ChangeEvent, type ReactNode } from 'react'
import { ApiError, getFresh, postJson } from '../lib/api'
import { DASH, num, nyTime, plural } from '../lib/format'
import type {
  AdminAuctionResponse,
  AdminCoverageResponse,
  AdminEvalsResponse,
  AdminInvitesResponse,
  AdminSettingsResponse,
  AdminSpendResponse,
  AdminUser,
  AdminUsersResponse,
  CoverageLayer,
  GenerateResult,
  InviteMade,
  InviteRow,
  PoolUploadResult,
  PriceModelCard,
  QuotaMap,
  QuotaRole,
  RoleChange,
  SettingKey,
  SettingValues,
  TeamPlan,
} from '../lib/types_ops'

const MUTED = 'text-[#4b5260]'
const RULE = 'border-[#e3e5ea]'
const MIGRATION_NOTE = 'Run the Phase 3 migration first (python db/migrate.py --execute).'

// ---------------------------------------------------------------- shared parts

function failureText(failure: unknown): string {
  return failure instanceof ApiError ? failure.message : 'The request failed. Try again.'
}

/** GET that is never cached, with a reload. A null path waits. */
function useFresh<T>(path: string | null) {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const [tick, setTick] = useState(0)
  useEffect(() => {
    if (!path) return
    let live = true
    setError('')
    getFresh<T>(path)
      .then((result) => {
        if (live) setData(result)
      })
      .catch((failure: unknown) => {
        if (live) setError(failure instanceof Error ? failure.message : 'The request failed.')
      })
    return () => {
      live = false
    }
  }, [path, tick])
  const reload = useCallback(() => setTick((t) => t + 1), [])
  return { data, error, reload, setData }
}

/** Runs one POST at a time and keeps its message. */
function useAction() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const run = useCallback(async (work: () => Promise<string>) => {
    setBusy(true)
    setError('')
    setNotice('')
    try {
      setNotice(await work())
    } catch (failure) {
      setError(failureText(failure))
    } finally {
      setBusy(false)
    }
  }, [])
  return { busy, error, notice, run }
}

function PanelTitle({ children, note }: { children: ReactNode; note?: ReactNode }) {
  return (
    <div className="mt-8 mb-3 flex flex-wrap items-end justify-between gap-2">
      <h2 className="display text-[28px] uppercase lg:text-[36px]">{children}</h2>
      {note && <p className={`text-[13px] ${MUTED}`}>{note}</p>}
    </div>
  )
}

function Note({ children }: { children: ReactNode }) {
  return <p className="mt-4 bg-[#f1f2f4] p-4 text-sm text-[#333a46]">{children}</p>
}

function Alert({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="mt-4 border border-red p-3 text-sm text-red">
      {children}
    </p>
  )
}

function Notice({ children }: { children: ReactNode }) {
  return (
    <p role="status" className="mt-4 bg-volt p-3 text-sm font-semibold">
      {children}
    </p>
  )
}

function Messages({ error, notice }: { error: string; notice: string }) {
  return (
    <>
      {notice && <Notice>{notice}</Notice>}
      {error && <Alert>{error}</Alert>}
    </>
  )
}

function LoadState({ error, what }: { error: string; what: string }) {
  if (error) return <Alert>{what} did not load: {error}</Alert>
  return <p className={`mt-6 ${MUTED}`}>Loading…</p>
}

function Empty({ children }: { children: ReactNode }) {
  return <p className="mt-2 border border-dashed border-[#c5c9d2] p-5 text-center text-sm text-[#333a46]">{children}</p>
}

const TH = 'px-3 py-3'
const TD = 'px-3 py-2.5'
const NUM = `${TD} text-right tabular-nums`

function Table({ head, minWidth = 560, children }: { head: { label: string; right?: boolean }[]; minWidth?: number; children: ReactNode }) {
  return (
    <div className="scroll-x">
      <table className="w-full text-left text-sm" style={{ minWidth }}>
        <thead className="label bg-ink text-[11px] text-white">
          <tr>
            {head.map((h) => (
              <th key={h.label} className={`${TH} ${h.right ? 'text-right' : ''}`}>
                {h.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  )
}

function Button({
  onClick,
  disabled,
  children,
  tone = 'dark',
}: {
  onClick: () => void
  disabled?: boolean
  children: ReactNode
  tone?: 'dark' | 'outline' | 'blue'
}) {
  const style =
    tone === 'dark' ? 'bg-ink text-white' : tone === 'blue' ? 'bg-blue text-white' : 'border-2 border-ink bg-white text-ink'
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      className={`min-h-11 shrink-0 px-4 text-sm font-semibold disabled:cursor-not-allowed disabled:opacity-40 ${style}`}
    >
      {children}
    </button>
  )
}

function when(iso: string | null | undefined): string {
  return iso ? nyTime(iso) : DASH
}

function usd(value: number | null | undefined): string {
  if (value === null || value === undefined) return DASH
  if (value > 0 && value < 0.01) return '<$0.01'
  return `$${num(value, 2)}`
}

// ---------------------------------------------------------------- users and roles

const ROLE_NAME = { user: 'User', analyst: 'Analyst', admin: 'Admin' } as const

export function AdminUsers() {
  const [text, setText] = useState('')
  const [q, setQ] = useState('')
  useEffect(() => {
    const timer = window.setTimeout(() => setQ(text.trim()), 250)
    return () => window.clearTimeout(timer)
  }, [text])
  const { data, error, reload } = useFresh<AdminUsersResponse>(`/api/admin/users${q ? `?q=${encodeURIComponent(q)}` : ''}`)
  const action = useAction()

  const setRole = (user: AdminUser, role: 'user' | 'analyst') =>
    action.run(async () => {
      const done = await postJson<RoleChange>(`/api/admin/users/${user.user_id}/role`, { role })
      reload()
      return `${done.email} is now ${ROLE_NAME[done.role] ?? done.role}.`
    })

  return (
    <section>
      <PanelTitle note="Analysts get a larger daily quota.">Users and roles</PanelTitle>
      <label className="block max-w-[480px]">
        <span className="label text-[11px]">Search by email</span>
        <input
          type="search"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="name@example.com"
          maxLength={100}
          className="mt-2 h-11 w-full border-2 border-ink px-3 text-sm"
        />
      </label>
      {data && !data.analyst_role && <Note>The Analyst role is not set up yet. {MIGRATION_NOTE}</Note>}
      <Messages error={action.error} notice={action.notice} />
      {!data ? (
        <LoadState error={error} what="The user list" />
      ) : data.users.length === 0 ? (
        <div className="mt-4">
          <Empty>{q ? `No user email contains "${q}".` : 'No users yet.'}</Empty>
        </div>
      ) : (
        <div className="mt-4">
          <Table
            minWidth={720}
            head={[
              { label: 'Email' },
              { label: 'Role' },
              { label: 'Joined' },
              { label: 'Last sign-in' },
              { label: 'Model questions, 30 days', right: true },
              { label: 'Change role' },
            ]}
          >
            {data.users.map((u) => (
              <tr key={u.user_id} className={`border-b ${RULE}`}>
                <td className={`${TD} font-semibold break-all`}>{u.email}</td>
                <td className={TD}>{ROLE_NAME[u.role] ?? u.role}</td>
                <td className={TD}>{when(u.created_at)}</td>
                <td className={TD}>{when(u.last_login_at)}</td>
                <td className={NUM}>{num(u.model_questions_30d)}</td>
                <td className={TD}>
                  {u.role === 'admin' ? (
                    <span className={`text-xs ${MUTED}`}>Admins do not change here</span>
                  ) : (
                    <Button
                      tone="outline"
                      disabled={!data.analyst_role || action.busy}
                      onClick={() => setRole(u, u.role === 'analyst' ? 'user' : 'analyst')}
                    >
                      {u.role === 'analyst' ? 'Make User' : 'Make Analyst'}
                    </Button>
                  )}
                </td>
              </tr>
            ))}
          </Table>
          {data.users.length >= 200 && <p className={`mt-2 text-xs ${MUTED}`}>The first 200 users show. Search to find others.</p>}
        </div>
      )}
      <AdminInvites />
    </section>
  )
}

// ---------------------------------------------------------------- invite codes (plan v3 W-24b)

const INVITE_STATE = { open: 'Open', used: 'Used', revoked: 'Withdrawn' } as const

function AdminInvites() {
  const { data, error, reload } = useFresh<AdminInvitesResponse>('/api/admin/invites')
  const action = useAction()
  const [name, setName] = useState('')
  const [made, setMade] = useState<(InviteMade & { name: string }) | null>(null)

  const make = () =>
    action.run(async () => {
      const person = name.trim()
      const done = await postJson<InviteMade>('/api/admin/invites', { name: person })
      setMade({ ...done, name: person })
      setName('')
      reload()
      return `Invite code made for ${person}. Copy it now: it does not show again.`
    })

  const revoke = (row: InviteRow) =>
    action.run(async () => {
      await postJson(`/api/admin/invites/${row.invite_id}/revoke`)
      if (made?.invite_id === row.invite_id) setMade(null)
      reload()
      return `The code for ${row.name} is withdrawn.`
    })

  return (
    <>
      <PanelTitle note="One code for each person. A code works for one account.">Invite codes</PanelTitle>
      <form
        className="flex max-w-[640px] flex-wrap items-end gap-3"
        onSubmit={(e) => e.preventDefault()} // Enter clicks the button below, which makes the code
      >
        <label className="block min-w-[240px] flex-1">
          <span className="label text-[11px]">Name of the person</span>
          <input
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            maxLength={100}
            autoComplete="off"
            className="mt-2 h-11 w-full border-2 border-ink px-3 text-sm"
          />
        </label>
        <Button onClick={() => name.trim() && make()} disabled={!name.trim() || action.busy}>
          Make code
        </Button>
      </form>
      <Messages error={action.error} notice={action.notice} />
      {made && (
        <p className="mt-3 border-2 border-ink p-4 text-sm">
          Code for <span className="font-semibold">{made.name}</span>:{' '}
          <code className="bg-[#f1f2f4] px-2 py-1 text-[18px] font-bold tracking-widest select-all">{made.code}</code>
          <span className={`mt-2 block text-xs ${MUTED}`}>
            Send it to this person yourself. Crease keeps only a hash of it, so you cannot see it again.
          </span>
        </p>
      )}
      {!data ? (
        <LoadState error={error} what="The invite list" />
      ) : data.invites.length === 0 ? (
        <div className="mt-4">
          <Empty>No invite codes yet.</Empty>
        </div>
      ) : (
        <div className="mt-4">
          <Table
            minWidth={720}
            head={[{ label: 'Name' }, { label: 'State' }, { label: 'Made' }, { label: 'Used by' }, { label: 'Withdraw' }]}
          >
            {data.invites.map((row) => (
              <tr key={row.invite_id} className={`border-b ${RULE}`}>
                <td className={`${TD} font-semibold break-all`}>{row.name}</td>
                <td className={TD}>{INVITE_STATE[row.state] ?? row.state}</td>
                <td className={TD}>{when(row.created_at)}</td>
                <td className={`${TD} break-all`}>{row.used_by_email ? `${row.used_by_email}, ${when(row.used_at)}` : DASH}</td>
                <td className={TD}>
                  {row.state === 'open' ? (
                    <Button tone="outline" disabled={action.busy} onClick={() => revoke(row)}>
                      Withdraw
                    </Button>
                  ) : (
                    <span className={`text-xs ${MUTED}`}>{row.state === 'used' ? 'The account stays' : when(row.revoked_at)}</span>
                  )}
                </td>
              </tr>
            ))}
          </Table>
        </div>
      )}
    </>
  )
}

// ---------------------------------------------------------------- settings and spend

const QUOTA_ROLES: QuotaRole[] = ['user', 'analyst', 'admin'] // guests never use the model
const QUOTA_ROLE_NAME: Record<QuotaRole, string> = { user: 'User', analyst: 'Analyst', admin: 'Admin' }

type Save = (key: SettingKey, value: SettingValues[SettingKey]) => void

function quotaText(n: number | null | undefined): string {
  return n === null || n === undefined ? '' : String(n)
}

function QuotaForm({
  title,
  settingKey,
  value,
  fallback,
  editable,
  busy,
  onSave,
}: {
  title: string
  settingKey: 'quota_ask' | 'quota_game_plan' | 'quota_auction_assistant'
  value: QuotaMap
  fallback: QuotaMap
  editable: boolean
  busy: boolean
  onSave: Save
}) {
  const [draft, setDraft] = useState<Record<QuotaRole, string>>(() => ({
    user: quotaText(value.user),
    analyst: quotaText(value.analyst),
    admin: quotaText(value.admin),
  }))
  const [problem, setProblem] = useState('')
  const save = () => {
    const clean = {} as QuotaMap
    for (const role of QUOTA_ROLES) {
      const text = draft[role].trim()
      if (text === '') {
        clean[role] = null
      } else if (!/^\d+$/.test(text) || Number(text) > 1000) {
        setProblem(`${QUOTA_ROLE_NAME[role]}: use a whole number from 0 to 1000, or leave it empty.`)
        return
      } else {
        clean[role] = Number(text)
      }
    }
    setProblem('')
    onSave(settingKey, clean)
  }
  return (
    <div className="border-2 border-ink p-4">
      <h3 className="label text-[12px]">{title}</h3>
      <p className={`mt-1 text-xs ${MUTED}`}>Model questions a day. Empty means no quota. Guests cannot use the model.</p>
      <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-3">
        {QUOTA_ROLES.map((role) => (
          <label key={role} className="block">
            <span className="label text-[10px]">{QUOTA_ROLE_NAME[role]}</span>
            <input
              type="number"
              inputMode="numeric"
              min={0}
              max={1000}
              step={1}
              value={draft[role]}
              disabled={!editable}
              onChange={(e) => setDraft({ ...draft, [role]: e.target.value })}
              placeholder="No quota"
              className="mt-1 h-11 w-full border-2 border-ink px-2 text-sm tabular-nums disabled:border-[#c5c9d2] disabled:bg-[#f1f2f4]"
            />
            <span className={`mt-1 block text-[11px] ${MUTED}`}>
              Default: {fallback[role] === null || fallback[role] === undefined ? 'no quota' : fallback[role]}
            </span>
          </label>
        ))}
      </div>
      {problem && <Alert>{problem}</Alert>}
      {editable && (
        <div className="mt-3">
          <Button onClick={save} disabled={busy}>
            Save
          </Button>
        </div>
      )}
    </div>
  )
}

function CapForm({
  value,
  fallback,
  spend,
  timezone,
  editable,
  busy,
  onSave,
}: {
  value: number
  fallback: number
  spend: number
  timezone: string
  editable: boolean
  busy: boolean
  onSave: Save
}) {
  const [draft, setDraft] = useState(String(value))
  const [problem, setProblem] = useState('')
  const share = value > 0 ? Math.min(100, (spend * 100) / value) : 100
  const save = () => {
    const n = Number(draft)
    if (draft.trim() === '' || !Number.isFinite(n) || n < 0 || n > 20) {
      setProblem('The daily cap must be a number of dollars from 0 to 20.')
      return
    }
    setProblem('')
    onSave('daily_cap_usd', n)
  }
  return (
    <div className="border-2 border-ink p-4">
      <h3 className="label text-[12px]">Daily model budget</h3>
      <p className="display mt-3 text-[40px]">
        {usd(spend)} <span className={`text-[22px] ${MUTED}`}>of {usd(value)}</span>
      </p>
      <div className="mt-2 h-3 w-full bg-[#e3e5ea]" role="img" aria-label={`${num(share, 0)}% of today's cap is used`}>
        <div className={`h-3 ${share >= 100 ? 'bg-red' : share >= 80 ? 'bg-orange' : 'bg-green'}`} style={{ width: `${share}%` }} />
      </div>
      <p className={`mt-2 text-xs ${MUTED}`}>
        Spent today. The day resets at midnight ({timezone}). At the cap, model questions stop; saved answers and pages
        still work.
      </p>
      <label className="mt-4 block max-w-[240px]">
        <span className="label text-[10px]">Cap in dollars</span>
        <input
          type="number"
          inputMode="decimal"
          min={0}
          max={500}
          step={0.5}
          value={draft}
          disabled={!editable}
          onChange={(e) => setDraft(e.target.value)}
          className="mt-1 h-11 w-full border-2 border-ink px-2 text-sm tabular-nums disabled:border-[#c5c9d2] disabled:bg-[#f1f2f4]"
        />
        <span className={`mt-1 block text-[11px] ${MUTED}`}>Default: {usd(fallback)}</span>
      </label>
      {problem && <Alert>{problem}</Alert>}
      {editable && (
        <div className="mt-3">
          <Button onClick={save} disabled={busy}>
            Save
          </Button>
        </div>
      )}
    </div>
  )
}

function ReviewForm({ value, editable, busy, onSave }: { value: boolean; editable: boolean; busy: boolean; onSave: Save }) {
  const [draft, setDraft] = useState(value)
  return (
    <div className="border-2 border-ink p-4">
      <h3 className="label text-[12px]">Auction team plans</h3>
      <label className="mt-3 flex min-h-11 cursor-pointer items-center gap-3">
        <input
          type="checkbox"
          role="switch"
          checked={draft}
          disabled={!editable}
          onChange={(e) => setDraft(e.target.checked)}
          className="h-6 w-6 accent-ink"
        />
        <span className="text-sm font-semibold">An admin must approve each plan before it goes live</span>
      </label>
      <p className={`mt-1 text-xs ${MUTED}`}>
        When this is on, an AI team without an approved plan bids on price bands and squad needs only.
      </p>
      {editable && (
        <div className="mt-3">
          <Button onClick={() => onSave('auction_require_review', draft)} disabled={busy || draft === value}>
            Save
          </Button>
        </div>
      )}
    </div>
  )
}

const AGENTS: { key: 'agent_gameplan_analyst' | 'agent_auction_assistant' | 'agent_auction_teams'; label: string; note: string }[] = [
  { key: 'agent_gameplan_analyst', label: 'Game plan analyst', note: 'The game plan AI asks its own questions through Ask before it writes the plan (about 1.5-4 minutes, $0.40-0.80 a plan).' },
  { key: 'agent_auction_assistant', label: 'Auction assistant', note: 'Signed-in users can ask the AI to plan their team’s auction: targets, maximum bids and backups.' },
  { key: 'agent_auction_teams', label: 'AI franchise plans', note: 'The 9 AI teams bid from plans that the AI wrote once for this pool. Off: rule plans.' },
]

function AgentForm({ values, editable, busy, onSave }: { values: SettingValues; editable: boolean; busy: boolean; onSave: Save }) {
  return (
    <div className="border-2 border-ink p-4">
      <h3 className="label text-[12px]">AI agents</h3>
      {AGENTS.map((a) => (
        <div key={a.key} className="mt-3">
          <label className="flex min-h-11 cursor-pointer items-center gap-3">
            <input
              type="checkbox"
              role="switch"
              checked={values[a.key]}
              disabled={!editable || busy}
              onChange={(e) => onSave(a.key, e.target.checked)}
              className="h-6 w-6 accent-ink"
            />
            <span className="text-sm font-semibold">{a.label}</span>
          </label>
          <p className={`mt-1 text-xs ${MUTED}`}>{a.note}</p>
        </div>
      ))}
      <p className={`mt-3 text-xs ${MUTED}`}>Each switch saves at once. Turn one off and users get the earlier version.</p>
    </div>
  )
}

function SpendTables() {
  const { data, error } = useFresh<AdminSpendResponse>('/api/admin/spend')
  if (!data) return <LoadState error={error} what="Model spend" />
  return (
    <>
      <PanelTitle note="Last 14 days">Spend by day</PanelTitle>
      {data.days.length === 0 ? (
        <Empty>No model calls yet.</Empty>
      ) : (
        <Table
          head={[
            { label: 'Day' },
            { label: 'Calls', right: true },
            { label: 'Cost', right: true },
            { label: 'Input tokens', right: true },
            { label: 'Output tokens', right: true },
          ]}
        >
          {data.days.map((d) => (
            <tr key={d.day} className={`border-b ${RULE}`}>
              <td className={`${TD} font-semibold`}>{d.day}</td>
              <td className={NUM}>{num(d.calls)}</td>
              <td className={NUM}>{usd(d.usd)}</td>
              <td className={NUM}>{num(d.input_tokens)}</td>
              <td className={NUM}>{num(d.output_tokens)}</td>
            </tr>
          ))}
        </Table>
      )}
      <PanelTitle note="Last 14 days">Spend by agent</PanelTitle>
      {data.by_agent.length === 0 ? (
        <Empty>No model calls yet.</Empty>
      ) : (
        <Table
          head={[
            { label: 'Agent' },
            { label: 'Model' },
            { label: 'Calls', right: true },
            { label: 'Cost', right: true },
            { label: 'Slowest 10% from (ms)', right: true },
          ]}
        >
          {data.by_agent.map((a) => (
            <tr key={`${a.agent}|${a.model}`} className={`border-b ${RULE}`}>
              <td className={`${TD} font-semibold`}>{a.agent}</td>
              <td className={`${TD} font-mono text-xs`}>{a.model ?? DASH}</td>
              <td className={NUM}>{num(a.calls)}</td>
              <td className={NUM}>{usd(a.usd)}</td>
              <td className={NUM}>{num(a.p90_ms)}</td>
            </tr>
          ))}
        </Table>
      )}
    </>
  )
}

export function AdminSettings() {
  const { data, error, setData } = useFresh<AdminSettingsResponse>('/api/admin/settings')
  const action = useAction()
  const save: Save = (key, value) =>
    action.run(async () => {
      const next = await postJson<AdminSettingsResponse>('/api/admin/settings', { key, value })
      setData(next)
      return 'Saved.'
    })
  return (
    <section>
      <PanelTitle note="The API applies every quota. This page only sets them.">Quotas and budget</PanelTitle>
      {!data ? (
        <LoadState error={error} what="The settings" />
      ) : (
        <>
          {!data.editable && <Note>These are the launch defaults. You cannot change them yet. {MIGRATION_NOTE}</Note>}
          {data.spend?.alert && (
            <Alert>
              Spend alert: {usd(data.spend.spent_usd + data.spend.held_usd)} of the {usd(data.spend.cap_usd)} daily cap is
              spent or held ({num(data.spend.share * 100, 0)}%).
              {data.spend.reason === 'no_table' && ' The spend table is missing, so the cap blocks all model runs.'}
            </Alert>
          )}
          <Messages error={action.error} notice={action.notice} />
          <div className="mt-4 grid gap-4 lg:grid-cols-2">
            <QuotaForm
              key={`ask${JSON.stringify(data.values.quota_ask)}`}
              title="Ask quota"
              settingKey="quota_ask"
              value={data.values.quota_ask}
              fallback={data.defaults.quota_ask}
              editable={data.editable}
              busy={action.busy}
              onSave={save}
            />
            <QuotaForm
              key={`assistant${JSON.stringify(data.values.quota_auction_assistant)}`}
              title="Auction assistant quota"
              settingKey="quota_auction_assistant"
              value={data.values.quota_auction_assistant}
              fallback={data.defaults.quota_auction_assistant}
              editable={data.editable}
              busy={action.busy}
              onSave={save}
            />
            <QuotaForm
              key={`plan${JSON.stringify(data.values.quota_game_plan)}`}
              title="Game plan quota"
              settingKey="quota_game_plan"
              value={data.values.quota_game_plan}
              fallback={data.defaults.quota_game_plan}
              editable={data.editable}
              busy={action.busy}
              onSave={save}
            />
            <CapForm
              key={`cap${data.values.daily_cap_usd}`}
              value={data.values.daily_cap_usd}
              fallback={data.defaults.daily_cap_usd}
              spend={data.spend_today_usd}
              timezone={data.timezone}
              editable={data.editable}
              busy={action.busy}
              onSave={save}
            />
            <ReviewForm
              key={`review${data.values.auction_require_review}`}
              value={data.values.auction_require_review}
              editable={data.editable}
              busy={action.busy}
              onSave={save}
            />
            <AgentForm values={data.values} editable={data.editable} busy={action.busy} onSave={save} />
          </div>
        </>
      )}
      <SpendTables />
    </section>
  )
}

// ---------------------------------------------------------------- coverage

const COMP_ORDER = ['T20I', 'IPL', 'SMAT', 'BBL', 'CPL', 'T20 Blast', 'Blast', 'IT20', 'MLC', 'SA20']

function cellStyle(pct: number | null): string {
  if (pct === null || pct === undefined) return 'bg-[#f1f2f4] text-[#4b5260]'
  if (pct >= 90) return 'bg-green text-white'
  if (pct >= 20) return 'bg-amber text-ink'
  return 'bg-red text-white'
}

export function AdminCoverage() {
  const { data, error } = useFresh<AdminCoverageResponse>('/api/admin/coverage')
  const matrix = useMemo(() => {
    if (!data) return null
    const comps = [...new Set(data.layers.map((l) => l.comp))].sort((a, b) => {
      const ia = COMP_ORDER.indexOf(a)
      const ib = COMP_ORDER.indexOf(b)
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || a.localeCompare(b)
    })
    const rows: CoverageLayer[] = []
    const cells = new Map<string, CoverageLayer>()
    for (const l of data.layers) {
      if (!rows.some((r) => r.layer === l.layer)) rows.push(l)
      cells.set(`${l.layer}|${l.comp}`, l)
    }
    return { comps, rows, cells }
  }, [data])

  if (!data || !matrix) return <LoadState error={error} what="Coverage" />
  return (
    <section>
      <PanelTitle note={`Warehouse: ${data.backend}`}>Warehouse tables</PanelTitle>
      {data.tables.length === 0 ? (
        <Empty>No tables in the catalog yet.</Empty>
      ) : (
        <Table
          head={[
            { label: 'Layer' },
            { label: 'Tables', right: true },
            { label: 'Rows', right: true },
            { label: 'Private', right: true },
            { label: 'Last built (UTC)' },
          ]}
        >
          {data.tables.map((t) => (
            <tr key={t.layer} className={`border-b ${RULE}`}>
              <td className={`${TD} font-semibold`}>{t.layer}</td>
              <td className={NUM}>{num(t.tables)}</td>
              <td className={NUM}>{num(t.rows)}</td>
              <td className={NUM}>{num(t.private)}</td>
              <td className={TD}>{t.built_at_utc ? String(t.built_at_utc).slice(0, 16).replace('T', ' ') : DASH}</td>
            </tr>
          ))}
        </Table>
      )}

      <PanelTitle note="All seasons added up">Coverage by competition</PanelTitle>
      <p className={`text-sm ${MUTED}`}>
        Each cell is the share of rows with this data.{' '}
        <span className="inline-block bg-green px-1 text-white">90% or more</span>{' '}
        <span className="inline-block bg-amber px-1 text-ink">20 to 90%</span>{' '}
        <span className="inline-block bg-red px-1 text-white">under 20%</span>
      </p>
      {data.style_gap_players !== null && data.style_gap_players > 0 && (
        <Note>
          {data.style_gap_players === 1 ? '1 player has' : `${num(data.style_gap_players)} players have`} no bowling style
          yet. Their balls count as "unknown style".
        </Note>
      )}
      {matrix.rows.length === 0 ? (
        <div className="mt-4">
          <Empty>No coverage rows yet.</Empty>
        </div>
      ) : (
        <div className="scroll-x mt-4">
          <table className="w-full border-collapse text-sm" style={{ minWidth: 200 + matrix.comps.length * 72 }}>
            <thead className="label bg-ink text-[11px] text-white">
              <tr>
                <th className={`${TH} sticky left-0 bg-ink text-left`}>Layer</th>
                {matrix.comps.map((c) => (
                  <th key={c} className={`${TH} text-center`}>
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {matrix.rows.map((row) => (
                <tr key={row.layer} className={`border-b ${RULE}`}>
                  <th scope="row" className={`${TD} sticky left-0 bg-white text-left font-semibold`}>
                    {row.layer}
                    <span className={`block text-[11px] font-normal ${MUTED}`}>
                      {[row.layer_group, row.unit].filter(Boolean).join(' · ')}
                    </span>
                  </th>
                  {matrix.comps.map((c) => {
                    const cell = matrix.cells.get(`${row.layer}|${c}`)
                    const pct = cell?.pct ?? null
                    return (
                      <td
                        key={c}
                        className={`border border-white px-2 py-2 text-center tabular-nums ${cellStyle(pct)}`}
                        title={cell ? `${num(cell.numerator)} of ${num(cell.denominator)}${cell.unit ? ` ${cell.unit}` : ''}` : 'No data'}
                      >
                        {pct === null ? DASH : `${num(pct, pct < 10 ? 1 : 0)}%`}
                      </td>
                    )
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  )
}

// ---------------------------------------------------------------- evals

export function AdminEvals() {
  const { data, error } = useFresh<AdminEvalsResponse>('/api/admin/evals')
  if (!data) return <LoadState error={error} what="Eval results" />
  return (
    <section>
      <PanelTitle>Eval suites</PanelTitle>
      {data.suites.length === 0 ? (
        <Empty>No eval results stored yet.</Empty>
      ) : (
        <Table head={[{ label: 'Suite' }, { label: 'Model' }, { label: 'Passed', right: true }, { label: 'Last run' }]}>
          {data.suites.map((s) => (
            <tr key={`${s.suite}|${s.model}`} className={`border-b ${RULE}`}>
              <td className={`${TD} font-semibold`}>{s.suite}</td>
              <td className={`${TD} font-mono text-xs`}>{s.model ?? DASH}</td>
              <td className={`${NUM} ${s.passed < s.cases ? 'text-red' : 'text-green'} font-semibold`}>
                {num(s.passed)} / {num(s.cases)}
              </td>
              <td className={TD}>{when(s.last_run)}</td>
            </tr>
          ))}
        </Table>
      )}
      <PanelTitle note="From eval/results">Run summaries</PanelTitle>
      {data.runs.length === 0 ? (
        <Empty>No run summaries yet.</Empty>
      ) : (
        <ul className="grid gap-4 lg:grid-cols-2">
          {data.runs.map((r) => (
            <li key={r.file} className="border-2 border-ink p-4">
              <h3 className="text-[17px] font-bold break-words">{r.title}</h3>
              <p className={`mt-1 font-mono text-[11px] break-all ${MUTED}`}>{r.file}</p>
              {r.lines.length > 0 && (
                <ul className="mt-3 space-y-1 text-sm">
                  {r.lines.map((line, i) => (
                    <li key={i} className="border-l-4 border-blue pl-3 break-words">
                      {line}
                    </li>
                  ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

// ---------------------------------------------------------------- auction

function cr(value: number | null | undefined): string {
  return value === null || value === undefined ? DASH : `${num(value, 2)} cr`
}

function Metric({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div className="border-2 border-t-8 border-ink border-t-blue p-4">
      <p className="label text-[10px]">{label}</p>
      <p className="display mt-2 text-[36px]">{value}</p>
      <p className={`mt-1 text-xs ${MUTED}`}>{note}</p>
    </div>
  )
}

function ModelCard({ card }: { card: PriceModelCard | null }) {
  if (!card) return <Empty>The active pool has no price model card.</Empty>
  const last = card.baselines?.last_price
  const base = card.baselines?.min_base_price
  return (
    <>
      <p className={`text-sm ${MUTED}`}>
        {[card.model, card.train && `Trained on ${card.train}`, card.test && `tested on ${card.test}`].filter(Boolean).join('. ')}.
      </p>
      <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Metric label="Mean error" value={cr(card.mae_cr)} note="Mid price against the sale price" />
        <Metric label="Median error" value={cr(card.median_ae_cr)} note="Half the sales are closer than this" />
        <Metric label="Rank match" value={num(card.spearman, 2)} note="Spearman: 1 is the same order" />
        <Metric
          label="Inside the band"
          value={card.band_coverage_p10_p90 === null || card.band_coverage_p10_p90 === undefined ? DASH : `${num(card.band_coverage_p10_p90 * 100, 0)}%`}
          note="Sales between P10 and P90 (aim: 80%)"
        />
      </div>
      <div className="mt-4">
        <Table minWidth={480} head={[{ label: 'Test sales: method' }, { label: 'Mean error', right: true }]}>
          <tr className={`border-b ${RULE}`}>
            <td className={`${TD} font-semibold`}>Price model</td>
            <td className={NUM}>{cr(card.mae_cr)}</td>
          </tr>
          <tr className={`border-b ${RULE}`}>
            <td className={TD}>Minimum base price for all</td>
            <td className={NUM}>{cr(base?.mae_cr)}</td>
          </tr>
          {last && (
            <>
              <tr className={`border-b ${RULE}`}>
                <td className={TD}>Last IPL price ({plural(last.n, 'sale')} with one)</td>
                <td className={NUM}>{cr(last.mae_cr)}</td>
              </tr>
              <tr className={`border-b ${RULE}`}>
                <td className={TD}>Price model on the same {plural(last.n, 'sale')}</td>
                <td className={NUM}>{cr(last.model_mae_cr_same_rows)}</td>
              </tr>
            </>
          )}
        </Table>
      </div>
      {card.assumptions && card.assumptions.length > 0 && (
        <>
          <h3 className="label mt-5 text-[12px]">Assumptions</h3>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">
            {card.assumptions.map((a) => (
              <li key={a}>{a}</li>
            ))}
          </ul>
        </>
      )}
    </>
  )
}

function readText(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(typeof reader.result === 'string' ? reader.result : '')
    reader.onerror = () => reject(new Error('read'))
    reader.readAsText(file)
  })
}

function PoolUpload({ disabled, onDone }: { disabled: boolean; onDone: () => void }) {
  const [label, setLabel] = useState('')
  const [file, setFile] = useState<File | null>(null)
  const action = useAction()
  const upload = () =>
    action.run(async () => {
      if (!file) throw new ApiError(0, 'Choose a CSV file first.')
      let csv: string
      try {
        csv = await readText(file)
      } catch {
        throw new ApiError(0, 'Could not read the file. Try again.')
      }
      if (csv.trim().length < 10) throw new ApiError(0, 'The file is empty.')
      if (csv.length > 500_000) throw new ApiError(0, 'The file is too large (limit: 500,000 characters).')
      const done = await postJson<PoolUploadResult>('/api/admin/auction/pool', { label: label.trim(), csv })
      onDone()
      setLabel('')
      setFile(null)
      const gap = done.unlinked.length
        ? ` No data found for ${plural(done.unlinked.length, 'player')} (priced from the base price only): ${done.unlinked.join(', ')}.`
        : ' Every player has a link to the data.'
      return `Pool version ${done.pool_version} is stored with ${plural(done.players, 'player')}. It is now active. Store and approve the plans again.${gap}`
    })
  return (
    <div className="border-2 border-ink p-4">
      <h3 className="label text-[12px]">Upload a new pool (CSV)</h3>
      <p className={`mt-1 text-xs ${MUTED}`}>
        Columns: name, overseas (yes or no), role (batter, keeper, allrounder or bowler). Optional: player_id,
        nationality, capped, base_cr, bowl (pace or spin). The new pool becomes active.
      </p>
      <div className="mt-3 grid gap-3 sm:grid-cols-2">
        <label className="block">
          <span className="label text-[10px]">Label</span>
          <input
            value={label}
            onChange={(e) => setLabel(e.target.value)}
            maxLength={120}
            placeholder="Official register, Dec 2026"
            disabled={disabled}
            className="mt-1 h-11 w-full border-2 border-ink px-3 text-sm disabled:border-[#c5c9d2] disabled:bg-[#f1f2f4]"
          />
        </label>
        <label className="block">
          <span className="label text-[10px]">CSV file</span>
          <input
            type="file"
            accept=".csv,text/csv"
            disabled={disabled}
            onChange={(e: ChangeEvent<HTMLInputElement>) => setFile(e.target.files?.[0] ?? null)}
            className="mt-1 block min-h-11 w-full text-sm file:mr-3 file:min-h-11 file:border-0 file:bg-ink file:px-4 file:font-semibold file:text-white"
          />
        </label>
      </div>
      <div className="mt-3">
        <Button onClick={upload} disabled={disabled || action.busy || !file || label.trim().length < 3}>
          {action.busy ? 'Uploading…' : 'Upload pool'}
        </Button>
      </div>
      <Messages error={action.error} notice={action.notice} />
    </div>
  )
}

function modifierName(key: string): string {
  const text = key.replace(/_/g, ' ').replace(/\bcr\b/, '(cr)').replace(/\byrs\b/, '(years)').replace(/\bw\b/, 'weight')
  return text.charAt(0).toUpperCase() + text.slice(1)
}

function PlanCard({
  plan,
  stored,
  requireReview,
  busy,
  onReview,
}: {
  plan: TeamPlan
  stored: boolean
  requireReview: boolean
  busy: boolean
  onReview: (team: string, approve: boolean) => void
}) {
  const reviewed = !!plan.reviewed_by
  const top = plan.history?.top_buy
  return (
    <li className="flex flex-col border-2 border-ink p-4">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="display text-[32px] uppercase">{plan.team}</h3>
        <span
          className={`label inline-block -skew-x-12 px-3 py-1 text-[10px] ${reviewed ? 'bg-green text-white' : 'bg-orange text-ink'}`}
        >
          <span className="inline-block skew-x-12">{reviewed ? 'Approved' : 'Not approved'}</span>
        </span>
        <span className={`text-xs ${MUTED}`}>Made by {plan.source}</span>
      </div>
      <p className={`mt-1 text-xs ${MUTED}`}>
        {reviewed
          ? `Approved by ${plan.reviewed_by}${plan.reviewed_at ? `, ${nyTime(plan.reviewed_at)}` : ''}.`
          : requireReview
            ? 'Not live: this team bids on price bands and squad needs only.'
            : 'Live without approval (approval is not required now).'}
      </p>

      <h4 className="label mt-4 text-[11px]">Squad gaps</h4>
      {plan.gaps.length === 0 ? (
        <p className="mt-1 text-sm">No gaps.</p>
      ) : (
        <ul className="mt-1 flex flex-wrap gap-2">
          {plan.gaps.map((g) => (
            <li
              key={g.role}
              className={`border-2 px-2 py-1 text-xs font-semibold ${g.priority === 'high' ? 'border-red text-red' : 'border-ink'}`}
            >
              {g.count} {g.role}
              {g.priority === 'high' ? ' (high)' : ''}
              {g.overseas_ok ? ' · overseas OK' : ''}
            </li>
          ))}
        </ul>
      )}

      <h4 className="label mt-4 text-[11px]">Overseas policy</h4>
      <p className="mt-1 text-sm">{plan.overseas_policy}</p>

      <h4 className="label mt-4 text-[11px]">Top targets</h4>
      {plan.targets.length === 0 ? (
        <p className="mt-1 text-sm">No targets.</p>
      ) : (
        <ol className={`mt-1 divide-y ${RULE} border-y ${RULE}`}>
          {plan.targets.map((t) => (
            <li key={`${t.player_id ?? t.name}`} className="flex gap-3 py-2 text-sm">
              <span className="label w-12 shrink-0 pt-0.5 text-[10px]">Tier {t.tier}</span>
              <span className="min-w-0 flex-1">
                <span className="font-semibold">{t.name}</span>
                <span className={`block text-xs ${MUTED}`}>{t.reason}</span>
              </span>
              <span className="shrink-0 text-right tabular-nums">
                <span className="font-bold">{cr(t.max_bid_cr)}</span>
                <span className={`block text-[10px] ${MUTED}`}>max bid</span>
              </span>
            </li>
          ))}
        </ol>
      )}

      <details className="mt-4">
        <summary className="label min-h-11 cursor-pointer py-3 text-[11px]">Modifiers and history</summary>
        <dl className="grid grid-cols-[1fr_auto] gap-x-4 gap-y-1 text-sm">
          {Object.entries(plan.modifiers).map(([key, value]) => (
            <div key={key} className="contents">
              <dt className={MUTED}>{modifierName(key)}</dt>
              <dd className="text-right tabular-nums">{typeof value === 'number' ? num(value, 2) : String(value)}</dd>
            </div>
          ))}
        </dl>
        {plan.history && plan.history.buys !== undefined && (
          <p className={`mt-3 text-xs ${MUTED}`}>
            {plan.history.seasons}: {plural(plan.history.buys, 'buy')}, {cr(plan.history.spend_cr)} spent.
            {top && ` Top buy: ${top.name ?? 'unknown'} (${top.season}, ${cr(top.cr)}).`}
          </p>
        )}
      </details>

      <div className="mt-auto flex flex-wrap gap-2 pt-4">
        <Button onClick={() => onReview(plan.team, true)} disabled={!stored || busy || reviewed}>
          Approve
        </Button>
        <Button tone="outline" onClick={() => onReview(plan.team, false)} disabled={!stored || busy || !reviewed}>
          Withdraw approval
        </Button>
      </div>
    </li>
  )
}

export function AdminAuction() {
  const { data, error, reload } = useFresh<AdminAuctionResponse>('/api/admin/auction')
  const action = useAction()
  if (!data) return <LoadState error={error} what="The auction admin" />

  const activate = (version: number) =>
    action.run(async () => {
      await postJson(`/api/admin/auction/pool/${version}/activate`)
      reload()
      return `Pool version ${version} is now active.`
    })
  const generate = () =>
    action.run(async () => {
      const done = await postJson<GenerateResult>('/api/admin/auction/plans/generate')
      reload()
      return `${plural(done.stored, 'plan')} stored for pool version ${done.pool_version}. Approved plans did not change.`
    })
  const review = (team: string, approve: boolean) =>
    action.run(async () => {
      await postJson(`/api/admin/auction/plans/${encodeURIComponent(team)}/review`, { approve })
      reload()
      return approve ? `The ${team} plan is approved.` : `The ${team} plan is no longer approved.`
    })

  return (
    <section>
      {!data.migrated && <Note>The auction tables are not set up yet. You can look, but not change. {MIGRATION_NOTE}</Note>}
      <Messages error={action.error} notice={action.notice} />

      <PanelTitle note="Test sales only">Price model</PanelTitle>
      <ModelCard card={data.model_card} />

      <PanelTitle note={`Active: version ${data.active}`}>Pool versions</PanelTitle>
      <Table
        minWidth={640}
        head={[
          { label: 'Version', right: true },
          { label: 'Label' },
          { label: 'Source' },
          { label: 'Players', right: true },
          { label: 'Added' },
          { label: 'Status' },
        ]}
      >
        {data.pools.map((p) => (
          <tr key={p.pool_version} className={`border-b ${RULE}`}>
            <td className={`${NUM} font-semibold`}>{p.pool_version}</td>
            <td className={`${TD} break-words`}>{p.label}</td>
            <td className={TD}>{p.source}</td>
            <td className={NUM}>{num(p.players)}</td>
            <td className={TD}>{when(p.created_at)}</td>
            <td className={TD}>
              {p.is_active ? (
                <span className="label bg-volt px-2 py-1 text-[10px]">Active</span>
              ) : (
                <Button tone="outline" onClick={() => activate(p.pool_version)} disabled={!data.migrated || !p.stored || action.busy}>
                  Activate
                </Button>
              )}
            </td>
          </tr>
        ))}
      </Table>
      {data.pools.some((p) => !p.stored) && (
        <p className={`mt-2 text-xs ${MUTED}`}>A pool that is not stored yet lives only in the API. Store the plans once to save it.</p>
      )}

      <div className="mt-6">
        <PoolUpload disabled={!data.migrated} onDone={reload} />
      </div>

      <PanelTitle note={data.require_review ? 'Approval is required before a plan goes live.' : 'Approval is not required now.'}>
        Team plans
      </PanelTitle>
      <div className="flex flex-wrap items-center gap-3 bg-[#f1f2f4] p-4">
        <p className="flex-1 text-sm text-[#333a46]">
          {data.stored
            ? 'These plans are stored for the active pool. Storing again replaces plans that are not approved.'
            : 'These plans are made by rules now and are not stored. Store them to approve them.'}
        </p>
        <Button onClick={generate} disabled={!data.migrated || action.busy}>
          Store plans for review
        </Button>
      </div>
      {!data.migrated && <p className={`mt-2 text-xs ${MUTED}`}>Storing plans needs the Phase 3 migration.</p>}
      {data.plans.length === 0 ? (
        <div className="mt-4">
          <Empty>No team plans.</Empty>
        </div>
      ) : (
        <ul className="mt-4 grid gap-4 lg:grid-cols-2">
          {data.plans.map((plan) => (
            <PlanCard
              key={plan.team}
              plan={plan}
              stored={data.stored}
              requireReview={data.require_review}
              busy={action.busy}
              onReview={review}
            />
          ))}
        </ul>
      )}
    </section>
  )
}
