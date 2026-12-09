// About: what Crease is, where the data comes from, its licences and its known limits (PRD v2 section 6).
// Source names and limits come from the API: React renders them as plain text, never HTML.
// Spotlight look (spec v2 section 6): text cards in one column, max line length 70 characters.
import { useApi } from '../lib/api'
import type { AboutResponse } from '../lib/types_ops'
import { Empty, ErrorBox, Loading, Page, SectionTitle, Tag } from '../components/ui'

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
    <Page className="py-4 pb-12 lg:py-8">
      <div className="mx-auto max-w-[880px]">
        <section className="card card-pad">
          <Tag tone="soft">About</Tag>
          <h1 className="display mt-3 text-[34px] uppercase lg:text-[52px]">Crease</h1>
          <p className="mt-3 max-w-[70ch] text-[16px] leading-relaxed">
            Crease gives ball-by-ball stats for men's T20 cricket. Ask a question in plain English, or look up a player,
            a matchup or a ground.
          </p>
        </section>

        <SectionTitle>9 competitions</SectionTitle>
        <ul className="flex flex-wrap gap-2" aria-label="Competitions">
          {COMPETITIONS.map((c) => (
            <li key={c} className="inline-flex min-h-9 items-center rounded-full bg-soft px-3.5 text-[13px] font-bold">
              {c}
            </li>
          ))}
        </ul>

        <SectionTitle>How answers are checked</SectionTitle>
        <ul className="card card-pad flex flex-col gap-3">
          {CHECKS.map((text) => (
            <li key={text} className="max-w-[70ch] border-l-4 border-blue pl-3 text-[15px] leading-relaxed">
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
              <div className="card scroll-x">
                <table className="w-full min-w-[640px] text-left text-[14px]">
                  <thead className="label border-b border-line text-[11px] text-muted">
                    <tr>
                      <th className="px-4 py-3">Source</th>
                      <th className="px-4 py-3">What we use it for</th>
                      <th className="px-4 py-3">Licence</th>
                    </tr>
                  </thead>
                  <tbody>
                    {about.data.sources.map((s) => (
                      <tr key={s.name} className="border-t border-line align-top first:border-t-0">
                        <td className="px-4 py-3 font-semibold">
                          {s.url ? (
                            <a href={s.url} target="_blank" rel="noopener noreferrer" className="text-accent-text underline underline-offset-2">
                              {s.name}
                            </a>
                          ) : (
                            s.name
                          )}
                        </td>
                        <td className="px-4 py-3 text-fg">{s.use}</td>
                        <td className="px-4 py-3 text-muted">{s.licence}</td>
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
              <ul className="card card-pad flex flex-col gap-3">
                {about.data.limits.map((text) => (
                  <li key={text} className="max-w-[70ch] border-l-4 border-warn pl-3 text-[15px] leading-relaxed">
                    {text}
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </Page>
  )
}
