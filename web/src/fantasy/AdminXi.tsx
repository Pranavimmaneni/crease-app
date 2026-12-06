// Admin only (W-51): type the two playing XIs after the toss. The default team then uses only these 22 players.
import { useState } from 'react'
import { postJson } from '../lib/api'
import type { FantasyDefault, Side } from './types'

export function AdminXi({ data, onSaved }: { data: FantasyDefault; onSaved: () => void }) {
  const fx = data.fixture
  const start = new Set([...(data.confirmed?.team1 ?? []), ...(data.confirmed?.team2 ?? [])])
  const [picked, setPicked] = useState<Set<number>>(start)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const sides: { side: Side; name: string }[] = [
    { side: 'team1', name: fx.team1_name },
    { side: 'team2', name: fx.team2_name },
  ]
  const idsOf = (side: Side) =>
    data.players.filter((p) => p.side === side && p.player_id !== null && picked.has(p.player_id)).map((p) => p.player_id as number)
  const toggle = (id: number) => {
    const next = new Set(picked)
    if (next.has(id)) next.delete(id)
    else next.add(id)
    setPicked(next)
  }
  const send = async (path: string, body: unknown, done: string) => {
    setBusy(true)
    setMessage(null)
    try {
      await postJson(path, body)
      setMessage({ ok: true, text: done })
      onSaved()
    } catch (e) {
      setMessage({ ok: false, text: (e as Error).message })
    } finally {
      setBusy(false)
    }
  }
  return (
    <details className="mt-6 border border-line-strong p-4">
      <summary className="label cursor-pointer text-[11px] text-volt">Admin: confirmed XI</summary>
      <p className="mt-2 text-xs text-muted">
        Tick the 11 players of each team after the toss. Players with no player id cannot be ticked; a team with such a player can have fewer.
      </p>
      <div className="mt-3 grid gap-4 sm:grid-cols-2">
        {sides.map(({ side, name }) => (
          <fieldset key={side}>
            <legend className="text-sm font-semibold">
              {name} · {idsOf(side).length} ticked
            </legend>
            <ul className="mt-2 flex flex-col gap-1">
              {data.players
                .filter((p) => p.side === side)
                .map((p, i) => (
                  <li key={p.player_id ?? `none-${i}`}>
                    <label className={`flex min-h-9 items-center gap-2 text-sm ${p.player_id === null ? 'text-muted' : ''}`}>
                      <input
                        type="checkbox"
                        disabled={p.player_id === null}
                        checked={p.player_id !== null && picked.has(p.player_id)}
                        onChange={() => p.player_id !== null && toggle(p.player_id)}
                        className="h-5 w-5"
                      />
                      {p.name} <span className="text-xs text-muted">{p.role ?? ''}</span>
                    </label>
                  </li>
                ))}
            </ul>
          </fieldset>
        ))}
      </div>
      <div className="mt-3 flex flex-wrap gap-2">
        <button
          disabled={busy}
          onClick={() =>
            send('/api/fantasy/admin/confirmed-xi', { fixture_id: fx.fixture_id, team1: idsOf('team1'), team2: idsOf('team2') }, 'Saved. The team now uses the confirmed XIs.')
          }
          className="label h-11 bg-volt px-4 text-[11px] text-ink disabled:opacity-50"
        >
          Save confirmed XI
        </button>
        {data.confirmed && (
          <button
            disabled={busy}
            onClick={() => send('/api/fantasy/admin/confirmed-xi/clear', { fixture_id: fx.fixture_id }, 'Removed. The team uses the squads again.')}
            className="label h-11 border border-line-strong px-4 text-[11px] disabled:opacity-50"
          >
            Remove confirmed XI
          </button>
        )}
      </div>
      {message && (
        <p role={message.ok ? 'status' : 'alert'} className={`mt-2 text-sm ${message.ok ? 'text-green' : 'text-orange'}`}>
          {message.text}
        </p>
      )}
    </details>
  )
}
