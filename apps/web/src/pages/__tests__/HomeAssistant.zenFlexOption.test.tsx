import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { exportApi } from '@/api/export'
import type { ExportConfig, HomeAssistantConfig } from '@/api/export'
import { pdlApi } from '@/api/pdl'
import { energyApi, type EnergyOffer } from '@/api/energy'
import type { PDL } from '@/types/api'
import HomeAssistant from '../HomeAssistant'

vi.mock('@/api/export', () => ({
  exportApi: {
    listConfigs: vi.fn(),
    getConfig: vi.fn(),
    updateConfig: vi.fn(),
    readMetrics: vi.fn(),
  },
}))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: vi.fn() } }))
vi.mock('@/api/energy', () => ({ energyApi: { getOffers: vi.fn() } }))
vi.mock('@/stores/notificationStore', () => ({
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() },
}))

const OPTION = { name: /EDF Zen Flex : une série par type de jour/ }
const DATE = '2026-12-28T00:00:00Z'
const ok = <T,>(data: T) => ({ success: true as const, data, timestamp: DATE })

const pdl: PDL = { id: 'pdl-1', usage_point_id: '99999999999991', created_at: DATE, is_active: true }
const hcHp: EnergyOffer = {
  id: 'hc-hp', provider_id: 'edf', name: 'Heures creuses', offer_type: 'HC_HP', subscription_price: 10,
}
const zenFlex: EnergyOffer = { ...hcHp, id: 'zen', name: 'Zen Flex', offer_type: 'ZEN_FLEX' }
const pdlHcHp = { ...pdl, selected_offer_id: hcHp.id }
const pdlZenInactif = {
  ...pdl, id: 'pdl-2', usage_point_id: '99999999999992', is_active: false, selected_offer_id: zenFlex.id,
}

const simulerPdls = (pdls: PDL[]) => vi.mocked(pdlApi.list).mockResolvedValue(ok(pdls))

function simulerConfiguration(optionEnregistree: boolean) {
  const haConfig: HomeAssistantConfig = {
    mqtt_enabled: false, energy_enabled: true, energy_zen_flex_day_types: optionEnregistree,
    ha_url: 'http://ha.example.org:8123', ha_token: 'jeton', statistic_id_prefix: 'myelectricaldata',
  }
  let config: ExportConfig = {
    id: 'ha-1', name: 'Home Assistant', export_type: 'home_assistant', config: haConfig,
    is_enabled: true, export_consumption: true, export_production: true,
    export_detailed: true, export_interval_minutes: 30, export_count: 1,
  }

  // Les deux lectures reflètent la dernière configuration réellement envoyée à l'enregistrement.
  // Comme l'API, la liste ne contient pas `config` : seule la lecture détaillée la donne.
  vi.mocked(exportApi.listConfigs).mockImplementation(async () => ok({ configs: [{ ...config, config: undefined }], count: 1 }))
  vi.mocked(exportApi.getConfig).mockImplementation(async () => ok(config))
  vi.mocked(exportApi.updateConfig).mockImplementation(async (_id, donnees) => {
    config = { ...config, ...donnees }
    return ok({ ...config, message: 'Configuration sauvegardée' })
  })
}

function afficherPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(<QueryClientProvider client={client}><HomeAssistant /></QueryClientProvider>)
  return client
}

async function ouvrirFormulaire(client: QueryClient) {
  fireEvent.click(await screen.findByRole('button', { name: 'Configurer' }))
  // getConfig remplit le formulaire en dehors de React Query.
  await screen.findByDisplayValue('http://ha.example.org:8123')
  expect(exportApi.listConfigs).toHaveBeenCalled()
  expect(exportApi.getConfig).toHaveBeenCalledWith('ha-1')
  expect(pdlApi.list).toHaveBeenCalled()
  await waitFor(() => expect(client.isFetching()).toBe(0))
  expect(screen.getByRole('heading', { name: "Paramètres d'import" })).toBeInTheDocument()
}

async function enregistrer(valeurAttendue: boolean) {
  fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
  await waitFor(() => expect(exportApi.updateConfig).toHaveBeenCalledWith('ha-1', expect.objectContaining({
    config: expect.objectContaining({ energy_zen_flex_day_types: valeurAttendue }),
  })))
  await screen.findByRole('button', { name: 'Configurer' })
}

beforeEach(() => {
  vi.clearAllMocks()
  simulerConfiguration(false)
  simulerPdls([])
  vi.mocked(energyApi.getOffers).mockResolvedValue(ok([hcHp, zenFlex]))
})

describe('Séries Zen Flex par type de jour dans les paramètres d\'import Home Assistant', () => {
  it.each([
    { cas: 'aucun PDL', pdls: [] },
    { cas: 'PDL sans offre choisie', pdls: [pdl] },
    { cas: 'PDL avec pricing_option ZEN_FLEX sans offre choisie', pdls: [{ ...pdl, pricing_option: 'ZEN_FLEX' as const }] },
  ])('masque la case sans lire les offres : $cas', async ({ pdls }) => {
    simulerPdls(pdls)
    await ouvrirFormulaire(afficherPage())
    expect(energyApi.getOffers).not.toHaveBeenCalled()
    expect(screen.queryByRole('checkbox', OPTION)).not.toBeInTheDocument()
  })

  it('masque la case si seule une offre HC_HP est choisie, même si le catalogue contient Zen Flex', async () => {
    simulerPdls([pdlHcHp])
    await ouvrirFormulaire(afficherPage())
    expect(screen.queryByRole('checkbox', OPTION)).not.toBeInTheDocument()
    // Témoin : les offres ont bien été lues, l'absence de la case ne vient pas d'une lecture manquée.
    expect(energyApi.getOffers).toHaveBeenCalledWith(undefined, true)
  })

  it('affiche la case si le seul PDL Zen Flex du tableau est inactif', async () => {
    simulerPdls([pdlHcHp, pdlZenInactif])
    await ouvrirFormulaire(afficherPage())
    expect(await screen.findByRole('checkbox', OPTION)).toBeInTheDocument()
  })

  it('lit les offres avec leur historique pour identifier les offres choisies', async () => {
    simulerPdls([pdlHcHp, pdlZenInactif])
    await ouvrirFormulaire(afficherPage())
    expect(energyApi.getOffers).toHaveBeenCalledWith(undefined, true)
  })

  it('affiche la case pour une offre SEASONAL dont le nom contient « Option Flex »', async () => {
    const offre = { ...hcHp, id: 'saison', offer_type: 'SEASONAL', name: 'Zen Week-End Option Flex' }
    simulerPdls([{ ...pdl, selected_offer_id: offre.id }])
    vi.mocked(energyApi.getOffers).mockResolvedValue(ok([offre]))
    await ouvrirFormulaire(afficherPage())
    expect(await screen.findByRole('checkbox', OPTION)).toBeInTheDocument()
  })

  it('sans PDL Zen Flex, ne masque la case décochée qu\'après avoir enregistré la modification', async () => {
    simulerConfiguration(true)
    const client = afficherPage()
    await ouvrirFormulaire(client)
    const option = await screen.findByRole('checkbox', OPTION)
    expect(option).toBeChecked()
    fireEvent.click(option)
    expect(await screen.findByRole('checkbox', OPTION)).not.toBeChecked()

    vi.mocked(exportApi.listConfigs).mockClear()
    await enregistrer(false)
    await ouvrirFormulaire(client)
    expect(screen.queryByRole('checkbox', OPTION)).not.toBeInTheDocument()
  })

  it('affiche la case si la lecture des PDL échoue', async () => {
    vi.mocked(pdlApi.list).mockRejectedValue(new Error('réseau'))
    await ouvrirFormulaire(afficherPage())
    expect(await screen.findByRole('checkbox', OPTION)).toBeInTheDocument()
  })

  it('affiche la case si la lecture des offres échoue', async () => {
    simulerPdls([pdlHcHp])
    vi.mocked(energyApi.getOffers).mockRejectedValue(new Error('réseau'))
    await ouvrirFormulaire(afficherPage())
    expect(await screen.findByRole('checkbox', OPTION)).toBeInTheDocument()
  })

  it('affiche la case si la lecture des offres renvoie success à false', async () => {
    simulerPdls([pdlHcHp])
    vi.mocked(energyApi.getOffers).mockResolvedValue({ success: false, timestamp: DATE })
    await ouvrirFormulaire(afficherPage())
    expect(await screen.findByRole('checkbox', OPTION)).toBeInTheDocument()
  })

  it('affiche la case si une offre choisie est introuvable parmi les offres lues', async () => {
    simulerPdls([pdlHcHp, { ...pdlZenInactif, selected_offer_id: 'introuvable' }])
    vi.mocked(energyApi.getOffers).mockResolvedValue(ok([hcHp]))
    await ouvrirFormulaire(afficherPage())
    expect(await screen.findByRole('checkbox', OPTION)).toBeInTheDocument()
  })

  it.each([
    { cas: 'des PDL', queryKey: ['pdls'], lecture: () => vi.mocked(pdlApi.list) },
    { cas: 'des offres', queryKey: ['energy-offers'], lecture: () => vi.mocked(energyApi.getOffers) },
  ])('affiche la case si le rafraîchissement $cas échoue, malgré les données en cache', async ({ queryKey, lecture }) => {
    simulerPdls([pdlHcHp])
    const client = afficherPage()
    await ouvrirFormulaire(client)
    expect(screen.queryByRole('checkbox', OPTION)).not.toBeInTheDocument()
    lecture().mockRejectedValue(new Error('réseau'))
    await client.invalidateQueries({ queryKey })
    expect(await screen.findByRole('checkbox', OPTION)).toBeInTheDocument()
  })

  it('garde la case si elle est décochée pendant l\'enregistrement de la valeur true', async () => {
    simulerConfiguration(true)
    const client = afficherPage()
    await ouvrirFormulaire(client)
    const option = await screen.findByRole('checkbox', OPTION)
    const repondre = vi.mocked(exportApi.updateConfig).getMockImplementation()!
    let liberer = () => {}
    vi.mocked(exportApi.updateConfig).mockImplementationOnce(async (id, donnees) => {
      await new Promise<void>((resolve) => { liberer = resolve })
      return repondre(id, donnees)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(exportApi.updateConfig).toHaveBeenCalled())
    fireEvent.click(option)
    liberer()
    await screen.findByRole('button', { name: 'Configurer' })

    await ouvrirFormulaire(client)
    // Le serveur a enregistré true : la case reste là, décochée, pour enregistrer le changement.
    expect(await screen.findByRole('checkbox', OPTION)).not.toBeChecked()
  })

  it('conserve la valeur false à l\'enregistrement quand la case est masquée', async () => {
    simulerPdls([pdlHcHp])
    await ouvrirFormulaire(afficherPage())
    expect.soft(screen.queryByRole('checkbox', OPTION)).not.toBeInTheDocument()
    await enregistrer(false)
  })

  it('conserve la valeur true à l\'enregistrement en cas de doute sur les PDL', async () => {
    simulerConfiguration(true)
    vi.mocked(pdlApi.list).mockRejectedValue(new Error('réseau'))
    await ouvrirFormulaire(afficherPage())
    expect(await screen.findByRole('checkbox', OPTION)).toBeChecked()
    await enregistrer(true)
  })
})
