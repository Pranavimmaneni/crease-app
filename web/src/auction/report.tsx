// Report card for a finished auction: each team's gaps at the start against what it bought, what it paid against
// the price model's middle (P50), and its steals and overpays. Every number comes from the engine state. No grade
// and no model call: the user can check each figure against the buys.
import { useState } from 'react'
import type { Auction } from './engine'
import { Details, InfoTip } from '../ui'
import { PriceBands, bandRows } from './charts'
import { cr, gapName } from './reasons'
import { filledShare as share, resultText, teamReports, type TeamReport } from './result'

function UserLines({ me, ai }: { me: TeamReport; ai: TeamReport[] }) {
  const avg = (f: (r: TeamReport) => number) => ai.reduce((s, r) => s + f(r), 0) / (ai.length || 1)
  const open = me.gaps.filter((g) => !g.filled)
  const diff = me.value - me.spend
  const aiDiff = avg((r) => r.value - r.spend)
  return (
    <ul className="mt-2 space-y-1 text-[14px]">
      <li>
        You filled <b>{me.filled} of {me.roles}</b> gap role{me.roles === 1 ? '' : 's'}. The AI teams filled {Math.round(100 * avg(share))}% of
        theirs on average.
      </li>
      <li>
        You paid <b>{cr(me.spend)}</b> for players whose P50 prices add up to {cr(me.value)}:{' '}
        {diff >= 0 ? `${cr(diff)} under` : `${cr(-diff)} over`} the model's middle prices. AI average:{' '}
        {aiDiff >= 0 ? `${cr(aiDiff)} under` : `${cr(-aiDiff)} over`}.
      </li>
      <li>
        Steals (below P10): {me.steals}. Overpays (above P90): {me.overpays}.
      </li>
      <li>
        {open.length
          ? `Still open: ${open.map((g) => `${gapName(g.role)} (${g.got} of ${g.want} bought)`).join(', ')}.`
          : 'Every gap is filled.'}
      </li>
    </ul>
  )
}

/** W-63: "Copy my result" puts plain text on the clipboard. The same text shows in a box the user can select. */
function CopyResult({ a }: { a: Auction }) {
  const [state, setState] = useState<'idle' | 'copied' | 'select'>('idle')
  const [open, setOpen] = useState(false)
  const text = resultText(a)
  if (!text) return null
  const copy = async () => {
    setOpen(true)
    try {
      await navigator.clipboard.writeText(text)
      setState('copied')
    } catch {
      setState('select') // no clipboard access: the user selects the text in the box
    }
  }
  return (
    <div className="mt-3">
      <button
        type="button"
        onClick={copy}
        className="label border border-volt px-3 py-2 text-[11px] text-volt"
        data-testid="copy-result"
      >
        {state === 'copied' ? 'Copied' : 'Copy my result'}
      </button>
      {state === 'select' && <span className="ml-3 text-[12px] text-muted">Select the text below and copy it.</span>}
      {open && (
        <textarea
          readOnly
          value={text}
          rows={text.split('\n').length + 1}
          onFocus={(e) => e.currentTarget.select()}
          aria-label="My result as text"
          className="mt-2 block w-full resize-none bg-ink p-2 font-mono text-[12px] text-paper"
          data-testid="result-text"
        />
      )}
    </div>
  )
}

export function ReportCard({ a }: { a: Auction }) {
  const reports = teamReports(a).sort((x, y) => share(y) - share(x) || y.value - y.spend - (x.value - x.spend))
  const me = reports.find((r) => r.isUser)
  return (
    <section className="mt-6">
      <h2 className="display flex items-center text-[28px] uppercase">
        Report card
        <InfoTip label="Report card terms">
          Gaps: the roles each team had to fill when the auction opened. A role is filled when the team bought enough
          players for it, or as many as its open slots allowed. P50: the middle of each player's price band. Steal: a
          price below P10. Overpay: a price above P90.
        </InfoTip>
      </h2>
      {me && (
        <div className="mt-3 bg-surface p-4">
          <p className="label text-[11px] text-volt">You · {me.name}</p>
          <UserLines me={me} ai={reports.filter((r) => !r.isUser)} />
          <CopyResult a={a} />
        </div>
      )}
      <PriceBands rows={bandRows(a, me?.code ?? null, me ? 25 : 10)} title={me ? 'Your buys v price band' : 'Top 10 buys v price band'} />
      {me && (
        <Details summary="All teams · top 10 buys v price band">
          <PriceBands rows={bandRows(a, null, 10)} title="Top 10 buys v price band" />
        </Details>
      )}
      <div className="scroll-x mt-3">
        <table className="w-full min-w-[640px] text-left text-[13px]">
          <thead className="label text-[10px] text-muted">
            <tr>
              <th className="py-2 pr-3">Team</th>
              <th className="py-2 pr-3">Gaps filled</th>
              <th className="py-2 pr-3">Spent</th>
              <th className="py-2 pr-3">P50 of buys</th>
              <th className="py-2 pr-3">Steals</th>
              <th className="py-2 pr-3">Overpays</th>
              <th className="py-2 pr-3">Squad</th>
            </tr>
          </thead>
          <tbody>
            {reports.map((r) => (
              <tr key={r.code} className={`border-t border-line align-top ${r.isUser ? 'text-volt' : ''}`}>
                <td className="py-2 pr-3 font-bold">
                  {r.code}
                  {r.isUser ? ' (you)' : ''}
                </td>
                <td className="py-2 pr-3">
                  <b>
                    {r.filled} of {r.roles} role{r.roles === 1 ? '' : 's'}
                  </b>
                  <span className="block text-[11px] text-muted">
                    {r.gaps.map((g) => `${gapName(g.role)} ${g.got}/${g.want}`).join(' · ')}
                    {r.slots < r.gaps.reduce((s, g) => s + g.want, 0) ? ` · ${r.slots} slots` : ''}
                  </span>
                </td>
                <td className="py-2 pr-3">{cr(r.spend)}</td>
                <td className="py-2 pr-3">{cr(r.value)}</td>
                <td className="py-2 pr-3">{r.steals}</td>
                <td className="py-2 pr-3">{r.overpays}</td>
                <td className="py-2 pr-3">
                  {r.squad} ({r.overseas} overseas)
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
