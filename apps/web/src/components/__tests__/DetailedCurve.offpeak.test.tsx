import { beforeEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { DetailedCurve } from '../DetailedCurve'
import { effectiveOffpeakHours } from '@/utils/offpeakHours'

// recharts ne dessine rien sous jsdom : on capte les données du graphe et les zones de fond
const chart = vi.hoisted(() => ({
  data: [] as Array<{ time: string }>,
  areas: [] as Array<{ x1: string; x2: string }>,
}))

vi.mock('recharts', () => {
  const Nothing = () => null
  return {
    ResponsiveContainer: ({ children }: any) => <div>{children}</div>,
    LineChart: ({ data, children }: any) => {
      chart.data = data
      chart.areas = []
      return <div>{children}</div>
    },
    ReferenceArea: ({ x1, x2 }: any) => {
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

// Courbe 30 min, horodatée au DÉBUT de l'intervalle (00:00 à 23:30), HC 22:00-06:00 :
// 12 créneaux le matin (00:00 à 05:30) et 4 le soir (22:00 à 23:30) = 16 créneaux HC à 0,1 kWh
// (1,60 kWh), 32 créneaux HP à 0,3 kWh (9,60 kWh)
const times = Array.from({ length: 48 }, (_, i) => `${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}`)
const isHc = (time: string) => time < '06:00' || time >= '22:00'
const day = {
  date: '2026-11-03',
  data: times.map(time => ({ time, power: isHc(time) ? 0.2 : 0.6, energyKwh: isHc(time) ? 0.1 : 0.3 })),
  totalEnergyKwh: 11.2,
}

function renderCurve(offpeakHours?: string[] | Record<string, unknown>, extra: Record<string, unknown> = {}) {
  const props: any = {
    cacheKeyPrefix: 'consumptionDetail',
    curveName: 'Consommation',
    detailByDayData: [day],
    selectedPDL: '99999999999991',
    isDarkMode: false,
    isLoadingDetail: false,
    detailDateRange: { start: '2026-10-28', end: '2026-11-04' },
    onWeekOffsetChange: () => {},
    detailWeekOffset: 0,
    ...extra,
  }
  if (offpeakHours) props.offpeakHours = offpeakHours
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <DetailedCurve {...props} />
    </QueryClientProvider>,
  )
}

/**
 * Créneaux couverts par les zones ombrées. Une zone s'étend de x1 à x2 sur l'axe : x2 est la FIN du
 * dernier créneau couvert (début du créneau suivant), sauf en fin de journée où x2 est le dernier point.
 */
function shadedTimes() {
  const covered = new Set<string>()
  chart.areas.forEach(({ x1, x2 }) => {
    const from = times.indexOf(x1)
    const to = times.indexOf(x2)
    expect(from).toBeGreaterThanOrEqual(0)
    expect(to).toBeGreaterThan(from) // zone de largeur nulle = invisible
    const last = to === times.length - 1 ? to + 1 : to
    times.slice(from, last).forEach(t => covered.add(t))
  })
  return covered
}

describe('DetailedCurve : heures creuses (issue #216)', () => {
  beforeEach(() => {
    chart.data = []
    chart.areas = []
  })

  it('ombre les plages HC de la journée (22:00-06:00 : matin ET soir), pas les heures pleines', () => {
    renderCurve(['22:00-06:00'])

    const shaded = shadedTimes()
    times.filter(isHc).forEach(t => expect(shaded.has(t), `${t} doit être ombré`).toBe(true))
    times.filter(t => !isHc(t)).forEach(t => expect(shaded.has(t), `${t} ne doit pas être ombré`).toBe(false))
  })

  it('la zone du matin va jusqu a 06:00 (fin du créneau 05:30), pas 05:30', () => {
    renderCurve(['22:00-06:00'])

    expect(chart.areas).toEqual([
      { x1: '00:00', x2: '06:00' },
      { x1: '22:00', x2: '23:30' },
    ])
  })

  it('affiche les kWh HC et HP du jour sous l onglet de jour', () => {
    renderCurve(['22:00-06:00'])

    expect(screen.getByText(/HC\s*1[.,]60\s*kWh/)).toBeInTheDocument()
    expect(screen.getByText(/HP\s*9[.,]60\s*kWh/)).toBeInTheDocument()
    // le total du jour reste affiché
    expect(screen.getByText(/11[.,]20\s*kWh/)).toBeInTheDocument()
  })

  it('sans heures creuses (BASE, production) : ni zone ni répartition', () => {
    renderCurve()

    expect(chart.areas).toHaveLength(0)
    expect(screen.queryByText(/HC\s*\d/)).not.toBeInTheDocument()
    expect(screen.getByText(/11[.,]20\s*kWh/)).toBeInTheDocument()
  })
})

// Heures creuses saisonnières (#218, MED-146) : plages de la saison du jour affiché (le 03/11 est en hiver)
describe('DetailedCurve : heures creuses saisonnières', () => {
  // hiver 00:00-06:00 + 22:00-24:00 réécrit en 02:00-06:00 + 14:00-16:00 : 8 + 4 = 12 créneaux HC
  const seasonal = {
    ranges: ['22:00-06:00'],
    seasons: { since: '2026-11-01', winter: ['02:00-06:00', '14:00-16:00'], summer: ['11:00-15:00'] },
  }

  beforeEach(() => {
    chart.data = []
    chart.areas = []
  })

  it('ombre les plages d hiver du jour, pas les plages habituelles', () => {
    renderCurve(seasonal)

    expect(chart.areas).toEqual([
      { x1: '02:00', x2: '06:00' },
      { x1: '14:00', x2: '16:00' },
    ])
    // 02:00-05:30 : 8 créneaux à 0,1 kWh ; 14:00-15:30 : 4 créneaux à 0,3 kWh = 2,00 kWh HC
    expect(screen.getByText(/HC\s*2[.,]00\s*kWh/)).toBeInTheDocument()
    expect(screen.getByText(/HP\s*9[.,]20\s*kWh/)).toBeInTheDocument()
  })

  it('jour avant la date de début : plages habituelles', () => {
    renderCurve({ ...seasonal, seasons: { ...seasonal.seasons, since: '2026-11-04' } })

    expect(chart.areas).toEqual([
      { x1: '00:00', x2: '06:00' },
      { x1: '22:00', x2: '23:30' },
    ])
  })

  it('offre Tempo (ignoreSeasons) : plages habituelles toute l année', () => {
    renderCurve(seasonal, { ignoreSeasons: true })

    expect(chart.areas).toEqual([
      { x1: '00:00', x2: '06:00' },
      { x1: '22:00', x2: '23:30' },
    ])
    expect(screen.getByText(/HC\s*1[.,]60\s*kWh/)).toBeInTheDocument()
  })
})

// MED-236 (#274) : le repli Tempo ombre exactement les créneaux de 22 h à 6 h.
it('ombre les 16 créneaux du repli Tempo', () => {
  renderCurve(effectiveOffpeakHours(null, 'TEMPO') as any, { ignoreSeasons: true })
  expect(shadedTimes()).toEqual(new Set(times.filter(isHc)))
  expect(shadedTimes().size).toBe(16)
})
