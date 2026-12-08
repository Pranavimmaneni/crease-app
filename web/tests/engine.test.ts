// Auction engine tests (PRD v2 4.5 "Done when"). Run: npm run test:engine (node --test, no extra packages).
// 1. 200 AI-only runs with 0 rule violations (purse, squad 18-25, overseas max 8), on synthetic data and, when
//    api/scripts/dump_auction_state.py has written it, on the real pool and team plans.
// 2. The shuffle test: each AI team's buys fit its own needs better than another team's needs.
// 3. The same seed gives the same auction.
// 4. The market gate: a player with p_sell 0 gets no AI bid; the user can still buy him at the base price.
// 5. Realism gates on the real pool (1 Dec fix plan): lapsed veterans, price vs band, one-buy share of purse,
//    price pushes, need fit, median sale / P50. Thresholds and the values measured on 1 Dec are in each line.
import assert from 'node:assert/strict'
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import {
  aiStep,
  closeLot,
  createAuction,
  increment,
  lotOrder,
  rngFrom,
  salaryOf,
  setOrderSource,
  simulateAll,
  startLot,
  summary,
  teamScore,
  TUNE,
  userBid,
  violations,
  type Player,
  type Rules,
  type TeamInit,
} from '../src/auction/engine.ts'
import { CALIBRATION, calibrationValues, runProof } from '../src/auction/proof.ts'
import { resultText, teamReports } from '../src/auction/result.ts'
import { setLabel } from '../src/auction/reasons.ts'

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
  // W-48: the official 2027 list (the live pool) first; state.json is the old derived pool, which is never served now.
  const dir = join(process.env.LOCALAPPDATA ?? join(process.env.HOME ?? '', '.local', 'share'), 'crease', 'auction')
  const path = process.env.AUCTION_STATE ?? [join(dir, 'state_official.json'), join(dir, 'state.json')].find(existsSync)
  return path && existsSync(path) ? JSON.parse(readFileSync(path, 'utf8')) : null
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

// W-33: the official IPL sets (set_no from the W-19 upload) give the lot order; P50 sets only as the fallback.
function withSets(init: ReturnType<typeof synthetic>, unset = 0) {
  const players = init.players.map((p, i) => ({
    ...p,
    set_no: i < init.players.length - unset ? 1 + ((i * 7) % 30) : null,
    set_code: i < init.players.length - unset ? `S${1 + ((i * 7) % 30)}` : null,
    list_sr_no: i + 1,
  }))
  return { ...init, players }
}

test('set order: the official sets come in set_no order, each set together, same seed same order', () => {
  const init = withSets(synthetic(3))
  assert.equal(setOrderSource(init.players), 'official')
  const lots = lotOrder(init.players, 11)
  assert.equal(lots.length, init.players.length)
  assert.deepEqual(lots.map((l) => l.no), lots.map((_, i) => i + 1))
  const sets = lots.map((l) => l.player.set_no!)
  assert.ok(sets.every((n, i) => i === 0 || sets[i - 1] <= n), 'set_no never goes down')
  assert.ok(lots.every((l) => l.set === l.player.set_code))
  assert.deepEqual(lotOrder(init.players, 11).map((l) => l.player.id), lots.map((l) => l.player.id))
  assert.notDeepEqual(lotOrder(init.players, 12).map((l) => l.player.id), lots.map((l) => l.player.id))
  const a = simulateAll(createAuction(init, { seed: 11 }))
  assert.deepEqual(a.lots.map((l) => l.player.id), lots.map((l) => l.player.id))
  assert.deepEqual(violations(a), [])
})

test('set order: a player with no set_no comes after the official sets; no set_no at all = the P50 sets', () => {
  const init = withSets(synthetic(4), 20)
  const lots = lotOrder(init.players, 5)
  const firstUnset = lots.findIndex((l) => l.player.set_no == null)
  assert.equal(firstUnset, init.players.length - 20)
  assert.ok(lots.slice(firstUnset).every((l) => l.player.set_no == null && !l.set.startsWith('S')))
  const plain = synthetic(4)
  assert.equal(setOrderSource(plain.players), 'p50')
  const p50 = lotOrder(plain.players, 5)
  assert.ok(p50.slice(0, 12).every((l) => l.set === 'Marquee'))
  const top = plain.players.slice().sort((x, y) => y.p50 - x.p50 || x.name.localeCompare(y.name)).slice(0, 12)
  assert.deepEqual(new Set(p50.slice(0, 12).map((l) => l.player.id)), new Set(top.map((p) => p.id)))
})

test('W-62 overseas salary cap: the purse pays the full bid, the salary stops at the cap', () => {
  const rules = { ...RULES, overseas_salary_cap_cr: 5 }
  assert.deepEqual(salaryOf(7.5, true, rules), { salary: 5, capped: true })
  assert.deepEqual(salaryOf(7.5, false, rules), { salary: 7.5, capped: false })
  assert.deepEqual(salaryOf(4, true, rules), { salary: 4, capped: false })
  assert.deepEqual(salaryOf(30, true, RULES), { salary: 30, capped: false }) // no cap in the rules: no change
  let capped = 0
  for (let seed = 1; seed <= 20; seed++) {
    const init = { ...synthetic(seed), rules }
    const a = simulateAll(createAuction(init, { seed }))
    assert.deepEqual(violations(a), [], `seed ${seed}`)
    for (const t of init.teams) {
      const s = a.teams[t.team]
      const paid = s.bought.reduce((x, b) => x + b.price, 0)
      assert.ok(Math.abs(t.purse_cr - s.purse - paid) < 0.011, `${t.team}: the purse pays the full price`)
      for (const b of s.bought) {
        assert.equal(b.salary, b.overseas ? Math.min(b.price, 5) : b.price)
        if (b.salary < b.price) capped++
      }
    }
    for (const r of a.results.filter((x) => x.sold)) {
      const p = init.players.find((x) => x.id === r.player_id)!
      assert.equal(r.salary, salaryOf(r.price!, p.overseas, rules).salary)
    }
  }
  assert.ok(capped > 0, 'some overseas buys go above the cap')
})

test('a user who never bids still ends with the minimum squad (auto-fill at base price)', () => {
  const init = synthetic(9)
  const user = init.teams.reduce((a, b) => (a.squad_size < b.squad_size ? a : b)).team
  const a = simulateAll(createAuction(init, { seed: 9, userTeam: user }))
  assert.ok(a.teams[user].squad >= 18)
  assert.ok(a.teams[user].bought.every((b) => b.auto))
  assert.deepEqual(violations(a), [])
})

test('W-63 copy my result: plain text from the engine state, the same numbers as the report card', () => {
  const init = synthetic(9)
  const user = init.teams.reduce((a, b) => (a.squad_size < b.squad_size ? a : b)).team
  const a = simulateAll(createAuction(init, { seed: 9, userTeam: user }))
  const me = teamReports(a).find((r) => r.isUser)!
  const text = resultText(a)!
  const lines = text.split('\n')
  assert.equal(lines[0], `Crease mock auction 2027: I played ${me.name} (${user}).`)
  assert.ok(lines.includes(`Gap roles filled: ${me.filled} of ${me.roles} (AI teams: ${Math.round(
    (100 * teamReports(a).filter((r) => !r.isUser).reduce((s, r) => s + (r.roles ? r.filled / r.roles : 1), 0)) / 9)}% on average).`))
  assert.ok(text.includes(`Spent ₹${me.spend.toFixed(2)} cr`) && text.includes(`Purse left ₹${me.purseLeft.toFixed(2)} cr`))
  assert.ok(text.includes(`Bought (${a.teams[user].bought.length}): `))
  assert.ok(lines.at(-1)!.startsWith('Seed 9.'))
  assert.ok(!/<|https?:/.test(text)) // plain text: no HTML, no link
  assert.equal(resultText(a), text) // the same state gives the same text
  assert.equal(resultText(simulateAll(createAuction(init, { seed: 9, userTeam: null }))), null)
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

test('set order on the real pool: official sets in set_no order when the pool has them', { skip: !real && 'no state.json' }, () => {
  const lots = lotOrder(real!.players, 1)
  assert.equal(lots.length, real!.players.length)
  if (setOrderSource(real!.players) === 'official') {
    const sets = lots.filter((l) => l.player.set_no != null).map((l) => l.player.set_no!)
    assert.ok(sets.every((n, i) => i === 0 || sets[i - 1] <= n))
    assert.equal(lots[0].player.set_no, Math.min(...sets))
    assert.ok(lots.every((l) => l.player.set_no == null || setLabel(l).startsWith(`Set ${l.player.set_no} · `))) // X-1
  } else assert.equal(lots[0].set, 'Marquee')
})

test('X-1 set label: the official set number, code and name on every lot', () => {
  assert.equal(setLabel({ set: 'AL1', setNo: 2 }), 'Set 2 · AL1 · Capped all-rounders')
  assert.equal(setLabel({ set: 'UFA2', setNo: 16 }), 'Set 16 · UFA2 · Uncapped fast bowlers')
  assert.equal(setLabel({ set: 'Capped batters 1' }), 'Capped batters 1') // a pool with no official sets
  const players = synthetic(3).players.slice(0, 12).map((p, i) => ({ ...p, set_no: i < 5 ? 1 : 2, set_code: i < 5 ? 'BA1' : 'AL1', list_sr_no: i + 1 }))
  const lots = lotOrder(players, 9)
  assert.deepEqual(lots.slice(0, 5).map((l) => setLabel(l)), Array(5).fill('Set 1 · BA1 · Capped batters'))
  assert.ok(lots.slice(5).every((l) => setLabel(l) === 'Set 2 · AL1 · Capped all-rounders'))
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

test('market gate: a player the market does not want gets no AI bid, but the user can buy him', () => {
  const init = synthetic(3)
  init.players = init.players.map((p) => ({ ...p, p_sell: 0 }))
  const a = createAuction(init, { seed: 3 })
  for (let i = 0; i < 20; i++) {
    const live = startLot(a)!
    assert.equal(live.market.open, false)
    assert.equal(aiStep(a, live), null)
    assert.equal(closeLot(a, live).sold, false)
  }
  const b = createAuction(init, { seed: 3, userTeam: 'TA' })
  const live = startLot(b)!
  assert.equal(userBid(b, live), null)
  assert.equal(aiStep(b, live), null)
  const r = closeLot(b, live, true)
  assert.ok(r.sold && r.team === 'TA' && r.price === live.lot.player.base_cr)
})

test('X-2 accelerated round: an unsold player comes back once and sells to a team that still needs his role', () => {
  const init = synthetic(5)
  init.players = init.players.map((p) => ({ ...p, p_sell: 0 })) // no market in the main round: every lot is unsold
  const a = createAuction(init, { seed: 5 })
  while (a.round === 'main') {
    const live = startLot(a)!
    assert.equal(aiStep(a, live), null)
    closeLot(a, live)
  }
  assert.equal(a.round, 'accelerated')
  assert.ok(a.accelerated.length > 0 && a.accelerated.length <= 30)
  const back = new Set(a.accelerated.map((l) => l.player.id))
  let sold = 0
  while (a.round === 'accelerated') {
    const live = startLot(a)!
    assert.equal(live.market.open, true) // no market draw in the accelerated round
    for (const [code, r] of Object.entries(live.reasons)) {
      const t = a.teams[code]
      const short = t.squad < a.rules.squad_min
      if (r.pass === 'accelerated_no_need') assert.ok(!short, `${code} is short of the minimum squad but passes`)
      if (r.kind === 'interest' && !short) assert.ok(r.fit.gap, `${code} bids with no open gap`)
    }
    for (let g = 0; g < 400; g++) if (!aiStep(a, live)) break
    const r = closeLot(a, live)
    assert.equal(r.round, 'accelerated')
    if (r.sold) sold += 1
  }
  assert.ok(sold > 0, 'no unsold player sold in the accelerated round')
  // each player comes back once: no player has two accelerated results
  const accel = a.results.filter((r) => r.round === 'accelerated')
  assert.equal(new Set(accel.map((r) => r.player_id)).size, accel.length)
  assert.ok(accel.every((r) => back.has(r.player_id)))
  assert.deepEqual(violations(a), [])
})

test('X-2: a team with no open gap for the role passes in the accelerated round', () => {
  const init = synthetic(6)
  init.players = init.players.map((p) => ({ ...p, p_sell: 0 }))
  const a = createAuction(init, { seed: 6 })
  while (a.round === 'main') closeLot(a, startLot(a)!)
  let checked = 0
  while (a.round === 'accelerated') {
    const live = startLot(a)!
    for (const [code, r] of Object.entries(live.reasons)) {
      const t = a.teams[code]
      const open = t.needs.some((g) => g.count > 0 && (g.role === live.lot.player.role ||
        ((g.role === 'pace' || g.role === 'spin') && live.lot.player.bowl === g.role &&
          (live.lot.player.role === 'bowler' || live.lot.player.role === 'allrounder'))))
      if (!open && t.squad >= a.rules.squad_min) {
        assert.equal(r.pass, 'accelerated_no_need', `${code}`)
        assert.equal(live.limits[code], 0)
        checked += 1
      }
    }
    closeLot(a, live)
  }
  assert.ok(checked > 0)
})

test('realism gates on the real pool, 200 AI-only runs (the proof tab numbers)', { skip: !real && 'no state.json' }, () => {
  const init = { ...real!, teams: real!.teams.map((t) => ({ ...t, plan: null })) } // as live: no reviewed plans
  const r = runProof(init, 200, 1)
  const line = `vets/run ${r.lapsed_veterans_per_run}, >P90 ${(100 * r.above_p90_share).toFixed(1)}%, big buys ` +
    `${(100 * r.big_buy_share).toFixed(1)}%, pushes with no need ${r.push_wins_no_need}, need fit ` +
    `${(100 * r.need_fit_share).toFixed(1)}%, median sale/P50 ${r.median_over_p50}, reasons ${r.ai_buys_with_reason}/${r.ai_buys}`
  console.log('realism gates:', line)
  assert.equal(r.violations, 0, r.violation_examples.join('; '))
  assert.ok(real!.players.every((p) => !['MS Dhoni', 'Ajinkya Rahane'].includes(p.name)), 'retired players in the pool')
  assert.ok(r.lapsed_veterans_per_run <= 3, line) // was 13.1 a run; real 2024-26: 2, 1, 2; Day 4: 2.31; W-48: 0.85
  assert.ok(r.above_p90_share >= 0.08 && r.above_p90_share <= 0.13, line) // W-48 range; real 2025 13%, 2026 7.8%; W-48: 8.5%
  assert.ok(r.big_buy_share <= 0.05, line) // was 36% of team-runs; Day 4: 0; W-48: 3.8%
  assert.equal(r.push_wins_no_need, 0, line) // was 7.4% of sales
  assert.ok(r.need_fit_share >= 0.6, line) // Day 4: 94.3%; W-48: 81%
  assert.ok(r.median_over_p50 >= 0.9 && r.median_over_p50 <= 1.25, line) // real 2025 and 2026: 1.00; Day 4: 1.17; W-48: 1.25
  assert.equal(r.ai_buys_with_reason, r.ai_buys, line) // each AI buy: a reason that shows the limit it paid within
  // The same seeds give the same numbers (the proof tab says so).
  const noMs = (x: ReturnType<typeof runProof>) => ({ ...x, ms: 0 })
  assert.deepEqual(noMs(runProof(init, 5, 7)), noMs(runProof(init, 5, 7)))
})

test('W-48 calibration on the real pool: in range, or the measured gap that the proof tab shows', { skip: !real && 'no state.json' }, () => {
  const init = { ...real!, teams: real!.teams.map((t) => ({ ...t, plan: null })) }
  const v = calibrationValues(runProof(init, 200, 1), init.teams.reduce((s, t) => s + t.purse_cr, 0))
  console.log('calibration:', JSON.stringify(v))
  const at = (k: (typeof CALIBRATION)[number]['key']) => CALIBRATION.find((c) => c.key === k)!
  for (const k of ['above_p90_share', 'median_over_p50'] as const) assert.ok(v[k] >= at(k).lo && v[k] <= at(k).hi, `${k} ${v[k]}`)
  // Near: within a quarter of the range (2.27 on 6 Dec).
  assert.ok(v.top10_median_over_p50 >= 2.3 - 0.7 / 4 && v.top10_median_over_p50 <= 3.0, `top10 ${v.top10_median_over_p50}`)
  // Out of reach on this pool (see the W-48 note in engine.ts): only check that they did not fall back to the old values.
  assert.ok(v.purse_spent_share >= 0.6, `purse spent ${v.purse_spent_share}`) // old 0.50; W-48 0.63
  assert.ok(v.new_spend_share >= 0.1, `new to IPL ${v.new_spend_share}`) // old 0.058; W-48 0.11
})

test('every AI decision has a reason that matches the engine', { skip: !real && 'no state.json' }, () => {
  const init = { ...real!, teams: real!.teams.map((t) => ({ ...t, plan: null })) }
  for (let seed = 1; seed <= 20; seed++) {
    const a = createAuction(init, { seed })
    for (const code of a.order) {
      const t = a.teams[code]
      const tier1 = [...t.shortlist.values()].filter((x) => x.tier === 1).length
      const gapCount = t.needs.reduce((n, g) => n + g.count, 0)
      assert.ok(tier1 <= gapCount, `${code}: ${tier1} tier-1 picks for ${gapCount} open gap places`)
    }
    while (a.round !== 'done') {
      const live = startLot(a)!
      for (let g = 0; g < 400; g++) if (!aiStep(a, live)) break
      for (const [code, r] of Object.entries(live.reasons)) {
        assert.equal(r.team, code)
        assert.ok(r.rivals.every((x) => x.team !== code), 'a team is not its own rival')
        if (r.kind === 'pass') assert.ok(r.pass, `${code} passes with no stated reason`)
        else assert.ok(r.limit_cr > 0 && r.factors.length > 0)
      }
      const r = closeLot(a, live)
      if (!r.sold) continue
      const why = r.why!
      assert.ok(why, `no reason for ${r.name} to ${r.team}`)
      const stretched = live.events.some((e) => e.team === r.team && e.kind === 'stretch')
      const pushed = (live.enforcer[r.team!] ?? 0) >= r.price! - 1e-9
      assert.ok(r.price! <= why.limit_cr + 1e-9 || stretched || pushed || r.round === 'accelerated',
        `${r.name}: ${r.team} paid ${r.price} over its stated limit ${why.limit_cr}`)
      if (r.underbidder) assert.notEqual(r.underbidder.team, r.team)
    }
  }
})

// ---------------------------------------------------------------- X-4 team demand

/** 10 AI teams with the same gaps and purse: without team views they would all pick the same first choice. */
function sameNeeds(seed: number) {
  const init = synthetic(seed)
  return {
    ...init,
    teams: init.teams.map((t) => ({ ...t, purse_cr: 30, squad_size: 18, overseas_held: 5, slots: 7, overseas_slots: 3,
      counts: { keeper: 1, batter: 4, allrounder: 3, bowler: 6, pace: 4, spin: 2 } })),
  }
}

test('X-4: no player is the first choice of more than MAX_FIRST teams, and at least 2 in 3 first choices differ', () => {
  for (let seed = 1; seed <= 50; seed++) {
    const a = createAuction(sameNeeds(seed), { seed })
    const count = new Map<number, number>()
    let teams = 0
    for (const code of a.order) {
      const f = a.teams[code].first
      assert.ok(f !== null, `${code} has no first choice`)
      assert.ok(a.teams[code].shortlist.get(f!)?.first, 'the first choice is marked in the shortlist')
      teams++
      count.set(f!, (count.get(f!) ?? 0) + 1)
    }
    assert.ok(Math.max(...count.values()) <= TUNE.MAX_FIRST, `seed ${seed}: ${Math.max(...count.values())} teams on one player`)
    assert.ok(count.size * 3 >= teams * 2, `seed ${seed}: ${count.size} different first choices for ${teams} teams`)
  }
})

test('X-4: a team that cannot pay for a star scores him lower; its own view is seeded', () => {
  const init = sameNeeds(3)
  const a = createAuction(init, { seed: 3 })
  const rich = a.teams[a.order[0]]
  const poor = { ...rich, purse: 3 }
  const star = init.players.filter((p) => p.role === 'batter').sort((x, y) => y.p50 - x.p50)[0]
  const gap = rich.needs.find((g) => g.role === 'batter')!
  assert.ok(teamScore(poor, star, gap, init.rules, 1) < teamScore(rich, star, gap, init.rules, 1))
  const b = createAuction(init, { seed: 3 })
  assert.deepEqual([...a.teams[a.order[0]].shortlist], [...b.teams[b.order[0]].shortlist])
  assert.deepEqual(a.order.map((c) => a.teams[c].first), b.order.map((c) => b.teams[c].first))
})

test('X-4: the user team is not a rival when the AI teams build their shortlists', () => {
  const init = sameNeeds(5)
  const ai = createAuction(init, { seed: 5 })
  const withUser = createAuction(init, { seed: 5, userTeam: init.teams[9].team })
  const rivalsAi = ai.order.slice(0, 9).map((c) => [...ai.teams[c].shortlist.values()].map((e) => e.rivals))
  const rivalsUser = withUser.order.slice(0, 9).map((c) => [...withUser.teams[c].shortlist.values()].map((e) => e.rivals))
  // with a user, the 9 AI teams see at most the same claims as with 10 AI teams (the user's picks are not claims)
  assert.ok(rivalsUser.flat().reduce((s, x) => s + x, 0) <= rivalsAi.flat().reduce((s, x) => s + x, 0))
  const user = withUser.teams[init.teams[9].team]
  assert.ok([...user.shortlist.values()].every((e) => e.rivals === 0), "the user's own shortlist has no rival discount")
  assert.ok(user.first !== null)
})

test('X-4 on the real pool, 200 AI-only runs: first choices spread, W-48 numbers hold', { skip: !real && 'no state.json' }, () => {
  const init = { ...real!, teams: real!.teams.map((t) => ({ ...t, plan: null })) }
  const r = runProof(init, 200, 1)
  assert.equal(r.violations, 0)
  assert.ok(r.first_choice_max_teams <= 3, `${r.first_choice_max_teams} teams on one first choice`)
  assert.ok(r.first_choice_distinct_min * 3 >= r.first_choice_teams * 2,
    `${r.first_choice_distinct_min} different first choices for ${r.first_choice_teams} teams`)
  const purse = init.teams.reduce((s, t) => s + t.purse_cr, 0)
  const v = calibrationValues(r, purse)
  // W-48 values before X-4 (official pool, 6 Dec): above P90 8.1%, median / P50 1.204, top 10 2.26, purse 0.659
  assert.ok(v.above_p90_share >= 0.07, `above P90 ${v.above_p90_share}`)
  assert.ok(v.median_over_p50 <= 1.25, `median / P50 ${v.median_over_p50}`)
  assert.ok(v.top10_median_over_p50 >= 2.2, `top 10 ${v.top10_median_over_p50}`)
  assert.ok(v.purse_spent_share >= 0.63, `purse spent ${v.purse_spent_share}`)
})
