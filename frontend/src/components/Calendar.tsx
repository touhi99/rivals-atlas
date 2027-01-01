import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import type { Day } from '@/lib/api'
import { calendarWeeks, dayColour, type CalendarDay } from '@/lib/calendar'
import { LOSS, WIN } from '@/lib/chart-style'
import { cn } from '@/lib/utils'

const month = (d: Date) => d.toLocaleDateString(undefined, { month: 'short' })
const busiest = (days: Day[]) => Math.max(1, ...days.map((d) => d.games))

function DayCell({ cell, day, max, className }: { cell: CalendarDay; day?: Day; max: number; className: string }) {
  if (cell.future) return <div className={cn('border border-border/50', className)} />
  const label = cell.date.toLocaleDateString(undefined, { weekday: 'short', day: '2-digit', month: 'short', year: 'numeric' })
  const text = day ? `${day.games} ${day.games === 1 ? 'game' : 'games'} · ${day.wins}W ${day.losses}L` : 'no games'
  return (
    <Tooltip>
      <TooltipTrigger aria-label={`${label}: ${text}`} className={cn('bg-muted/40 hover:ring-2 hover:ring-foreground/40', className)} style={day && { background: dayColour(day, max) }} />
      <TooltipContent>{label}: {text}</TooltipContent>
    </Tooltip>
  )
}

function Legend() {
  return (
    <div className="mt-3 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-muted-foreground">
      <span className="flex items-center gap-1"><i className="size-3 rounded-[3px]" style={{ background: WIN }} />more wins</span>
      <span className="flex items-center gap-1"><i className="size-3 rounded-[3px]" style={{ background: LOSS }} />more losses</span>
      <span className="flex items-center gap-1"><i className="size-3 rounded-[3px] bg-muted-foreground" />even</span>
      <span>stronger colour = more games</span>
    </div>
  )
}

export function WeekCalendar({ days, weeks }: { days: Day[]; weeks: number }) {
  const byDay = new Map(days.map((d) => [d.day, d]))
  const rows = calendarWeeks(weeks)
  const max = busiest(days)
  return (
    <div>
      <div className="grid grid-cols-[32px_repeat(7,1fr)] gap-1.5">
        <div />
        {rows[0].map(({ date, key }) => <div key={key} className="text-center text-xs text-muted-foreground">{date.toLocaleDateString(undefined, { weekday: 'narrow' })}</div>)}
        {rows.map((week, i) => {
          const first = week.find((c) => c.date.getDate() === 1) ?? (i === 0 ? week[0] : undefined)
          return (
            <div key={week[0].key} className="contents">
              <div className="self-center text-xs text-muted-foreground">{first && month(first.date)}</div>
              {week.map((cell) => <DayCell key={cell.key} cell={cell} day={byDay.get(cell.key)} max={max} className="h-7 w-full rounded-md" />)}
            </div>
          )
        })}
      </div>
      <Legend />
    </div>
  )
}

export function HistoryStrip({ days, weeks }: { days: Day[]; weeks: number }) {
  const byDay = new Map(days.map((d) => [d.day, d]))
  const max = busiest(days)
  return (
    <div className="overflow-x-auto">
      <div className="flex gap-1">
        <div className="flex flex-col gap-1 pr-1 pt-4 text-[10px] text-muted-foreground">{['Mon', '', 'Wed', '', 'Fri', '', 'Sun'].map((d, i) => <div key={i} className="h-4 leading-4">{d}</div>)}</div>
        {calendarWeeks(weeks).map((week) => (
          <div key={week[0].key} className="flex flex-col gap-1">
            <div className="h-3 text-[10px] leading-3 text-muted-foreground">{week[0].date.getDate() <= 7 ? month(week[0].date) : ''}</div>
            {week.map((cell) => <DayCell key={cell.key} cell={cell} day={byDay.get(cell.key)} max={max} className="size-4 rounded-[3px]" />)}
          </div>
        ))}
      </div>
      <Legend />
    </div>
  )
}
