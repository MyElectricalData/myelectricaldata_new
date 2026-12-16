import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { OTHERS, toChartSeries } from '@/pages/Admin/historyChart'

// recharts ne dessine rien sous jsdom : on capte les données et les séries du graphe
const chart = vi.hoisted(() => ({ data: [] as Array<Record<string, unknown>>, bars: [] as string[] }))
vi.mock('recharts', () => {
  const Nothing = () => null
  return {
    ResponsiveContainer: ({ children }: any) => <div>{children}</div>,
    BarChart: ({ data, children }: any) => {
      chart.data = data
      chart.bars = []
      return <div>{children}</div>
    },
    Bar: ({ dataKey }: any) => {
      chart.bars.push(dataKey)
      return null
    },
    XAxis: Nothing,
    YAxis: Nothing,
    CartesianGrid: Nothing,
    Tooltip: Nothing,
    Legend: Nothing,
  }
})
const { adminApi } = vi.hoisted(() => ({ adminApi: { getClientVersionsHistory: vi.fn() } }))
vi.mock('@/api/admin', () => ({ adminApi }))
import ClientVersionsHistory from '@/pages/Admin/ClientVersionsHistory'

const data = (versions: string[], points: Array<[string, Record<string, number>]>) => ({
  family: 'HomeAssistant',
  days: 30,
  versions,
  points: points.map(([day, v]) => ({ day, versions: v })),
})

describe('toChartSeries', () => {
  it('garde toutes les versions quand elles tiennent, dans l\'ordre de l\'API, jours sans relevé à 0', () => {
    const s = toChartSeries(data(['2.53.0', '2.52.1'], [['2026-12-16', { '2.52.1': 4 }], ['2026-12-17', { '2.53.0': 1, '2.52.1': 3 }]]))
    expect(s.keys).toEqual(['2.53.0', '2.52.1'])
    expect(s.rows).toEqual([
      { day: '2026-12-16', '2.53.0': 0, '2.52.1': 4 },
      { day: '2026-12-17', '2.53.0': 1, '2.52.1': 3 },
    ])
  })

  it('regroupe dans Autres les versions les moins vues sur la période', () => {
    const s = toChartSeries(data(['3', '2', '1'], [['2026-12-16', { '3': 1, '2': 5, '1': 2 }], ['2026-12-17', { '3': 1, '2': 5, '1': 3 }]]), 2)
    expect(s.keys).toEqual(['2', '1', OTHERS])
    expect(s.rows[1]).toEqual({ day: '2026-12-17', '2': 5, '1': 3, [OTHERS]: 1 })
  })
})

function afficher(families: string[]) {
  const query = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={query}>{children}</QueryClientProvider>
  render(<ClientVersionsHistory families={families} />, { wrapper })
}

describe('ClientVersionsHistory', () => {
  beforeEach(() => {
    adminApi.getClientVersionsHistory.mockReset()
    chart.data = []
    chart.bars = []
  })

  it('trace la première famille sur 30 jours, puis suit le choix de famille et de période', async () => {
    adminApi.getClientVersionsHistory.mockResolvedValue({ success: true, data: data(['2.53.0'], [['2026-12-17', { '2.53.0': 2 }]]) })
    afficher(['MyElectricalData-Client', 'HomeAssistant'])
    await waitFor(() => expect(chart.bars).toEqual(['2.53.0']))
    expect(chart.data).toEqual([{ day: '2026-12-17', '2.53.0': 2 }])
    expect(adminApi.getClientVersionsHistory).toHaveBeenCalledWith('MyElectricalData-Client', 30)

    fireEvent.change(screen.getByLabelText("Famille d'outil"), { target: { value: 'HomeAssistant' } })
    await waitFor(() => expect(adminApi.getClientVersionsHistory).toHaveBeenCalledWith('HomeAssistant', 30))
    fireEvent.change(screen.getByLabelText("Période de l'historique"), { target: { value: '90' } })
    await waitFor(() => expect(adminApi.getClientVersionsHistory).toHaveBeenCalledWith('HomeAssistant', 90))
  })

  it('dit que l\'historique est vide avant le premier relevé', async () => {
    adminApi.getClientVersionsHistory.mockResolvedValue({ success: true, data: data([], []) })
    afficher(['HomeAssistant'])
    expect(await screen.findByText(/Pas encore d'historique/)).toBeTruthy()
  })

  it('reste lisible quand la route manque (backend plus ancien, 404)', async () => {
    adminApi.getClientVersionsHistory.mockRejectedValue(new Error('Request failed with status code 404'))
    afficher(['HomeAssistant'])
    expect(await screen.findByText('Historique indisponible.')).toBeTruthy()
  })

  it('ne rend rien sans famille', () => {
    afficher([])
    expect(screen.queryByText('Historique des versions')).toBeNull()
    expect(adminApi.getClientVersionsHistory).not.toHaveBeenCalled()
  })
})
