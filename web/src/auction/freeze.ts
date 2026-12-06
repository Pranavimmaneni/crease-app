// W-52: the frozen prediction of the 2027 auction. Many AI-only runs of the engine on the official pool, the same
// way as the proof tab (no user team; team plans as the live page has them), and for each player: the chance he is sold, his price
// spread when sold, and the chance of each buyer. api/app/auction/freeze.py runs this file with node and adds the
// price model's own bands (baseline B0), the file hashes and the seeds. Code only, no model call.
//
//   node web/src/auction/freeze.ts <state.json> <runs> <first seed>   (prints JSON on stdout)
import { createAuction, simulateAll, violations, type Player, type Rules, type TeamInit } from './engine.ts'

export interface FreezeInput {
  players: Player[]
  teams: TeamInit[]
  rules: Rules
}

export interface PlayerForecast {
  id: number
  player_id: number | null
  name: string
  p_sold: number // share of runs in which he is sold
  price_p10: number | null // sale price spread over the runs in which he is sold
  price_p50: number | null
  price_p90: number | null
  buyers: Record<string, number> // team -> share of all runs in which that team buys him
}

export interface TeamForecast {
  team: string
  spend_cr_mean: number
  bought_mean: number
}

export interface Forecast {
  runs: number
  first_seed: number
  violations: number
  players: PlayerForecast[]
  teams: TeamForecast[]
}

const quantile = (xs: number[], q: number): number | null => {
  if (!xs.length) return null
  const s = xs.slice().sort((x, y) => x - y)
  return Math.round(s[Math.min(s.length - 1, Math.floor(q * s.length))] * 100) / 100
}

/** `runs` AI-only auctions with seeds firstSeed, firstSeed + 1, ...; the same seeds give the same forecast. */
export function forecast(input: FreezeInput, runs = 200, firstSeed = 1): Forecast {
  const init = input // the teams as the live page gets them (freeze.py: a plan only when it is reviewed)
  const prices = new Map<number, number[]>(input.players.map((p) => [p.id, []]))
  const buyers = new Map<number, Record<string, number>>(input.players.map((p) => [p.id, {}]))
  const spend: Record<string, number> = {}
  const bought: Record<string, number> = {}
  let broken = 0
  for (let i = 0; i < runs; i++) {
    const a = simulateAll(createAuction(init, { seed: firstSeed + i, userTeam: null }))
    broken += violations(a).length
    for (const r of a.results) {
      if (!r.sold || r.team === null || r.price === null) continue
      prices.get(r.player_id)!.push(r.price)
      const b = buyers.get(r.player_id)!
      b[r.team] = (b[r.team] ?? 0) + 1
    }
    for (const code of a.order) {
      spend[code] = (spend[code] ?? 0) + a.teams[code].bought.reduce((s, b) => s + b.price, 0)
      bought[code] = (bought[code] ?? 0) + a.teams[code].bought.length
    }
  }
  const r3 = (x: number) => Math.round(x * 1000) / 1000
  return {
    runs,
    first_seed: firstSeed,
    violations: broken,
    players: input.players.map((p) => {
      const ps = prices.get(p.id)!
      return {
        id: p.id,
        player_id: p.player_id,
        name: p.name,
        p_sold: r3(ps.length / runs),
        price_p10: quantile(ps, 0.1),
        price_p50: quantile(ps, 0.5),
        price_p90: quantile(ps, 0.9),
        buyers: Object.fromEntries(Object.entries(buyers.get(p.id)!).map(([t, n]) => [t, r3(n / runs)])),
      }
    }),
    teams: input.teams.map((t) => ({
      team: t.team,
      spend_cr_mean: Math.round(((spend[t.team] ?? 0) / runs) * 100) / 100,
      bought_mean: r3((bought[t.team] ?? 0) / runs),
    })),
  }
}

// CLI (node): only when this file is the entry point, so the browser bundle and the tests can import it.
const argv = (globalThis as { process?: { argv: string[] } }).process?.argv
if (argv && argv[1] && /freeze\.ts$/.test(argv[1].replace(/\\/g, '/'))) {
  // a non-literal specifier: the app's TypeScript build (no node types) does not look at it
  const fs = (await import(['node', 'fs'].join(':'))) as { readFileSync: (p: string, e: string) => string }
  const state = JSON.parse(fs.readFileSync(argv[2], 'utf8')) as FreezeInput
  console.log(JSON.stringify(forecast(state, Number(argv[3] ?? 200), Number(argv[4] ?? 1))))
}
