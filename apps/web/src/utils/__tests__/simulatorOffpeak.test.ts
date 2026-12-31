import { expect, it } from 'vitest'
import { meterOffpeakShare } from '../simulatorOffpeak'

const point = (hour: number) => ({
  date: `2026-01-14T${String(hour).padStart(2, '0')}:00:00`, dateOnly: '2026-01-14', hour, minute: 0, durationMinutes: 30, value: 1000,
})

it('ne lit pas comme une plage la valeur Enedis gardée dans la marque de saisie', () => {
  const part = meterOffpeakShare({
    ranges: ['22:00-06:00'],
    manual: { offpeak_hours: { since: '2026-12-29', enedis: ['13:00-15:00'] } },
  })
  expect([23, 5, 13, 14].map(hour => part(point(hour)))).toEqual([1, 1, 0, 0])
})
