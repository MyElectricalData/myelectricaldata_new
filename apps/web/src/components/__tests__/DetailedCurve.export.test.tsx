import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useConsumptionCalcs } from '@/pages/ConsumptionKwh/hooks/useConsumptionCalcs'
import { useProductionCalcs } from '@/pages/Production/hooks/useProductionCalcs'
import type { EnedisMeasure } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { DetailedCurve } from '../DetailedCurve'

vi.mock('@/hooks/useResponsiveDayCount', () => ({ useResponsiveDayCount: () => 7 }))
vi.mock('@/stores/notificationStore', () => ({ toast: { success: vi.fn() } }))
vi.mock('recharts', () => {
  const Nothing = () => null
  return {
    ResponsiveContainer: Nothing, LineChart: Nothing, Line: Nothing, XAxis: Nothing, YAxis: Nothing,
    CartesianGrid: Nothing, Tooltip: Nothing, Legend: Nothing, ReferenceArea: Nothing,
  }
})

const pdl = '99999999999991'
let client: QueryClient

type Props = { detailData: EnedisMeasure }
const common = {
  selectedPDL: pdl, isDarkMode: false, isLoadingDetail: false, detailDateRange: null, onWeekOffsetChange: vi.fn(),
}

function Consumption({ detailData }: Props) {
  const { detailByDayData } = useConsumptionCalcs({
    consumptionData: null, maxPowerData: null, detailData, selectedPDL: pdl,
    selectedPDLDetails: null, hcHpCalculationTrigger: 0, detailDateRange: null,
  })
  return <DetailedCurve {...common} cacheKeyPrefix="consumptionDetail" curveName="Consommation"
    detailByDayData={detailByDayData} detailWeekOffset={0} />
}

function Production({ detailData }: Props) {
  const { detailByDayData } = useProductionCalcs({ productionData: null, detailData })
  return <DetailedCurve {...common} cacheKeyPrefix="productionDetail" curveName="Production"
    detailByDayData={detailByDayData} detailWeekOffset={0} />
}

const pages = [
  { page: 'kWh', Curve: Consumption, prefix: 'consumptionDetail', grandeurMetier: 'CONS' },
  { page: 'Production', Curve: Production, prefix: 'productionDetail', grandeurMetier: 'PROD' },
] as const

type Point = { time: string; rawValue: number; datetime: string; apiDatetime: string }
type Export = { date: string; data: Point[]; totalEnergyKwh: number }
const writeText = vi.fn<(text: string) => Promise<void>>().mockResolvedValue(undefined)

const summer = { day: '2026-07-15', start: '2026-07-14T22:00Z', count: 48, offset: () => 2 }
const winter = { day: '2026-01-15', start: '2026-01-14T23:00Z', count: 48, offset: () => 1 }
const autumn = { day: '2026-10-25', start: '2026-10-24T22:00Z', count: 50, offset: (i: number) => i < 6 ? 2 : 1 }
const spring = { day: '2026-03-29', start: '2026-03-28T23:00Z', count: 46, offset: (i: number) => i < 4 ? 1 : 2 }
type Day = { day: string; start: string; count: number; offset: (index: number) => number }
type Format = 'naïf' | 'avec décalage' | 'UTC'

// On part des instants UTC et des décalages connus, indépendamment de l'horloge du navigateur.
function points({ start, count, offset }: Day, format: Format, extra = 0): Point[] {
  return Array.from({ length: count + extra }, (_, i) => {
    const instant = Date.parse(start) + i * 1_800_000
    const datetime = new Date(instant).toISOString()
    const local = new Date(instant + offset(i) * 3_600_000).toISOString().slice(0, 19)
    const apiDatetime = format === 'UTC' ? datetime : format === 'naïf' ? local : `${local}+0${offset(i)}:00`
    return { time: local.slice(11, 16), rawValue: 2000 - i, datetime, apiDatetime }
  })
}

beforeEach(() => {
  client = new QueryClient()
  vi.stubGlobal('navigator', { clipboard: { writeText } })
})

afterEach(() => {
  cleanup()
  client.clear()
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  vi.clearAllMocks()
})

describe.each(pages)('$page, export JSON', ({ Curve, prefix, grandeurMetier }) => {
  describe.each(['Europe/Paris', 'America/New_York'])('depuis %s', zone => {
    beforeEach(() => {
      vi.stubEnv('TZ', zone)
    })

    function copy(day: Day, format: Format): Export {
      // À New York, compléter le lot jusqu'à 02:00 le lendemain pour franchir le seuil de 40 points
      // même si Production découpe encore la journée dans le fuseau du navigateur.
      const extra = zone === 'America/New_York' && grandeurMetier === 'PROD' && format !== 'naïf' ? 4 : 0
      const readings = points(day, format, extra).map(p => ({ date: p.apiDatetime, value: p.rawValue }))
      const data = buildMeasure(readings, { grandeurMetier, unite: 'W', pas: 'PT30M' })
      client.setQueryData([prefix, pdl, 'lot'], { data })
      render(<QueryClientProvider client={client}><Curve detailData={data} /></QueryClientProvider>)
      fireEvent.click(screen.getByRole('button', { name: 'Export JSON' }))
      expect(writeText).toHaveBeenCalledTimes(1)
      return JSON.parse(writeText.mock.calls[0][0])
    }

    it.each([summer, winter].flatMap(day =>
      (['naïf', 'avec décalage', 'UTC'] as const).map(format => ({ ...day, format })),
    ))('$day, format $format, conserve minuit et les 48 instants de Paris', day => {
      const { date, data } = copy(day, day.format)
      const expected = points(day, day.format)
      expect(date).toBe(day.day)
      expect(data[0].datetime, 'Minuit à Paris').toBe(expected[0].datetime)
      expect(data).toMatchObject(expected)
    })

    it.each(['naïf', 'avec décalage'] as const)('le 25 octobre, format %s, distingue les deux passages de 02 h, dans l’ordre du temps', format => {
      const { date, data } = copy(autumn, format)
      const expected = points(autumn, format)
      expect(date).toBe(autumn.day)
      // Dans l'ordre de l'export : le second passage suit le premier, sans retour en arrière
      const instants = data.map(point => point.datetime)
      expect.soft(new Set(instants).size, 'Instants distincts').toBe(50)
      expect.soft(instants).toEqual(expected.map(point => point.datetime))
      // La valeur brute identifie le relevé reçu, même si les points ont été retriés par heure.
      for (const time of ['02:00', '02:30']) {
        const occurrences = data.filter(p => p.time === time).sort((a, b) => b.rawValue - a.rawValue)
        expect.soft(occurrences, time).toMatchObject(expected.filter(p => p.time === time))
      }
    })

    it('le 29 mars, passe de 01:30 à 03:00 en 30 minutes réelles', () => {
      const { date, data } = copy(spring, 'naïf')
      expect(date).toBe(spring.day)
      expect(data).toHaveLength(46)
      expect(data.slice(3, 5)).toMatchObject([
        { time: '01:30', datetime: '2026-03-29T00:30:00.000Z' },
        { time: '03:00', datetime: '2026-03-29T01:00:00.000Z' },
      ])
      expect(data).toMatchObject(points(spring, 'naïf'))
    })

    it('conserve les noms et l’ordre des champs', () => {
      const result = copy(winter, 'naïf')
      expect(Object.keys(result)).toEqual(['date', 'data', 'totalEnergyKwh'])
      expect(Object.keys(result.data[0])).toEqual([
        'time', 'power', 'energyWh', 'energyKwh', ...(grandeurMetier === 'CONS' ? ['durationMinutes'] : []),
        'rawValue', 'datetime', 'apiDatetime',
      ])
    })
  })
})
