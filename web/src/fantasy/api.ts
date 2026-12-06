// Fantasy calls. GET only, no account needed. A broken swap rule comes back as 400 {detail: {rule, message}}.
import type { SwapResult } from './types'

export class SwapRuleError extends Error {
  rule: string
  constructor(rule: string, message: string) {
    super(message)
    this.rule = rule
  }
}

export async function swapPlayer(args: {
  fixtureId: number
  team: number[]
  out: number
  in: number
  captain: number | null
  viceCaptain: number | null
  maxPerSide: number
}): Promise<SwapResult> {
  const params = new URLSearchParams({
    fixture_id: String(args.fixtureId),
    team: args.team.join(','),
    out: String(args.out),
    in: String(args.in),
    max_per_side: String(args.maxPerSide),
  })
  if (args.captain !== null) params.set('captain', String(args.captain))
  if (args.viceCaptain !== null) params.set('vice_captain', String(args.viceCaptain))
  const response = await fetch(`/api/fantasy/swap?${params}`, { headers: { Accept: 'application/json' } })
  let body: unknown = null
  try {
    body = await response.json()
  } catch {
    // not JSON
  }
  if (response.ok) return body as SwapResult
  const detail = (body as { detail?: unknown } | null)?.detail
  if (detail && typeof detail === 'object' && 'message' in detail) {
    const d = detail as { rule?: string; message: string }
    throw new SwapRuleError(d.rule ?? 'rule', d.message)
  }
  throw new Error(typeof detail === 'string' ? detail : `Request failed (${response.status})`)
}

/** The question for the "Ask about this" button (plan W-34). Ask fills the box and does not send it. */
export function askLink(player: string, opponent: string): string {
  const q = `${player} last 10 T20 innings strike rate and fantasy points v ${opponent}`
  return `/ask?q=${encodeURIComponent(q)}`
}
