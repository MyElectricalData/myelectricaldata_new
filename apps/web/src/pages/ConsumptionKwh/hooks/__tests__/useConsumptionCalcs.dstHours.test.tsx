import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { cleanup, renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { MeasureReading } from '@/types/api'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useConsumptionCalcs } from '../useConsumptionCalcs'

declare const process: { env: { TZ?: string } }
const original = useDatePreferencesStore.getState()
let originalTZ: string | undefined
beforeEach(() => {
  originalTZ = process.env.TZ
  process.env.TZ = 'Europe/Paris'
  useDatePreferencesStore.setState({ preset: 'calendar' })
})
afterEach(() => {
  cleanup()
  if (originalTZ === undefined) delete process.env.TZ
  else process.env.TZ = originalTZ
  useDatePreferencesStore.setState({ preset: original.preset })
})

function renderCalcs(...lots: MeasureReading[][]) {
  const client = new QueryClient()
  lots.forEach((readings, i) => {
    const data = buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })
    client.setQueryData(['consumptionDetail', 'pdl', `lot-${i}`], { data })
  })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useConsumptionCalcs({
    consumptionData: null, maxPowerData: null, detailData: null, selectedPDL: 'pdl',
    selectedPDLDetails: { offpeak_hours: { ranges: ['22:00-06:00'] } },
    hcHpCalculationTrigger: 0, detailDateRange: null,
  }), { wrapper })
  return {
    annuel: result.current.hcHpByYear[0],
    mensuel: result.current.monthlyHcHpByYear[0].months[0],
  }
}

// Un kWh par demi-heure du compteur français.
function dayReadings(day: string) {
  const hours = Array.from({ length: 24 }, (_, i) => i)
  if (day === '2026-10-25') hours.splice(2, 0, 2)
  if (day === '2026-03-29') hours.splice(2, 1)
  return hours.flatMap(hour => ['00', '30'].map(minute => ({
    date: `${day}T${String(hour).padStart(2, '0')}:${minute}:00`, value: 1000,
  })))
}

describe.each(['annuel', 'mensuel'] as const)('Calcul %s des kWh', calcul => {
  it.each([
    { day: '2026-10-25', totalKwh: 50, hcKwh: 18 },
    { day: '2026-03-29', totalKwh: 46, hcKwh: 14 },
  ])('$day à Paris : $hcKwh demi-heures creuses et 32 pleines', ({ day, totalKwh, hcKwh }) => {
    expect(renderCalcs(dayReadings(day))[calcul]).toMatchObject({ totalKwh, hcKwh, hpKwh: 32 })
  })

  it.each([1, 2])('à Paris, 1 + %i occurrences à 2 h : seul le lot le plus complet compte', count => {
    const reading = { date: '2026-10-25T02:00:00', value: 1000 }
    const period = renderCalcs([reading], Array(count).fill(reading))[calcul]
    expect(period.totalKwh).toBe(count)
  })

  it('depuis New York, le 8 mars conserve ses 48 demi-heures', () => {
    process.env.TZ = 'America/New_York'
    expect(renderCalcs(dayReadings('2026-03-08'))[calcul].totalKwh).toBe(48)
  })
})
