// Home (F1): Ask box, 3 chips, competition filter, 4 popular stat cards, featured players.
// Look: design spec v2, mockup 01_home. Home keeps its own content (plan v4); the mockup-only parts (player in form,
// live lot, shot map, pitch map, rankings) are not built. The Ask box and the filters sit in the one blue hero.
import { Link } from 'react-router-dom'
import { query, useApi, type Card, type Featured } from '../lib/api'
import { useFilters, withFilters } from '../lib/filters'
import { num, sr } from '../lib/format'
import { Empty, ErrorBox, FilterBar, Hero, Loading, Page, SectionTitle } from '../components/ui'
import { AskForm } from './Ask'
import { ON_HERO } from './Player'
import { FeaturedCard } from './Players'

// Fills from the Tile tones of the spec: blue, violet, card, green.
const CARD_STYLE: Record<Card['kind'], { bg: string; kicker: string; sub: string }> = {
  form: { bg: 'bg-blue text-white border-transparent', kicker: 'Form', sub: 'text-white/90' },
  weak_spot: { bg: 'bg-violet text-white border-transparent', kicker: 'Weak spot', sub: 'text-white/90' },
  bowler_edge: { bg: 'bg-card text-fg border-line', kicker: 'Bowler edge', sub: 'text-muted' },
  venue: { bg: 'bg-green text-white border-transparent', kicker: 'Venue', sub: 'text-white/90' },
}

function StatCard({ card }: { card: Card }) {
  const style = CARD_STYLE[card.kind]
  const value = card.kind === 'bowler_edge' ? num(card.value, 1) : sr(card.value)
  const compare = card.kind === 'bowler_edge' ? num(card.compare_value, 1) : sr(card.compare_value)
  const link = card.kind === 'venue' && card.venue_id ? `/venues/${card.venue_id}` : card.kind === 'weak_spot' ? `/matchups/${card.player_id}` : `/players/${card.player_id}`
  const [filters] = useFilters()
  return (
    <Link
      to={withFilters(link, filters)}
      className={`flex min-h-[200px] w-[280px] shrink-0 snap-start flex-col rounded-card border p-[18px] shadow-[var(--shadow-card)] sm:w-auto lg:min-h-[220px] lg:p-[22px] ${style.bg}`}
    >
      <span className="label text-[11px]">
        {card.player} · {style.kicker}
      </span>
      {card.value == null ? (
        <span className={`mt-6 text-sm ${style.sub}`}>Not enough balls for this card under this filter. Try All T20.</span>
      ) : (
        <>
          <span className="display mt-3 text-[56px]">{value}</span>
          <span className="mt-2 text-[14px] font-semibold">{card.label}</span>
          <span className={`mt-auto pt-3 text-[13px] ${style.sub}`}>
            {compare} {card.compare_label} · {num(card.balls)} balls
          </span>
        </>
      )}
    </Link>
  )
}

export default function Home() {
  const [filters] = useFilters()
  const cards = useApi<{ cards: Card[] }>(`/api/home${query(filters)}`)
  const featured = useApi<{ players: Featured[] }>(`/api/featured${query(filters)}`)
  return (
    <>
      <Page className="pt-4 lg:pt-5">
        <Hero color="blue" className="px-5 py-7 lg:px-[38px] lg:py-[44px]">
          <h1 className="display text-[48px] uppercase sm:text-[72px] lg:text-[104px]">
            Ask anything.
            <br />
            <span className="text-volt">See every ball.</span>
          </h1>
          <p className="mt-4 hidden max-w-[520px] text-[17px] text-white lg:block">
            Men's T20 cricket, ball by ball: T20Is, IPL, SMAT, BBL, CPL and the T20 Blast.
          </p>
          <div className={`mt-6 lg:mt-8 ${ON_HERO}`}>
            <AskForm />
          </div>
          <div className={`mt-6 ${ON_HERO}`}>
            <FilterBar />
          </div>
        </Hero>
      </Page>

      <Page className="pb-6">
        <SectionTitle>
          Popular stats<span className="label ml-2 align-middle text-[11px] text-muted sm:hidden">· swipe</span>
        </SectionTitle>
        {cards.error && <ErrorBox message={cards.error} />}
        {cards.loading && !cards.data && <Loading />}
        {cards.data && (
          <div className="scroll-x -mx-4 flex snap-x gap-3.5 px-4 pb-2 sm:mx-0 sm:grid sm:grid-cols-2 sm:px-0 lg:grid-cols-4 lg:gap-[18px]">
            {cards.data.cards.map((c) => (
              <StatCard key={c.kind} card={c} />
            ))}
          </div>
        )}

        <SectionTitle>Featured players</SectionTitle>
        {featured.data && (
          <ul className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3 lg:gap-[18px]">
            {featured.data.players.map((p) => (
              <li key={p.player_id}>
                <FeaturedCard p={p} to={withFilters(`/players/${p.player_id}`, filters)} role={false} />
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
    </>
  )
}
