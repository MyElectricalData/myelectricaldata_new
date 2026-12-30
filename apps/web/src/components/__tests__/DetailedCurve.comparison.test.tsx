import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useConsumptionCalcs } from '@/pages/ConsumptionKwh/hooks/useConsumptionCalcs'
import { useProductionCalcs } from '@/pages/Production/hooks/useProductionCalcs'
import type { EnedisMeasure } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { DetailedCurve } from '../DetailedCurve'

vi.mock('@/hooks/useResponsiveDayCount', () => ({ useResponsiveDayCount: () => 7 }))
const notify = vi.hoisted(() => ({ success: vi.fn() }))
vi.mock('@/stores/notificationStore', () => ({ toast: notify }))

type Point = { power: number; powerWeekAgo?: number; powerYearAgo?: number }
const chart = vi.hoisted(() => ({ data: [] as Point[] }))
vi.mock('recharts', () => {
  const Nothing = () => null
  return {
    ResponsiveContainer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
    LineChart: ({ data }: { data: Point[] }) => {
      chart.data = data
      return null
    },
    Line: Nothing, XAxis: Nothing, YAxis: Nothing, CartesianGrid: Nothing,
    Tooltip: Nothing, Legend: Nothing, ReferenceArea: Nothing,
  }
})

const pdl = '99999999999991'
let client: QueryClient

type Props = { detailData: EnedisMeasure; offset?: number }
const common = {
  selectedPDL: pdl, isDarkMode: false, isLoadingDetail: false, detailDateRange: null, onWeekOffsetChange: vi.fn(),
}

function Consumption({ detailData, offset = 0 }: Props) {
  const { detailByDayData } = useConsumptionCalcs({
    consumptionData: null, maxPowerData: null, detailData, selectedPDL: pdl,
    selectedPDLDetails: null, hcHpCalculationTrigger: 0, detailDateRange: null,
  })
  return <DetailedCurve {...common} cacheKeyPrefix="consumptionDetail" curveName="Consommation"
    detailByDayData={detailByDayData} detailWeekOffset={offset} />
}

function Production({ detailData, offset = 0 }: Props) {
  const { detailByDayData } = useProductionCalcs({ productionData: null, detailData })
  return <DetailedCurve {...common} cacheKeyPrefix="productionDetail" curveName="Production"
    detailByDayData={detailByDayData} detailWeekOffset={offset} />
}

const pages = [
  { page: 'kWh', Curve: Consumption, prefix: 'consumptionDetail', grandeurMetier: 'CONS' },
  { page: 'Production', Curve: Production, prefix: 'productionDetail', grandeurMetier: 'PROD' },
] as const

const december = [2025, 2026].flatMap(year => Array.from({ length: 14 }, (_, i) => `${year}-12-${16 + i}`))
// Une puissance distincte par date permet d'identifier le jour sur les 48 points.
const kw = (date: string) => (Number(date.slice(0, 4)) - 2025) * 31 + Number(date.slice(-2))
const readings = (date: string) => Array.from({ length: 48 }, (_, i) => ({
  date: `${date}T${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}:00`,
  value: kw(date) * 1000,
}))

const button = (name: string | RegExp) => screen.getByRole('button', { name })
const select = (day: number) => fireEvent.click(button(new RegExp(`${day} déc.*kWh`)))
const week = () => button('Semaine -1')
const year = () => button('Année -1')
const message = (pattern: RegExp) => screen.queryByText((_, node) =>
  !!node && pattern.test(node.textContent ?? '') && !Array.from(node.children).some(child => pattern.test(child.textContent ?? '')),
)

function expectNotice(pattern: RegExp) {
  const notice = message(pattern)
  expect(notice, `Avis absent pour ${pattern}`).not.toBeNull()
  expect(notice).toBeVisible()
}

function expectDay(key: keyof Point, date: string) {
  expect(chart.data).toHaveLength(48)
  expect.soft([...new Set(chart.data.map(point => point[key]))], `${key} du ${date}`).toEqual([kw(date)])
}

beforeEach(() => {
  vi.stubEnv('TZ', 'Europe/Paris')
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-30T12:00:00Z'))
  client = new QueryClient()
})

afterEach(() => {
  cleanup()
  client.clear()
  chart.data = []
  vi.useRealTimers()
  vi.unstubAllEnvs()
  vi.clearAllMocks()
})

describe.each(pages)('$page, comparaisons du jour affiché', ({ Curve, prefix, grandeurMetier }) => {
  function open(days = december, offset = 0) {
    const data = buildMeasure(days.flatMap(readings), { grandeurMetier, unite: 'W', pas: 'PT30M' })
    client.setQueryData([prefix, pdl, 'lot'], { data })
    render(<QueryClientProvider client={client}><Curve detailData={data} offset={offset} /></QueryClientProvider>)
  }

  it.each([
    { cas: 'série complète', day: 26, previous: 19, missing: '', offset: 0 },
    { cas: '26 absent', day: 24, previous: 17, missing: '2026-12-26', offset: 0 },
    { cas: 'veille absente', day: 28, previous: 21, missing: '2026-12-29', offset: 0 },
    { cas: 'décalage d’une semaine', day: 29, previous: 22, missing: '', offset: 1 },
  ])('$cas, le $day décembre est comparé au $previous et au même jour un an avant', ({ day, previous, missing, offset }) => {
    open(december.filter(date => date !== missing), offset)
    if (day < 28) select(day)
    expect(button(new RegExp(`${day} décembre 2026`))).toBeVisible()
    fireEvent.click(week())
    fireEvent.click(year())
    expectDay('power', `2026-12-${day}`)
    expectDay('powerWeekAgo', `2026-12-${previous}`)
    expectDay('powerYearAgo', `2025-12-${day}`)
    expect(message(/(?:Semaine|Année) -1\s*:/)).toBeNull()
  })

  it('signale le 22 décembre manquant et conserve la comparaison annuelle', () => {
    open(december.filter(date => date !== '2026-12-22'))
    expect(week()).toBeDisabled()
    expect(year()).toBeEnabled()
    fireEvent.click(year())
    expectDay('powerYearAgo', '2025-12-29')
    expect(message(/Année -1\s*:/)).toBeNull()
    expectNotice(/Semaine -1\s*:.*22\/12\/2026/)
  })

  it('retire la courbe hebdomadaire en passant au 28, dont le 21 manque', () => {
    open(december.filter(date => date !== '2026-12-21'))
    fireEvent.click(week())
    expectDay('powerWeekAgo', '2026-12-22')
    expect(message(/(?:Semaine|Année) -1\s*:/)).toBeNull()
    select(28)
    expectDay('power', '2026-12-28')
    expect(week()).toBeDisabled()
    expect(chart.data.every(point => point.powerWeekAgo == null)).toBe(true)
    expectNotice(/Semaine -1\s*:.*21\/12\/2026/)
  })

  it('garde la comparaison quand la courbe se vide un instant, le temps d un rechargement', () => {
    const measure = (days: string[]) => buildMeasure(days.flatMap(readings), { grandeurMetier, unite: 'W', pas: 'PT30M' })
    const tree = (days: string[]) => <QueryClientProvider client={client}><Curve detailData={measure(days)} /></QueryClientProvider>
    client.setQueryData([prefix, pdl, 'lot'], { data: measure(december) })
    const { rerender } = render(tree(december))
    fireEvent.click(week())
    rerender(tree([]))
    expect(screen.queryByRole('button', { name: 'Semaine -1' })).toBeNull()
    rerender(tree(december))
    expectDay('powerWeekAgo', '2026-12-22')
  })

  it('le 29 février, explique que le 29/02/2027 n’existe pas et ne compare pas au 1er mars', () => {
    vi.setSystemTime(new Date('2028-03-01T12:00:00Z'))
    open(['2027-02-28', '2027-03-01', '2028-02-22', '2028-02-29'])
    expectDay('power', '2028-02-29')
    expect.soft(year()).toBeDisabled()
    fireEvent.click(year())
    expect.soft(chart.data.every(point => point.powerYearAgo == null), 'Aucune courbe annuelle').toBe(true)
    expectNotice(/Année -1\s*:.*29\/02\/2027.*n.existe pas/i)
  })

  it('sans le 26, le calendrier surligne uniquement le 24 sélectionné', () => {
    open(december.filter(date => date !== '2026-12-26'))
    select(24)
    fireEvent.click(button(/24 décembre 2026/))
    const cells = screen.getAllByRole('button', { name: /^\d{1,2}$/ })
    expect(cells.filter(cell => cell.classList.contains('bg-primary-600')).map(cell => cell.textContent)).toEqual(['24'])
  })

  // Les cases sont construites à minuit UTC : relues dans le fuseau du navigateur, elles désignaient la veille
  describe.each(['Europe/Paris', 'America/New_York', 'Pacific/Auckland'])('calendrier, navigateur à %s', zone => {
    beforeEach(() => vi.stubEnv('TZ', zone))

    const cells = () => screen.getAllByRole('button', { name: /^\d{1,2}$/ })
    const cell = (day: number) => button(new RegExp(`^${day}$`))

    it('sans le 26, seuls les jours qui ont une courbe sont sélectionnables', () => {
      open(december.filter(date => date !== '2026-12-26'))
      fireEvent.click(button(/29 décembre 2026/))
      expect(cells().filter(item => !item.hasAttribute('disabled')).map(item => item.textContent))
        .toEqual(['16', '17', '18', '19', '20', '21', '22', '23', '24', '25', '27', '28', '29'])
    })

    it('un clic sélectionne le jour de la case et l’annonce à la même date', () => {
      open(december.filter(date => date !== '2026-12-26'))
      fireEvent.click(button(/29 décembre 2026/))
      fireEvent.click(cell(27))
      expectDay('power', '2026-12-27')
      expect(notify.success).toHaveBeenLastCalledWith('Date sélectionnée : 27/12/2026')
    })

    it('un clic sur un jour en cache mais pas encore affiché demande ce jour-là', () => {
      const measure = (days: string[]) => buildMeasure(days.flatMap(readings), { grandeurMetier, unite: 'W', pas: 'PT30M' })
      client.setQueryData([prefix, pdl, 'lot'], { data: measure(december) })
      render(<QueryClientProvider client={client}><Curve detailData={measure(december.slice(-7))} /></QueryClientProvider>)
      fireEvent.click(button(/29 décembre 2026/))
      fireEvent.click(cell(18))
      expect(notify.success).toHaveBeenLastCalledWith('Chargement de 18/12/2026...')
      expect(common.onWeekOffsetChange).toHaveBeenLastCalledWith(1)
    })
  })
})
