import type { Day } from '@/lib/api'
import { LOSS, WIN } from '@/lib/chart-style'

export type CalendarDay = { date: Date; key: string; future: boolean }

const dayKey = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

export function calendarWeeks(count: number): CalendarDay[][] {
  const now = new Date()
  const monday = now.getDate() - ((now.getDay() + 6) % 7) - 7 * (count - 1)
  return Array.from({ length: count }, (_, w) =>
    Array.from({ length: 7 }, (_, d) => {
      const date = new Date(now.getFullYear(), now.getMonth(), monday + w * 7 + d)
      return { date, key: dayKey(date), future: date > now }
    }))
}

export function dayColour(day: Day, max: number): string {
  const base = day.wins > day.losses ? WIN : day.wins < day.losses ? LOSS : 'var(--muted-foreground)'
  return `color-mix(in srgb, ${base} ${20 + (day.games / max) * 65}%, transparent)`
}
