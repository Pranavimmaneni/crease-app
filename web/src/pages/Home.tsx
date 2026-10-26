// Home (F1): Ask box, 3 chips, competition filter, 4 popular stat cards, featured players.
import { useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { query, useApi, type Card, type Featured } from '../lib/api'
import { useFilters, withFilters } from '../lib/filters'
import { econ, num, sr } from '../lib/format'
import { Empty, ErrorBox, FilterBar, Loading, Page, SectionTitle } from '../components/ui'

const CHIPS = ['Fastest at the death', 'Who gets Kohli out?', 'Chasing at Wankhede']

const CARD_STYLE: Record<Card['kind'], { bg: string; kicker: string; stripe: string }> = {
  form: { bg: 'bg-volt text-ink', kicker: 'Form', stripe: 'bg-ink' },
  weak_spot: { bg: 'bg-purple text-white', kicker: 'Weak spot', stripe: 'bg-volt' },
  bowler_edge: { bg: 'bg-red text-white', kicker: 'Bowler edge', stripe: 'bg-ink' },
  venue: { bg: 'bg-green text-white', kicker: 'Venue', stripe: 'bg-volt' },
}

function StatCard({ card }: { card: Card }) {
  const style = CARD_STYLE[card.kind]
  const value = card.kind === 'bowler_edge' ? num(card.value, 1) : sr(card.value)
  const compare = card.kind === 'bowler_edge' ? num(card.compare_value, 1) : sr(card.compare_value)
  const link = card.kind === 'venue' && card.venue_id ? `/venues/${card.venue_id}` : card.kind === 'weak_spot' ? `/matchups/${card.player_id}` : `/players/${card.player_id}`
  return (
    <Link
      to={link}
      className={`relative flex min-h-[230px] w-[300px] shrink-0 snap-start flex-col overflow-hidden p-5 sm:w-auto lg:min-h-[300px] ${style.bg}`}
    >
      <span aria-hidden="true" className={`absolute top-0 -right-8 h-full w-12 -skew-x-[14deg] ${style.stripe}`} />
      <span className="label relative pr-6">
        {card.player} · {style.kicker}
      </span>
      {card.value == null ? (
        <span className="relative mt-6 text-sm opacity-90">Not enough balls for this card under this filter. Try All T20.</span>
      ) : (
        <>
          <span className="display relative mt-4 text-[72px] lg:text-[84px]">{value}</span>
          <span className="relative mt-2 pr-8 text-[15px] font-semibold">{card.label}</span>
          <span className="relative mt-auto pt-3 pr-8 text-[13px] opacity-90">
            {compare} {card.compare_label} · {num(card.balls)} balls
          </span>
        </>
      )}
    </Link>
  )
}

function AskBox() {
  const [params] = useSearchParams()
  const [text, setText] = useState(params.get('ask') ?? '')
  const [note, setNote] = useState('')
  const submit = (e: FormEvent) => {
    e.preventDefault()
    setNote('Ask is being built (milestone M4). For now, open a player, matchup or venue page.')
  }
  return (
    <div>
      <form onSubmit={submit} className="flex h-14 max-w-[680px]" role="search" aria-label="Ask a question">
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Who scores fastest at the death?"
          aria-label="Ask a cricket question"
          className="min-w-0 flex-1 bg-white px-4 text-[15px] text-ink placeholder:text-[#6b7280] focus:outline-none"
        />
        <button type="submit" className="display w-24 bg-volt text-[22px] text-ink uppercase lg:w-28 lg:text-[26px]">
          Ask
        </button>
      </form>
      <div className="mt-3 flex flex-wrap gap-2">
        {CHIPS.map((chip) => (
          <button
            key={chip}
            onClick={() => setText(chip)}
            className="min-h-11 border border-line-strong px-3 text-[13px] font-semibold text-paper hover:border-paper"
          >
            {chip}
          </button>
        ))}
      </div>
      {note && (
        <p role="status" className="mt-3 text-sm text-volt">
          {note}
        </p>
      )}
    </div>
  )
}

export default function Home() {
  const [filters] = useFilters()
  const cards = useApi<{ cards: Card[] }>(`/api/home${query(filters)}`)
  const featured = useApi<{ players: Featured[] }>(`/api/featured${query(filters)}`)
  return (
    <>
      <section className="relative overflow-hidden">
        <div aria-hidden="true" className="absolute inset-y-0 right-0 hidden w-[42%] lg:block">
          <div className="absolute inset-y-0 left-[0%] w-[22%] -skew-x-[16deg] bg-blue" />
          <div className="absolute inset-y-0 left-[24%] w-[22%] -skew-x-[16deg] bg-purple" />
          <div className="absolute inset-y-0 left-[48%] w-[22%] -skew-x-[16deg] bg-green" />
          <div className="absolute inset-y-0 left-[72%] w-[40%] -skew-x-[16deg] bg-volt" />
        </div>
        <Page className="relative py-6 lg:py-20">
          <h1 className="display text-[56px] uppercase sm:text-[80px] lg:text-[128px]">
            Ask anything.
            <br />
            <span className="text-volt">See every ball.</span>
          </h1>
          <p className="mt-4 hidden max-w-[520px] text-[17px] text-paper/90 lg:block">
            Men's T20 cricket, ball by ball: T20Is, IPL, SMAT, BBL, CPL and the T20 Blast.
          </p>
          <div className="mt-6 lg:mt-8">
            <AskBox />
          </div>
          <div className="mt-6">
            <FilterBar />
          </div>
        </Page>
      </section>

      <section className="bg-ink lg:bg-paper lg:text-ink">
        <Page className="pb-6 lg:pt-6 lg:pb-16">
          <SectionTitle>
            Popular stats<span className="label ml-2 align-middle text-[11px] text-muted lg:hidden">· swipe</span>
          </SectionTitle>
          {cards.error && <ErrorBox message={cards.error} />}
          {cards.loading && !cards.data && <Loading />}
          {cards.data && (
            <div className="scroll-x -mx-4 flex snap-x gap-3 px-4 sm:mx-0 sm:grid sm:grid-cols-2 sm:px-0 lg:grid-cols-4">
              {cards.data.cards.map((c) => (
                <StatCard key={c.kind} card={c} />
              ))}
            </div>
          )}

          <SectionTitle>Featured players</SectionTitle>
          {featured.data && (
            <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {featured.data.players.map((p) => (
                <li key={p.player_id}>
                  <Link
                    to={withFilters(`/players/${p.player_id}`, filters)}
                    className="flex min-h-14 items-center justify-between bg-surface px-4 py-3 text-white"
                  >
                    <span className="text-[16px] font-bold">{p.full_name}</span>
                    <span>
                      <span className="display text-[28px] text-volt">{p.stat === 'SR' ? sr(p.value) : econ(p.value)}</span>
                      <span className="label ml-1 text-[10px] text-muted">{p.stat}</span>
                    </span>
                  </Link>
                </li>
              ))}
            </ul>
          )}
          {featured.data && featured.data.players.every((p) => p.value == null) && (
            <div className="mt-2">
              <Empty>None of the featured players has balls under this filter.</Empty>
            </div>
          )}
        </Page>
      </section>
    </>
  )
}
