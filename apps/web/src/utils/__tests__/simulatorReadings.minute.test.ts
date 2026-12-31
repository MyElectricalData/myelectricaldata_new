import { expect, it } from 'vitest'
import { buildMeasure } from '../enedisMeasure'
import { consumptionPointsFromMeasures } from '../simulatorReadings'

const options = { grandeurMetier: 'CONS', unite: 'W' } as const

it('conserve la minute et le pas propre à chaque relevé', () => {
  const mesure = buildMeasure([
    { date: '2026-03-16T05:30:00', value: 1200, interval_length: 'PT30M' },
    { date: '2026-03-16T06:00:00', value: 1500, interval_length: 'PT60M' },
    { date: '2026-03-16 07:50:00', value: 1800, interval_length: 'PT10M' },
  ], options)
  expect(consumptionPointsFromMeasures([mesure])).toMatchObject([
    { minute: 30, durationMinutes: 30 },
    { minute: 0, durationMinutes: 60 },
    { minute: 50, durationMinutes: 10 },
  ])
})

it('reprend le pas de la mesure quand le relevé ne le précise pas', () => {
  const mesure = buildMeasure([{ date: '2026-03-16T23:59:00', value: 1200 }], { ...options, pas: 'PT60M' })
  expect(consumptionPointsFromMeasures([mesure])).toMatchObject([{ minute: 59, durationMinutes: 60 }])
})

it('retient 30 minutes par défaut sans aucun pas', () => {
  const mesure = buildMeasure([{ date: '2026-03-16T12:32:00', value: 1200 }], options)
  expect(consumptionPointsFromMeasures([mesure])).toMatchObject([{ minute: 32, durationMinutes: 30 }])
})
