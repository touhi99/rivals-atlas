import { Sparkles } from 'lucide-react'
import { Link } from 'react-router-dom'
import { Area, AreaChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip as ReTooltip, XAxis, YAxis } from 'recharts'
import { HeroFace, Panel, RangeRow, RoleChip, Spinner, StatTile } from '@/components/bits'
import Layout from '@/components/Layout'
import { Badge } from '@/components/ui/badge'
import { useApi, type ImpactData } from '@/lib/api'
import { AXIS, TIP, timeAxis } from '@/lib/chart-style'
import { pct, useFilters } from '@/lib/filters'
import { cn } from '@/lib/utils'

const shortDate = (t: number) => new Date(t * 1000).toLocaleDateString(undefined, { day: '2-digit', month: 'short' })

function mmrVerdict(asym: number | null | undefined): string {
  if (asym == null) return 'Ranked SR data only'
  if (asym >= 5) return 'Matchmaker rates this account well above its badge'
  if (asym >= 1.5) return 'Matchmaker rates this account slightly above its badge'
  if (asym <= -3) return 'SR losses exceed gains — tough climb'
  return 'SR gains and losses are balanced'
}

function heroTag(score: number | null, wr: number): { label: string; tone: string } | null {
  if (score == null) return null
  if (score >= 54 && wr >= 0.54) return { label: 'carrying', tone: 'text-emerald-400 border-emerald-500/30' }
  if (score >= 54 && wr < 0.48) return { label: 'unlucky WR', tone: 'text-sky-400 border-sky-500/30' }
  if (score < 47 && wr >= 0.54) return { label: 'quiet wins', tone: 'text-amber-400 border-amber-500/30' }
  if (score < 47 && wr < 0.46) return { label: 'struggling', tone: 'text-orange-400 border-orange-500/30' }
  return null
}

export default function ImpactPage() {
  const { query } = useFilters()
  const { data: d, error, loading } = useApi<ImpactData>('impact', query)
  const ov = d?.overall
  const mmr = d?.mmr

  const recentDelta = ov?.score != null && ov?.recent_score != null ? ov.recent_score - ov.score : null
  const topBand = d?.bands.find((b) => b.label.startsWith('Carry'))
  const lowBand = d?.bands.find((b) => b.label.startsWith('Below'))
  const regularHeroes = (d?.by_hero ?? []).filter((h) => h.games >= 5)

  return (
    <Layout title="Impact">
      {error && <p className="text-sm text-destructive">Could not load: {error}</p>}
      {!d && !error && <Spinner />}
      {d && !ov && (
        <Panel title="No matches yet" hint="Try widening the season, mode, or hero filter.">
          <p className="text-sm text-muted-foreground">Impact needs full 12-player lobby data from matches over 1 minute.</p>
        </Panel>
      )}
      {d && ov && (
        <div className={cn('flex flex-col gap-6', loading && 'opacity-60 transition-opacity')}>
          <div className="grid gap-4 @xl/main:grid-cols-3">
            <StatTile
              label="Impact score"
              value={ov.score != null ? ov.score.toFixed(1) : '–'}
              tone={ov.score != null ? (ov.score >= 52 ? 'up' : ov.score < 48 ? 'down' : undefined) : undefined}
              trend={
                recentDelta != null
                  ? {
                      text: `${recentDelta >= 0 ? '+' : ''}${recentDelta.toFixed(1)} recent`,
                      dir: recentDelta >= 1.5 ? 'up' : recentDelta <= -1.5 ? 'down' : 'flat',
                    }
                  : undefined
              }
              note={`Wins ${ov.win_score ?? '–'} · Losses ${ov.loss_score ?? '–'}`}
              sub={`50 = lobby & role average across ${d.games} games`}
            />
            <StatTile
              label="Hidden MMR signal"
              value={mmr?.sr_asymmetry != null ? `${mmr.sr_asymmetry >= 0 ? '+' : ''}${mmr.sr_asymmetry.toFixed(1)} SR` : '–'}
              tone={mmr?.sr_asymmetry != null ? (mmr.sr_asymmetry >= 1.5 ? 'up' : mmr.sr_asymmetry <= -1.5 ? 'down' : undefined) : undefined}
              note={mmrVerdict(mmr?.sr_asymmetry)}
              sub={
                mmr?.avg_win_sr != null && mmr?.avg_loss_sr != null
                  ? `Avg win +${mmr.avg_win_sr} · avg loss ${mmr.avg_loss_sr} (${mmr.sr_games} SR games)`
                  : 'Switch to Ranked to measure SR asymmetry'
              }
            />
            <StatTile
              label="Carry vs. quiet games"
              value={`${ov.carry_loss_pct}% carry losses`}
              note={`${ov.carry_losses} losses at 62+ impact · ${ov.quiet_wins} quiet wins`}
              sub={`${ov.kp ?? 0}% kill participation · ${ov.d10} deaths/10m`}
            />
          </div>

          <div className="grid gap-6 xl:grid-cols-[1.4fr_1fr]">
            <Panel title="Impact over time" hint="rolling 10-game average · dashed line is lobby average (50)">
              {d.trend.length > 1 ? (
                <div className="h-[260px]">
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={d.trend} margin={{ top: 8, right: 12, bottom: 0, left: -12 }}>
                      <defs>
                        <linearGradient id="impactfill" x1="0" y1="0" x2="0" y2="1">
                          <stop offset="0%" stopColor="var(--primary)" stopOpacity={0.4} />
                          <stop offset="100%" stopColor="var(--primary)" stopOpacity={0} />
                        </linearGradient>
                      </defs>
                      <CartesianGrid stroke="var(--border)" strokeOpacity={0.35} vertical={false} />
                      <XAxis dataKey="t" type="number" scale="time" domain={['dataMin', 'dataMax']} {...timeAxis(d.trend[0].t, d.trend[d.trend.length - 1].t)} tick={AXIS} stroke="var(--border)" />
                      <YAxis domain={[30, 75]} ticks={[35, 50, 65]} tick={AXIS} stroke="var(--border)" />
                      <ReferenceLine y={50} stroke="var(--muted-foreground)" strokeDasharray="4 4" strokeOpacity={0.5} />
                      <ReTooltip
                        contentStyle={TIP}
                        labelFormatter={(l) => shortDate(Number(l))}
                        formatter={(v, _n, item) => {
                          const p = item.payload as ImpactData['trend'][number]
                          return [`${v} rolling (${p.match} as ${p.hero}, ${p.result})`, 'Impact']
                        }}
                      />
                      <Area dataKey="score" type="monotone" stroke="var(--primary)" strokeWidth={2} fill="url(#impactfill)" dot={false} activeDot={{ r: 4 }} isAnimationActive={false} />
                    </AreaChart>
                  </ResponsiveContainer>
                </div>
              ) : (
                <p className="text-sm text-muted-foreground">A few more matches are needed to show the impact trend.</p>
              )}
            </Panel>

            <Panel
              title="Does impact win games?"
              hint="win rate in each impact band · line marks 50%"
              action={
                topBand?.enough && lowBand?.enough && topBand.rate != null && lowBand.rate != null ? (
                  <span className="inline-flex items-center gap-1 rounded-full bg-primary/15 px-2.5 py-0.5 text-xs font-medium text-primary">
                    <Sparkles className="size-3" />+{Math.round((topBand.rate - lowBand.rate) * 100)} pts swing
                  </span>
                ) : undefined
              }
            >
              <div className="flex flex-col gap-1">
                {d.bands.map((b) => (
                  <RangeRow key={b.label} label={b.label} s={b} domain={[0.1, 0.9]} labelWidth={128} />
                ))}
              </div>
              {topBand?.rate != null && lowBand?.rate != null && (
                <p className="mt-4 text-xs text-muted-foreground">
                  At carry level (60+), win rate is <b className="text-foreground">{pct(topBand.rate)}</b> ({topBand.games} games),
                  compared to <b className="text-foreground">{pct(lowBand.rate)}</b> when below average ({lowBand.games} games).
                </p>
              )}
            </Panel>
          </div>

          {regularHeroes.length > 0 && (
            <Panel title="Carry heroes" hint="heroes with 5+ games · compares lobby impact against actual win rate">
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {regularHeroes.slice(0, 9).map((h) => {
                  const wr = h.games ? h.wins / h.games : 0
                  const tag = heroTag(h.score, wr)
                  return (
                    <Link
                      key={h.hero_id}
                      to={{ pathname: `/heroes/${h.hero_id}`, search: query }}
                      className="flex items-center justify-between gap-3 rounded-xl border border-border/60 bg-background/40 p-3 transition hover:border-primary/50"
                    >
                      <div className="flex min-w-0 items-center gap-3">
                        <HeroFace hero={h.hero_info} size={36} />
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <span className="truncate text-sm font-medium">{h.hero}</span>
                            {tag && <Badge variant="outline" className={cn('text-[10px]', tag.tone)}>{tag.label}</Badge>}
                          </div>
                          <div className="mt-0.5 flex items-center gap-2 text-xs text-muted-foreground">
                            <RoleChip role={h.role} />
                            <span>{h.games}g · {Math.round(wr * 100)}% WR</span>
                          </div>
                        </div>
                      </div>
                      <div className="text-right tabular-nums">
                        <div className={cn('text-lg font-semibold', (h.score ?? 50) >= 53 ? 'text-emerald-400' : (h.score ?? 50) < 47 ? 'text-orange-400' : '')}>
                          {h.score?.toFixed(1) ?? '–'}
                        </div>
                        <div className="text-[11px] text-muted-foreground">{h.d10} d/10m</div>
                      </div>
                    </Link>
                  )
                })}
              </div>
            </Panel>
          )}
        </div>
      )}
    </Layout>
  )
}
