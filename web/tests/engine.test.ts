// Auction engine tests (PRD v2 4.5 "Done when"). Run: npm run test:engine (node --test, no extra packages).
// 1. 200 AI-only runs with 0 rule violations (purse, squad 18-25, overseas max 8), on synthetic data and, when
//    api/scripts/dump_auction_state.py has written it, on the real pool and team plans.
// 2. The shuffle test: each AI team's buys fit its own needs better than another team's needs.
// 3. The same seed gives the same auction.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import {
  createAuction,
  increment,
  rngFrom,
  simulateAll,
  summary,
  violations,
  type Player,
  type Rules,
  type TeamInit,
} from '../src/auction/engine.ts'

const RULES: Rules = {
  squad_min: 18,
  squad_max: 25,
  overseas_max: 8,
  increments: [
    { from_cr: 0, step_cr: 0.05 },
    { from_cr: 1, step_cr: 0.1 },
    { from_cr: 2, step_cr: 0.2 },
    { from_cr: 3, step_cr: 0.25 },
  ],
}

function synthetic(seed: number): { players: Player[]; teams: TeamInit[]; rules: Rules } {
  const rng = rngFrom(seed)
  const roles = ['batter', 'keeper', 'allrounder', 'bowler'] as const
  const players: Player[] = Array.from({ length: 220 }, (_, i) => {
    const p50 = Math.round((0.3 + Math.pow(rng(), 3) * 14) * 100) / 100
    const role = roles[Math.floor(rng() * 4)]
    return {
      id: i + 1,
      player_id: i + 1,
      name: `Player ${i + 1}`,
      overseas: rng() < 0.6,
      capped: rng() < 0.7,
      role,
      bowl: role === 'bowler' || role === 'allrounder' ? (rng() < 0.6 ? 'pace' : 'spin') : null,
      age: 20 + Math.floor(rng() * 16),
      base_cr: p50 > 3 ? 2 : p50 > 1 ? 1 : 0.3,
      p10: Math.max(0.3, p50 * 0.4),
      p50,
      p90: p50 * 2,
    }
  })
  const teams: TeamInit[] = 'ABCDEFGHIJ'.split('').map((c, i) => {
    const squad = 15 + Math.floor(rng() * 8)
    const overseas = Math.min(8, 3 + Math.floor(rng() * 5))
    return {
      team: `T${c}`,
      name: `Team ${c}`,
      purse_cr: Math.round((5 + rng() * 45) * 100) / 100,
      squad_size: squad,
      overseas_held: overseas,
      slots: 25 - squad,
      overseas_slots: Math.min(8 - overseas, 25 - squad),
      counts: { keeper: i % 3, batter: 4, allrounder: 3, bowler: 6, pace: 4, spin: 2 },
      plan: null,
    }
  })
  return { players, teams, rules: RULES }
}

function realState(): { players: Player[]; teams: TeamInit[]; rules: Rules } | null {
  const path =
    process.env.AUCTION_STATE ??
    join(process.env.LOCALAPPDATA ?? join(process.env.HOME ?? '', '.local', 'share'), 'crease', 'auction', 'state.json')
  return existsSync(path) ? JSON.parse(readFileSync(path, 'utf8')) : null
}

test('increments follow the 2024-25 table', () => {
  assert.equal(increment(0.3, RULES), 0.05)
  assert.equal(increment(1.0, RULES), 0.1)
  assert.equal(increment(2.4, RULES), 0.2)
  assert.equal(increment(9.0, RULES), 0.25)
})

test('200 AI-only runs on synthetic data: 0 rule violations', () => {
  for (let seed = 1; seed <= 200; seed++) {
    const a = simulateAll(createAuction(synthetic(seed), { seed }))
    assert.deepEqual(violations(a), [], `seed ${seed}`)
  }
})

test('the same seed gives the same auction', () => {
  const s1 = summary(simulateAll(createAuction(synthetic(5), { seed: 42 })))
  const s2 = summary(simulateAll(createAuction(synthetic(5), { seed: 42 })))
  assert.deepEqual(s1, s2)
  const s3 = summary(simulateAll(createAuction(synthetic(5), { seed: 43 })))
  assert.notDeepEqual(s1.top, s3.top)
})

test('a user who never bids still ends with the minimum squad (auto-fill at base price)', () => {
  const init = synthetic(9)
  const user = init.teams.reduce((a, b) => (a.squad_size < b.squad_size ? a : b)).team
  const a = simulateAll(createAuction(init, { seed: 9, userTeam: user }))
  assert.ok(a.teams[user].squad >= 18)
  assert.ok(a.teams[user].bought.every((b) => b.auto))
  assert.deepEqual(violations(a), [])
})

const real = realState()

test('200 AI-only runs on the real pool and plans: 0 rule violations', { skip: !real && 'no state.json' }, () => {
  let sold = 0
  for (let seed = 1; seed <= 200; seed++) {
    const a = simulateAll(createAuction(real!, { seed }))
    assert.deepEqual(violations(a), [], `seed ${seed}`)
    sold += a.results.filter((r) => r.sold).length
  }
  const slots = real!.teams.reduce((s, t) => s + t.slots, 0)
  assert.ok(sold / 200 > slots * 0.6, `about ${Math.round(sold / 200)} players sold a run for ${slots} slots`)
})

test('shuffle test: each team buys for its own needs, not like a random team', { skip: !real && 'no state.json' }, () => {
  const fits = (gaps: { role: string }[], b: { role: string; bowl: string | null }) =>
    gaps.some((g) => g.role === b.role || ((g.role === 'pace' || g.role === 'spin') && g.role === b.bowl && b.role !== 'batter'))
  const own: Record<string, number[]> = {}
  const other: Record<string, number[]> = {}
  for (let seed = 1; seed <= 100; seed++) {
    const a = simulateAll(createAuction(real!, { seed }))
    const rng = rngFrom(seed * 7919)
    for (const t of real!.teams) {
      const buys = a.teams[t.team].bought
      if (!buys.length || !t.plan?.gaps.length) continue
      const others = real!.teams.filter((x) => x.team !== t.team && x.plan?.gaps.length)
      const random = others[Math.floor(rng() * others.length)]
      ;(own[t.team] ??= []).push(buys.filter((b) => fits(t.plan!.gaps, b)).length / buys.length)
      ;(other[t.team] ??= []).push(buys.filter((b) => fits(random.plan!.gaps, b)).length / buys.length)
    }
  }
  const mean = (x: number[]) => x.reduce((s, v) => s + v, 0) / x.length
  const report = Object.keys(own).map((k) => `${k} ${mean(own[k]).toFixed(2)} vs ${mean(other[k]).toFixed(2)}`)
  console.log('own-need fit vs random team:', report.join('; '))
  for (const k of Object.keys(own)) assert.ok(mean(own[k]) > mean(other[k]), report.join('; '))
})
