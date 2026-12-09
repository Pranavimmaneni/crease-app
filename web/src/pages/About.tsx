// About: what Crease is, where the data comes from, its licences and its known limits (PRD v2 section 6).
// Source names and limits come from the API: React renders them as plain text, never HTML.
import { useApi } from '../lib/api'
import type { AboutResponse } from '../lib/types_ops'
import { Empty, ErrorBox, Hero, Loading, Page, SectionTitle, Tag } from '../components/ui'

const COMPETITIONS = ['T20I', 'IPL', 'SMAT', 'BBL', 'CPL', 'T20 Blast', 'Non-official T20Is', 'MLC', 'SA20']

const CHECKS = [
  'Every number comes from a SQL query on the ball-by-ball data. The model does not make up numbers.',
  'Each answer shows its sample size and the data coverage behind it.',
  'A number from fewer than 30 balls has a "low sample" label.',
  'Text from other sites is a short quote with a link to the source.',
]

export default function About() {
  const about = useApi<AboutResponse>('/api/about')
  return (
    <>
      <Hero color="purple">
        <Page className="py-6 lg:py-12">
          <Tag>About</Tag>
          <h1 className="display mt-3 text-[52px] uppercase sm:text-[80px] lg:text-[120px]">Crease</h1>
          <p className="mt-2 max-w-[600px] text-[15px] text-white">
            Crease gives ball-by-ball stats for men's T20 cricket. Ask a question in plain English, or look up a player,
            a matchup or a ground.
          </p>
        </Page>
      </Hero>
      <Page className="py-4 pb-12 lg:py-8">
        <SectionTitle>9 competitions</SectionTitle>
        <ul className="flex flex-wrap gap-2" aria-label="Competitions">
          {COMPETITIONS.map((c) => (
            <li key={c} className="label border border-line-strong px-3 py-2 text-[11px]">
              {c}
            </li>
          ))}
        </ul>

        <SectionTitle>How answers are checked</SectionTitle>
        <ul className="grid gap-1 sm:grid-cols-2">
          {CHECKS.map((text) => (
            <li key={text} className="bg-surface px-4 py-3 text-sm">
              {text}
            </li>
          ))}
        </ul>

        {about.error && <ErrorBox message={about.error} />}
        {about.loading && !about.data && <Loading />}
        {about.data && (
          <>
            <SectionTitle note="Each source keeps its own licence.">Sources and licences</SectionTitle>
            {about.data.sources.length === 0 ? (
              <Empty>No sources listed.</Empty>
            ) : (
              <div className="scroll-x border border-line">
                <table className="w-full min-w-[640px] text-left text-sm">
                  <thead className="label bg-surface text-[10px] text-muted">
                    <tr>
                      <th className="px-3 py-3">Source</th>
                      <th className="px-3 py-3">What we use it for</th>
                      <th className="px-3 py-3">Licence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {about.data.sources.map((s) => (
                      <tr key={s.name} className="border-t border-line align-top">
                        <td className="px-3 py-3 font-semibold">
                          {s.url ? (
                            <a href={s.url} target="_blank" rel="noopener noreferrer" className="underline underline-offset-2">
                              {s.name}
                            </a>
                          ) : (
                            s.name
                          )}
                        </td>
                        <td className="px-3 py-3 text-paper">{s.use}</td>
                        <td className="px-3 py-3 text-muted">{s.licence}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <SectionTitle>Known limits</SectionTitle>
            {about.data.limits.length === 0 ? (
              <Empty>No known limits listed.</Empty>
            ) : (
              <ul className="flex flex-col gap-1">
                {about.data.limits.map((text) => (
                  <li key={text} className="border-l-4 border-orange bg-surface px-4 py-3 text-sm">
                    {text}
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </Page>
    </>
  )
}
