import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { buildMeasure } from '@/utils/enedisMeasure'
import type { OffpeakRange } from '@/utils/offpeakHours'
import { DetailedCurve, type DetailedCurveProps } from '../DetailedCurve'

declare const process: { env: { TZ?: string } }
const chart = vi.hoisted(() => ({ areas: [] as Array<{ x1: string; x2: string }>, data: [] as Array<Record<string, unknown>> }))

vi.mock('recharts', () => {
  const Nothing = () => null
  return {
    ResponsiveContainer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
    LineChart: ({ children, data }: { children: ReactNode; data: Array<Record<string, unknown>> }) => {
      chart.areas = []
      chart.data = data
      return <div>{children}</div>
    },
    ReferenceArea: ({ x1, x2 }: { x1: string; x2: string }) => {
      chart.areas.push({ x1, x2 })
      return null
    },
    Line: Nothing,
    XAxis: Nothing,
    YAxis: Nothing,
    CartesianGrid: Nothing,
    Tooltip: Nothing,
    Legend: Nothing,
  }
})
vi.mock('@/hooks/useResponsiveDayCount', () => ({ useResponsiveDayCount: () => 7 }))

type OfferRanges = (day: string) => OffpeakRange[] | null
const saturday = '2026-03-07'
const thursday = '2026-03-05'
const night = [{ x1: '00:00', x2: '06:00' }, { x1: '22:00', x2: '23:30' }]
const legend = /zones? ombrées?.*heures? creuses?/i

function renderCurve(date: string, offerOffpeakRangesAt?: OfferRanges, offpeakHours?: string[] | Record<string, unknown>, utc = false) {
  // 1 kW constant, soit 0,5 kWh par demi-heure.
  const data = Array.from({ length: 48 }, (_, i) => {
    const time = `${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}`
    return { time, power: 1, energyKwh: 0.5, apiDatetime: utc ? new Date(`${date}T${time}:00+01:00`).toISOString() : `${date}T${time}:00` }
  })
  const props: DetailedCurveProps & { offerOffpeakRangesAt?: OfferRanges } = {
    cacheKeyPrefix: 'consumptionDetail',
    curveName: 'Consommation',
    detailByDayData: [{ date, data, totalEnergyKwh: 24 }],
    selectedPDL: '99999999999991',
    isDarkMode: false,
    isLoadingDetail: false,
    detailDateRange: { start: '2026-03-01', end: saturday },
    onWeekOffsetChange: vi.fn(),
    detailWeekOffset: 0,
    offpeakHours,
    offerOffpeakRangesAt,
  }
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DetailedCurve {...props} />
    </QueryClientProvider>,
  )
}

describe('DetailedCurve, heures creuses de l’offre', () => {
  beforeEach(() => {
    chart.areas = []
  })

  it.each([
    {
      label: 'samedi entièrement creux',
      date: saturday,
      ranges: [{ startHour: 0, startMin: 0, endHour: 24, endMin: 0 }],
      offpeakHours: undefined,
      areas: [{ x1: '00:00', x2: '23:30' }],
      hc: 24, hp: 0,
    },
    {
      label: 'jeudi avec les plages du compteur',
      date: thursday, ranges: null, offpeakHours: ['22:00-06:00'],
      areas: night, hc: 8, hp: 16,
    },
    {
      label: 'jeudi avec une plage différente du défaut',
      date: thursday, ranges: null, offpeakHours: ['01:00-05:00'],
      areas: [{ x1: '01:00', x2: '05:00' }], hc: 4, hp: 20,
    },
    {
      label: 'jeudi sans plage, repli sur 22h-6h',
      date: thursday, ranges: null, offpeakHours: undefined,
      areas: night, hc: 8, hp: 16,
    },
    {
      label: 'jeudi avec les deux plages d’hiver de FlexiWatt',
      date: thursday,
      ranges: [
        { startHour: 0, startMin: 0, endHour: 7, endMin: 0 },
        { startHour: 13, startMin: 0, endHour: 16, endMin: 0 },
      ],
      offpeakHours: ['22:00-06:00'],
      areas: [{ x1: '00:00', x2: '07:00' }, { x1: '13:00', x2: '16:00' }],
      hc: 10, hp: 14,
    },
  ])('$label', ({ date, ranges, offpeakHours, areas, hc, hp }) => {
    const offerRanges = vi.fn((day: string) => day.slice(0, 10) === date ? ranges : null)
    renderCurve(date, offerRanges, offpeakHours)

    expect.soft(offerRanges).toHaveBeenCalledWith(expect.stringMatching(new RegExp('^' + date)))
    expect.soft(chart.areas).toEqual(areas)
    const tab = screen.getByRole('button', { name: /24[.,]00\s*kWh/ })
    expect.soft(tab).toHaveTextContent(new RegExp(`HC\\s*${hc}[.,]00\\s*kWh`))
    expect.soft(tab).toHaveTextContent(new RegExp(`HP\\s*${hp}[.,]00\\s*kWh`))
    expect(screen.queryByText(legend)).toBeInTheDocument()
  })

  it('range un relevé horodaté en UTC au jour de Paris, pour la règle et pour le compteur', () => {
    // Le jeudi à 00h00 à Paris est encore mercredi en UTC : mercredi coché creux ne doit pas y déborder.
    const offerRanges = vi.fn(() => null)
    renderCurve(thursday, offerRanges, { ranges: [], full_offpeak_weekdays: [2] }, true)
    expect(new Set(offerRanges.mock.calls.flat())).toEqual(new Set([thursday]))
    expect(chart.areas).toHaveLength(0)
    expect(screen.getByRole('button', { name: /24[.,]00\s*kWh/ })).toHaveTextContent(/HC\s*0[.,]00\s*kWh/)
  })

  it('sans règle ni plage, masque les zones, la légende et la répartition', () => {
    renderCurve(thursday)
    expect(chart.areas).toHaveLength(0)
    expect(screen.queryByText(legend)).not.toBeInTheDocument()
    expect(screen.queryByText(/H[CP]\s*\d/)).not.toBeInTheDocument()
  })
})

// La page kWh passe des heures de Paris : la semaine et l'année d'avant doivent être lues à la même horloge.
describe('DetailedCurve, comparaison à l’heure de Paris', () => {
  const originalTZ = process.env.TZ
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-01-16T12:00:00Z'))
  })
  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    if (originalTZ === undefined) delete process.env.TZ
    else process.env.TZ = originalTZ
  })

  it.each([
    ['Europe/Paris', 'UTC'], ['America/New_York', 'UTC'], ['America/New_York', 'décalage'], ['Asia/Tokyo', 'sans fuseau'],
  ])('depuis %s, relevés en %s : les pics de 0h et de 14h se superposent', (zone, format) => {
    process.env.TZ = zone
    const time = (i: number) => `${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}`
    const kw = (i: number) => (i === 0 ? 5 : i === 28 ? 3 : 1)
    const horodatage = (day: string, i: number) => {
      const local = `${day}T${time(i)}:00`
      if (format === 'sans fuseau') return local
      return format === 'UTC' ? new Date(`${local}+01:00`).toISOString() : `${local}+01:00`
    }
    const slots = Array.from({ length: 48 }, (_, i) => i)
    const client = new QueryClient()
    client.setQueryData(['consumptionDetail', 'pdl', 'lot'], {
      data: buildMeasure(['2026-01-08', '2025-01-15'].flatMap(day => slots.map(i => ({ date: horodatage(day, i), value: kw(i) * 1000 }))),
        { grandeurMetier: 'CONS', unite: 'W', pas: 'PT30M' }),
    })
    render(
      <QueryClientProvider client={client}>
        <DetailedCurve
          cacheKeyPrefix="consumptionDetail" curveName="Consommation" selectedPDL="pdl" isDarkMode={false} isLoadingDetail={false}
          detailDateRange={null} onWeekOffsetChange={vi.fn()} detailWeekOffset={0} isParisTime
          detailByDayData={[{ date: '2026-01-15', totalEnergyKwh: 24, data: slots.map(i => ({ time: time(i), power: kw(i), energyKwh: kw(i) / 2 })) }]}
        />
      </QueryClientProvider>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Semaine -1' }))
    fireEvent.click(screen.getByRole('button', { name: 'Année -1' }))
    expect.soft(chart.data.map(p => p.powerWeekAgo)).toEqual(slots.map(kw))
    expect.soft(chart.data.map(p => p.powerYearAgo)).toEqual(slots.map(kw))
  })
})
