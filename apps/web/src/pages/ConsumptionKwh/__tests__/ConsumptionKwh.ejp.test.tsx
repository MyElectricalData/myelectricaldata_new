import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import { DetailedCurve } from '@/components/DetailedCurve'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import { HcHpDistribution } from '../components/HcHpDistribution'
import { MonthlyHcHp } from '../components/MonthlyHcHp'
import { useConsumptionCalcs } from '../hooks/useConsumptionCalcs'
import { useKwhOffpeak } from '../hooks/useKwhOffpeak'

vi.mock('@/hooks/useResponsiveDayCount', () => ({ useResponsiveDayCount: () => 7 }))
vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

const PDL = '99999999999991'
const TS = '2026-07-20T12:00:00Z'
const halfHours = Array.from({ length: 48 }, (_, i) => `${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}`)
// 1 kWh par heure. Pointe le 15/01, 17/01 absent du calendrier (le 18 dépend de lui de 0 h à 1 h)
const days = ['2026-01-14', '2026-01-15', '2026-01-16', '2026-01-17', '2026-01-18', '2026-07-10']
const calendar = [
  { date: '2026-01-13', is_peak: false }, { date: '2026-01-14', is_peak: false }, { date: '2026-01-15', is_peak: true },
  { date: '2026-01-16', is_peak: false }, { date: '2026-01-18', is_peak: false },
]
const releves = days.flatMap(day => halfHours.map(time => ({ date: `${day}T${time}:00`, value: 500 })))
const unknownDays = { count: 2, firstDay: '2026-01-17', lastDay: '2026-01-18' }
// PDL sans aucune heure creuse, comme en remonte Enedis pour l'EJP ; l'autre a des plages qui ne doivent pas servir
const sansPlage = { pricing_option: 'EJP', offpeak_hours: null }
const avecPlages = { pricing_option: 'EJP', offpeak_hours: { ranges: ['22:00-06:00'] } }

function renderPage(details: { pricing_option: string; offpeak_hours: unknown }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['consumptionDetail', PDL], {
    success: true, data: buildMeasure(releves, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' }),
  })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  return renderHook(() => {
    const { selectedOffer, ejpCalendar } = useKwhOffpeak(details as never)
    const calcs = useConsumptionCalcs({
      consumptionData: null, maxPowerData: null, detailData: null, selectedPDL: PDL, selectedPDLDetails: details,
      selectedOffer, ejpCalendar, hcHpCalculationTrigger: 1, detailDateRange: null,
    } as never)
    return { ejpCalendar, ...calcs }
  }, { wrapper }).result
}

const preset = useDatePreferencesStore.getState().preset
beforeEach(() => {
  useDatePreferencesStore.setState({ preset: 'calendar' })
  vi.mocked(apiClient.get).mockReset().mockImplementation(async path => {
    if (path === 'ejp/days') return { success: true, data: calendar, timestamp: TS }
    return { success: true, data: [], timestamp: TS }
  })
})
afterEach(() => {
  cleanup()
  useDatePreferencesStore.setState({ preset })
})

describe('page kWh d’un PDL en EJP (issue #299)', () => {
  it.each([['sans plage', sansPlage], ['avec des plages', avecPlages]])('répartit selon le calendrier, compteur %s', async (_label, details) => {
    const result = renderPage(details)
    await waitFor(() => expect(result.current.hcHpByYear).toHaveLength(1))

    const year = result.current.hcHpByYear[0]
    // 14/01 : 24 ; 15/01 : 7 et 17 de pointe ; 16/01 : 23 et 1 de pointe (0 h-1 h) ; juillet : 24
    expect(year.hcKwh).toBeCloseTo(78, 6)
    expect(year.hpKwh).toBeCloseTo(18, 6)
    expect(year.totalKwh).toBeCloseTo(96, 6)
    expect(year.unknownDays).toEqual(unknownDays)

    const monthly = result.current.monthlyHcHpByYear[0]
    const sum = (key: 'hcKwh' | 'hpKwh') => monthly.months.reduce((total: number, month: Record<typeof key, number>) => total + month[key], 0)
    expect(sum('hcKwh')).toBeCloseTo(78, 6)
    expect(sum('hpKwh')).toBeCloseTo(18, 6)
    expect(monthly.unknownDays).toEqual(unknownDays)
  })

  it('ne répartit ni ne signale rien avant l’arrivée du calendrier', () => {
    vi.mocked(apiClient.get).mockImplementation(() => new Promise(() => {}))
    const result = renderPage(avecPlages)
    expect(result.current.ejpCalendar).toBeNull()
    expect(result.current.hcHpByYear).toEqual([])
  })

  it('signale tous les jours d’hiver quand le calendrier est en échec', async () => {
    vi.mocked(apiClient.get).mockRejectedValue(new Error('panne'))
    const result = renderPage(sansPlage)
    await waitFor(() => expect(result.current.hcHpByYear).toHaveLength(1))
    expect(result.current.hcHpByYear[0]).toMatchObject({ hcKwh: 24, hpKwh: 0 })
    expect(result.current.hcHpByYear[0].unknownDays?.count).toBe(5)
  })

  it('n’appelle pas le calendrier pour un autre PDL', () => {
    const result = renderPage({ pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'] } })
    expect(result.current.ejpCalendar).toBeUndefined()
    expect(apiClient.get).not.toHaveBeenCalledWith('ejp/days')
  })

  it('affiche et exporte heures normales et de pointe, jours inconnus signalés', async () => {
    const writeText = vi.fn()
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    const result = renderPage(sansPlage)
    await waitFor(() => expect(result.current.hcHpByYear).toHaveLength(1))

    const annual = render(<HcHpDistribution hcHpByYear={result.current.hcHpByYear} selectedPDLDetails={sansPlage} selectedOffer={null} />)
    expect(annual.container.textContent).toContain('Heures normales')
    expect(annual.container.textContent).toContain('Heures de pointe')
    expect(annual.container.textContent).toContain('2 jours entre le 17/01/2026 et le 18/01/2026 sont absents du calendrier EJP')
    expect(annual.container.textContent).not.toMatch(/Creuses|Pleines|HC|HP/)
    fireEvent.click(screen.getAllByRole('button').find(button => /export/i.test(button.textContent ?? ''))!)
    const exported = JSON.parse(writeText.mock.lastCall![0])
    const row = Array.isArray(exported) ? exported[0] : exported
    expect(row).toMatchObject({ normalKwh: 78, peakKwh: 18, unknownDays })
    expect(row).not.toHaveProperty('hcKwh')
    annual.unmount()

    const monthly = render(<MonthlyHcHp monthlyHcHpByYear={result.current.monthlyHcHpByYear} selectedPDLDetails={sansPlage} selectedOffer={null} isDarkMode={false} />)
    expect(monthly.container.textContent).toContain('Consommation heures normales / pointe par mois')
    expect(monthly.container.textContent).toContain('sont absents du calendrier EJP')
    expect(monthly.container.textContent).not.toMatch(/Creuses|Pleines|HC|HP/)
    vi.unstubAllGlobals()
  })

  it.each([
    ['compteur EJP, offre Base', sansPlage, { offer_type: 'BASE', name: 'Base' }],
    ['compteur Tempo sans plage, offre EJP', { pricing_option: 'TEMPO', offpeak_hours: null }, { offer_type: 'EJP', name: 'EJP' }],
  ])('n’affiche que la mention EJP : %s', (_label, details, offer) => {
    const start = new Date('2026-01-01T00:00:00Z')
    const row = { year: '2026', periodLabel: '2026', startDate: start, endDate: start, hcKwh: 78, hpKwh: 18, totalKwh: 96 }
    const month = { month: 'Jan', hcKwh: 78, hpKwh: 18 }
    const { container } = render(<>
      <HcHpDistribution hcHpByYear={[row]} selectedPDLDetails={details as never} selectedOffer={offer as never} />
      <MonthlyHcHp monthlyHcHpByYear={[{ ...row, months: [month] }] as never} selectedPDLDetails={details as never} selectedOffer={offer as never} isDarkMode={false} />
    </>)
    expect(container.textContent!.match(/Option EJP/g)).toHaveLength(2)
    expect(container.textContent).not.toMatch(/Tempo|estimation|option Base/i)
  })

  it('étiquette les jours de la courbe, et dit celui qui est inconnu', () => {
    const detailByDayData = days.slice(0, 5).map(date => ({
      date, totalEnergyKwh: 24, data: halfHours.map(time => ({ time, power: 1, energyKwh: 0.5, apiDatetime: `${date}T${time}:00` })),
    }))
    const { container } = render(
      <QueryClientProvider client={new QueryClient()}>
        <DetailedCurve
          cacheKeyPrefix="consumptionDetail" curveName="Consommation" detailByDayData={detailByDayData as never} selectedPDL={PDL}
          isDarkMode={false} isLoadingDetail={false} detailDateRange={{ start: '2026-01-14', end: '2026-01-18' }}
          onWeekOffsetChange={vi.fn()} detailWeekOffset={0} ejpCalendar={new Map(calendar.map(day => [day.date, day.is_peak]))}
        />
      </QueryClientProvider>,
    )
    expect(container.textContent).toContain('Normales 7.00 kWh')
    expect(container.textContent).toContain('Pointe 17.00 kWh')
    expect(container.textContent).toContain('Pointe 1.00 kWh')
    expect(container.textContent!.match(/EJP inconnu/g)).toHaveLength(2)
    expect(container.textContent).not.toMatch(/HC |HP /)
  })
})
