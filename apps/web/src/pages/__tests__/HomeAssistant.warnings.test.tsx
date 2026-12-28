import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { exportApi } from '@/api/export'
import type { ExportConfig, ExportRunCompleteEvent, HomeAssistantConfig } from '@/api/export'
import { toast } from '@/stores/notificationStore'
import HomeAssistant from '../HomeAssistant'

vi.mock('@/api/export', () => ({
  exportApi: {
    listConfigs: vi.fn(),
    getConfig: vi.fn(),
    readMetrics: vi.fn(),
    runExportWithProgress: vi.fn(),
    importHAStatisticsWithProgress: vi.fn(),
  },
}))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: vi.fn().mockResolvedValue({ success: true, data: [] }) } }))
vi.mock('@/stores/notificationStore', () => ({
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

const AVERTISSEMENT = '99999999999991 : 2026-11-02 absent du calendrier Zen Flex, export de la consommation arrêté avant ce jour'

const haConfig = {
  mqtt_enabled: false, energy_enabled: true,
  ha_url: 'http://ha.example.org:8123', ha_token: 'jeton', statistic_id_prefix: 'myelectricaldata',
} as HomeAssistantConfig
const config: ExportConfig = {
  id: 'ha-1', name: 'Home Assistant', export_type: 'home_assistant', config: haConfig,
  is_enabled: true, export_consumption: true, export_production: true,
  export_detailed: true, export_interval_minutes: 30, export_count: 1,
}
const ok = <T,>(data: T) => ({ success: true as const, data, timestamp: '2026-12-28T00:00:00Z' })

function resultat(warnings: string[]): ExportRunCompleteEvent {
  return {
    success: true, message: 'Export terminé', consumption: 0, production: 0, tempo: 0, ecowatt: 0, linky_card: 0,
    energy_dashboard: { success: true, consumption: 24, cost: 24, production: 0, warnings },
  }
}

function afficherPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(<QueryClientProvider client={client}><HomeAssistant /></QueryClientProvider>)
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(exportApi.listConfigs).mockResolvedValue(ok({ configs: [config], count: 1 }))
  vi.mocked(exportApi.getConfig).mockResolvedValue(ok(config))
})

describe('Avertissements de l\'export Home Assistant', () => {
  it.each([[[AVERTISSEMENT]], [[]]])('affiche dans le résultat les jours absents du calendrier : %j', async (warnings) => {
    vi.mocked(exportApi.runExportWithProgress).mockImplementation((_id, _progress, onComplete) => {
      onComplete(resultat(warnings))
      return {} as EventSource
    })
    afficherPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Exécuter' }))
    expect(await screen.findByText('Export terminé')).toBeInTheDocument()
    expect(screen.queryAllByText('Avertissements :')).toHaveLength(warnings.length)
    expect(screen.queryAllByText(AVERTISSEMENT)).toHaveLength(warnings.length)
  })

  it('garde l\'avertissement à l\'écran après « Importer les statistiques »', async () => {
    vi.mocked(exportApi.importHAStatisticsWithProgress).mockImplementation((_id, _clear, _delay, _chunk, _inc, _progress, onComplete) => {
      onComplete({ success: true, message: 'ok', consumption: 24, cost: 24, production: 0, errors: [], warnings: [AVERTISSEMENT] })
      return {} as EventSource
    })
    afficherPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Importer les statistiques' }))
    expect(toast.success).toHaveBeenCalledOnce()
    expect(toast.warning).toHaveBeenCalledWith(AVERTISSEMENT, { duration: 0 })
  })
})
