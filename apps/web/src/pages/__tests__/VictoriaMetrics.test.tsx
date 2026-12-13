// MED-227 : visibilité de la compatibilité InfluxDB dans la page d'export.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { exportApi } from '@/api/export'
import VictoriaMetrics from '../VictoriaMetrics'

vi.mock('@/api/export', () => ({ exportApi: {
  listConfigs: vi.fn(), getConfig: vi.fn(), updateConfig: vi.fn(), createConfig: vi.fn(),
  testConfig: vi.fn(), runExport: vi.fn(), readMetrics: vi.fn(),
} }))
vi.mock('@/stores/notificationStore', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const ok = <T,>(data: T) => ({ success: true as const, data, timestamp: '2026-12-04T00:00:00Z' })
function afficherPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(<QueryClientProvider client={client}><VictoriaMetrics /></QueryClientProvider>)
}
beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(exportApi.listConfigs).mockResolvedValue(ok({ configs: [], count: 0 }))
})

describe('Export VictoriaMetrics et InfluxDB', () => {
  it('présente les versions InfluxDB et les paramètres nécessaires en version 2.x', async () => {
    afficherPage()
    const lien = await screen.findByRole('link', { name: 'Réglages InfluxDB' })
    const paragraphe = lien.closest('p')!
    expect(paragraphe.parentElement).toHaveTextContent(/InfluxDB\s*\(1\.8 et 2\.x\)/)
    expect(paragraphe).toHaveTextContent('InfluxDB 2.x')
    expect(paragraphe).toHaveTextContent('bucket')
    expect(paragraphe).toHaveTextContent('jeton API')
    expect(paragraphe).toHaveTextContent(/utilisateur\s*:.*non vide/i)
  })

  it('propose le lien exact vers les réglages InfluxDB dans un nouvel onglet', async () => {
    afficherPage()
    const lien = await screen.findByRole('link', { name: 'Réglages InfluxDB' })
    expect(lien).toHaveAttribute('href', 'https://myelectricaldata.github.io/myelectricaldata_new/local-client/integrations/victoriametrics/#écrire-dans-influxdb')
    expect(lien).toHaveAttribute('target', '_blank')
    expect(lien.getAttribute('rel')?.split(/\s+/)).toContain('noopener')
  })

  it('renvoie vers la migration V1 et précise le nom de la mesure', async () => {
    afficherPage()
    const lien = await screen.findByRole('link', { name: 'Migrer depuis la V1' })
    expect(lien).toHaveAttribute('href', 'https://myelectricaldata.github.io/myelectricaldata_new/local-client/migration-v1/#mqtt-influxdb-et-grafana')
    expect(lien.closest('p')).toHaveTextContent('Vous venez de la V1 ?')
    expect(lien.closest('p')).toHaveTextContent('electricity_consumption')
  })

  it('présente la relecture pour VictoriaMetrics et InfluxDB', async () => {
    vi.mocked(exportApi.listConfigs).mockResolvedValue(ok({ configs: [{
      id: 'vm-1', name: 'Influx', export_type: 'victoriametrics', is_enabled: true,
      config: { url: 'http://influxdb:8086', database: 'bucket' }, usage_point_ids: null,
      export_consumption: true, export_production: true, export_detailed: false,
      export_interval_minutes: 30, next_export_at: null, last_export_at: null,
      last_export_status: null, last_export_error: null, export_count: 0,
      created_at: '2026-12-04T00:00:00Z', updated_at: '2026-12-04T00:00:00Z',
    }], count: 1 }))
    afficherPage()
    const titre = await screen.findByRole('heading', { name: 'Métriques VictoriaMetrics' })
    expect(titre.parentElement).not.toHaveTextContent('VictoriaMetrics seulement')
    expect(titre.parentElement).toHaveTextContent('InfluxDB 1.8 et 2.x')
  })

  it('affiche l’erreur retournée par InfluxDB après actualisation', async () => {
    vi.mocked(exportApi.listConfigs).mockResolvedValue(ok({ configs: [{
      id: 'vm-1', name: 'Influx', export_type: 'victoriametrics', is_enabled: true,
      config: { url: 'http://influxdb:8086', database: 'bucket' }, usage_point_ids: null,
      export_consumption: true, export_production: true, export_detailed: false,
      export_interval_minutes: 30, next_export_at: null, last_export_at: null,
      last_export_status: null, last_export_error: null, export_count: 0,
      created_at: '2026-12-04T00:00:00Z', updated_at: '2026-12-04T00:00:00Z',
    }], count: 1 }))
    vi.mocked(exportApi.readMetrics).mockResolvedValue(ok({
      success: false, message: 'Relecture refusée par InfluxDB : jeton invalide',
      metrics: [], errors: ['HTTP 401'], url: 'http://influxdb:8086',
      database: 'bucket', target: 'influxdb',
    } as never))
    afficherPage()
    fireEvent.click(await screen.findByRole('button', { name: /Actualiser/i }))
    expect(await screen.findByText('Relecture refusée par InfluxDB : jeton invalide')).toBeInTheDocument()
    expect(screen.getByText('Erreur')).toBeInTheDocument()
    expect(screen.getByText('HTTP 401')).toBeInTheDocument()
    expect(screen.queryByText('Connecté')).not.toBeInTheDocument()
  })

  it('propose la configuration en absence d’export et affiche le libellé du champ URL', async () => {
    afficherPage()
    expect(await screen.findByText('Aucun export VictoriaMetrics ou InfluxDB configuré')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: "Configurer l'export" }))
    const libelle = screen.getByText('URL VictoriaMetrics ou InfluxDB *', { selector: 'label' })
    expect(libelle.parentElement?.querySelector('input[type="url"]')).toBeInTheDocument()
  })
})
