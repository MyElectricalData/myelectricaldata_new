import { describe, expect, it, vi } from 'vitest'
import { render } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { DetailedCurve } from '../DetailedCurve'
import { ZEN_FLEX_DEFAULT_OFFPEAK } from '@/utils/offpeakHours'

const chart = vi.hoisted(() => ({ areas: [] as Array<{ x1: string; x2: string }> }))
vi.mock('recharts', () => {
  const Nothing = () => null
  return {
    ResponsiveContainer: ({ children }: any) => <div>{children}</div>,
    LineChart: ({ children }: any) => { chart.areas = []; return <div>{children}</div> },
    ReferenceArea: ({ x1, x2 }: any) => { chart.areas.push({ x1, x2 }); return null },
    Line: Nothing, XAxis: Nothing, YAxis: Nothing, CartesianGrid: Nothing, Tooltip: Nothing, Legend: Nothing,
  }
})
vi.mock('@/hooks/useResponsiveDayCount', () => ({ useResponsiveDayCount: () => 7 }))
const times = Array.from({ length: 48 }, (_, i) => `${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}`)
describe('DetailedCurve : Zen Flex', () => {
  it('ombre 13h-18h et 20h-8h, y compris le week-end', () => {
    const day = { date: '2026-01-17', data: times.map(time => ({ time, power: 0.2, energyKwh: 0.1 })), totalEnergyKwh: 4.8 }
    render(<QueryClientProvider client={new QueryClient()}><DetailedCurve {...{
      cacheKeyPrefix: 'consumptionDetail', curveName: 'Consommation', detailByDayData: [day],
      selectedPDL: 'pdl', isDarkMode: false, isLoadingDetail: false,
      detailDateRange: { start: '2026-01-12', end: '2026-01-19' }, onWeekOffsetChange: () => {}, detailWeekOffset: 0,
      offpeakHours: ZEN_FLEX_DEFAULT_OFFPEAK, ignoreSeasons: true,
    }} /></QueryClientProvider>)
    expect(chart.areas).toEqual([
      { x1: '00:00', x2: '08:00' },
      { x1: '13:00', x2: '18:00' },
      { x1: '20:00', x2: '23:30' },
    ])
  })
})
