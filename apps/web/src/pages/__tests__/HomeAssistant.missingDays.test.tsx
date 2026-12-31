import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { exportApi } from '@/api/export'
import type { ExportConfig, ExportRunCompleteEvent } from '@/api/export'
import { toast } from '@/stores/notificationStore'
import HomeAssistant from '../HomeAssistant'

vi.mock('@/api/export', () => ({
  exportApi: {
    listConfigs: vi.fn(),
    getConfig: vi.fn(),
    readMetrics: vi.fn(),
    runExportWithProgress: vi.fn(),
    importHAStatisticsWithProgress: vi.fn(),
    dismissSeriesChange: vi.fn(),
    updateConfig: vi.fn(),
  },
}))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: vi.fn().mockResolvedValue({ success: true, data: [] }) } }))
vi.mock('@/stores/notificationStore', () => ({
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

const PDL = '99999999999991'
const DATE = '2026-12-28T12:00:00Z'
const ancien = {
  at: DATE,
  warnings: [
    `${PDL} : il manque 2 jours de consommation du 08/12/2026 au 09/12/2026`,
    `${PDL} : un import Complet rétablirait 1 jour de production le 10/12/2026`,
  ],
  notices: [
    `${PDL} : 1 jour de consommation en attente le 27/12/2026`,
    `${PDL} : 1 jour de production sans mesure le 11/12/2026`,
  ],
}
const nouveau = {
  warnings: [`${PDL} : il manque 1 jour de consommation le 15/12/2026`],
  notices: [`${PDL} : 1 jour de production en attente le 26/12/2026`],
}
const reglages = { mqtt_enabled: false, energy_enabled: true, ha_url: 'http://ha.invalid', ha_token: 'jeton' }
const config: ExportConfig = {
  id: 'ha-1', name: 'Maison', export_type: 'home_assistant',
  config: reglages,
  is_enabled: true, export_consumption: true, export_production: true, export_detailed: true,
  export_interval_minutes: 30, export_count: 1, last_export_at: DATE, last_export_status: 'partial',
}
const ok = <T,>(data: T) => ({ success: true as const, data, timestamp: DATE })

function afficherPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(<QueryClientProvider client={client}><HomeAssistant /></QueryClientProvider>)
}

function simulerExport(constat: typeof nouveau) {
  const energie = {
    success: true, consumption: 24, cost: 24, production: 0,
    warnings: constat.warnings, notices: constat.notices,
    incomplete: constat.warnings.length > 0, day_report: constat,
  }
  const fin: ExportRunCompleteEvent = {
    success: true, message: 'Export terminé', consumption: 0, production: 0, tempo: 0, ecowatt: 0, linky_card: 0,
    energy_dashboard: energie,
  }
  vi.mocked(exportApi.runExportWithProgress).mockImplementation((_id, _progression, terminer) => {
    terminer(fin)
    return {} as EventSource
  })
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(exportApi.listConfigs).mockResolvedValue(ok({ configs: [config], count: 1 }))
  const detail = { ...config, config: { ...reglages, day_report: ancien } }
  vi.mocked(exportApi.getConfig).mockResolvedValue(ok(detail))
})

describe('Jours manquants du panneau Énergie', () => {
  it('affiche toutes les alertes et informations enregistrées sans bouton de fermeture', async () => {
    afficherPage()
    const encadre = await screen.findByRole('status')
    for (const message of [...ancien.warnings, ...ancien.notices]) {
      expect(encadre).toHaveTextContent(message)
    }
    expect(within(encadre).queryByRole('button')).not.toBeInTheDocument()
  })

  it('signale le dernier export partiel par une icône avec un titre accessible', async () => {
    afficherPage()
    expect(await screen.findByTitle('Dernier export incomplet')).toBeInTheDocument()
  })

  it('annonce un export incomplet dans la modale et remplace le constat de la page', async () => {
    simulerExport(nouveau)
    afficherPage()
    expect(await screen.findByRole('status')).toHaveTextContent(ancien.warnings[0])
    fireEvent.click(screen.getByRole('button', { name: 'Exécuter' }))
    expect(await screen.findByText('Export incomplet')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Fermer' }))
    expect(screen.queryByText('Export incomplet')).not.toBeInTheDocument()
    const encadre = screen.getByRole('status')
    for (const message of [...nouveau.warnings, ...nouveau.notices]) {
      expect(encadre).toHaveTextContent(message)
    }
    for (const message of [...ancien.warnings, ...ancien.notices]) {
      expect(encadre).not.toHaveTextContent(message)
    }
  })

  it('replie les informations quand aucun jour n’est à traiter', async () => {
    const seul = { ...config, config: { ...reglages, day_report: { ...ancien, warnings: [] } } }
    vi.mocked(exportApi.getConfig).mockResolvedValue(ok(seul))
    afficherPage()
    const ligne = await screen.findByText(/sans action de votre part/)
    expect(ligne.closest('details')).not.toHaveAttribute('open')
    expect(ligne.closest('details')).toHaveTextContent(ancien.notices[0])
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('un import seul incomplet ne s’annonce pas comme réussi et met à jour l’encadré', async () => {
    vi.mocked(exportApi.importHAStatisticsWithProgress).mockImplementation((_id, _c, _d, _t, _i, _p, terminer) => {
      terminer({
        success: true, message: 'Import terminé', consumption: 24, cost: 24, production: 0, errors: [],
        warnings: ['autre avertissement', ...nouveau.warnings], notices: nouveau.notices, incomplete: true, day_report: nouveau,
      })
      return {} as EventSource
    })
    afficherPage()
    expect(await screen.findByRole('status')).toHaveTextContent(ancien.warnings[0])
    fireEvent.click(screen.getByRole('button', { name: 'Importer les statistiques' }))
    expect(screen.getByRole('status')).toHaveTextContent(nouveau.warnings[0])
    expect(toast.success).not.toHaveBeenCalled()
    // Le constat est dans l'encadré : seul l'autre avertissement garde sa notification
    expect(vi.mocked(toast.warning).mock.calls.map(([texte]) => texte)).toEqual([
      expect.stringContaining('Import incomplet'), 'autre avertissement',
    ])
  })

  it('montre le constat d’un import lancé à la main même si l’export Énergie est désactivé', async () => {
    const detail = { ...config, config: { ...reglages, energy_enabled: false, day_report: ancien } }
    vi.mocked(exportApi.getConfig).mockResolvedValue(ok(detail))
    vi.mocked(exportApi.importHAStatisticsWithProgress).mockImplementation((_id, _c, _d, _t, _i, _p, terminer) => {
      terminer({
        success: true, message: 'Import terminé', consumption: 24, cost: 24, production: 0, errors: [],
        warnings: nouveau.warnings, notices: nouveau.notices, incomplete: true, day_report: nouveau,
      })
      return {} as EventSource
    })
    afficherPage()
    const bouton = await screen.findByRole('button', { name: 'Importer les statistiques' })
    // Aucun import planifié ne remplacerait plus l'ancien constat : il reste masqué
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    fireEvent.click(bouton)
    expect(screen.getByRole('status')).toHaveTextContent(nouveau.warnings[0])
  })

  it('relit le constat après un enregistrement : une autre destination n’a pas l’alerte de l’ancienne', async () => {
    vi.mocked(exportApi.updateConfig).mockResolvedValue(
      ok({ id: config.id, name: config.name, export_type: config.export_type, is_enabled: true, message: 'Enregistré' }),
    )
    afficherPage()
    expect(await screen.findByRole('status')).toHaveTextContent(ancien.warnings[0])
    // Le serveur a retiré le constat : l'adresse ou le préfixe a changé
    vi.mocked(exportApi.getConfig).mockResolvedValue(ok(config))
    fireEvent.click(screen.getByRole('button', { name: 'Configurer' }))
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(screen.queryByRole('status')).not.toBeInTheDocument())
  })

  it('retire le constat précédent quand le nouvel import ne signale plus aucun jour', async () => {
    simulerExport({ warnings: [], notices: [] })
    afficherPage()
    expect(await screen.findByRole('status')).toHaveTextContent(ancien.warnings[0])
    fireEvent.click(screen.getByRole('button', { name: 'Exécuter' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Fermer' }))
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })
})
