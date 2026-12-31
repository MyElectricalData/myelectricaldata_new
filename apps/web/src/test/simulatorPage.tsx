import type { ReactNode } from 'react'
import { afterEach, beforeEach, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { apiClient } from '@/api/client'
import type { EnergyOffer } from '@/api/energy'
import Simulator from '@/pages/Simulator'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { usePdlStore } from '@/stores/pdlStore'
import type { PDL } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))
vi.mock('@/hooks/useAuth', () => ({ useAuth: () => ({ user: null }) }))

const PDL_ID = '12345678901234'
const TS = '2026-04-20T12:00:00Z'
const { preset } = useDatePreferencesStore.getState()
const { selectedPdl } = usePdlStore.getState()

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(TS))
  useDatePreferencesStore.setState({ preset: 'rolling' })
})

afterEach(() => {
  cleanup()
  useDatePreferencesStore.setState({ preset })
  usePdlStore.setState({ selectedPdl })
  vi.useRealTimers()
})

function offre(providerName: string, name: string, offer_type: string, prix: Partial<EnergyOffer>) {
  return { id: name, provider_id: providerName, providerName, name, offer_type, subscription_price: 15, ...prix }
}

const heures = { hc_price: 0.1, hp_price: 0.32 }
const weekEnd = { ...heures, hc_price_weekend: 0.08 }
const saisons = { hc_price_winter: 0.13, hp_price_winter: 0.4, hc_price_summer: 0.09, hp_price_summer: 0.26 }

export const saisonniere = offre('Alterna', 'Deux saisons', 'SEASONAL', saisons)
export const zen = offre('EDF', 'Zen Week-End Plus', 'HC_WEEKEND', weekEnd)
export const ejp = offre('EDF', 'Effacement', 'EJP', { ejp_normal: 0.18, ejp_peak: 0.65 })
export const tempo = offre('EDF', 'Trois couleurs', 'TEMPO', {
  tempo_blue_hc: 0.11, tempo_blue_hp: 0.15, tempo_white_hc: 0.13, tempo_white_hp: 0.2,
  tempo_red_hc: 0.16, tempo_red_hp: 0.7,
})

export const offresCompteur = [
  offre('Alterna', 'Heures creuses classiques', 'HC_HP', heures),
  saisonniere, zen,
  offre('OHM', 'Nuit et week-end', 'HC_NUIT_WEEKEND', weekEnd),
]

export const offresIndependantes = [
  tempo,
  offre('EDF', 'Zen Week-End Option Flex', 'SEASONAL', saisons),
  offre('Enercoop', 'FlexiWatt 2 saisons', 'SEASONAL', saisons),
  offre('Enercoop', 'FlexiWatt Nuit & Week-end', 'HC_NUIT_WEEKEND', weekEnd),
  offre('Alterna', 'Tarif unique', 'BASE', { base_price: 0.21 }),
  ejp,
  offre('EDF', 'Zen Week-End', 'BASE_WEEKEND', { base_price: 0.22, base_price_weekend: 0.14 }),
]

export const nuit = { ranges: ['22:00-06:00'] }
export type Compteur = {
  ranges: string[]
  full_offpeak_weekdays?: number[]
  seasons?: { since: string; winter: string[]; summer: string[] }
} | null

interface Options {
  /** Nom du compteur */
  nom?: string
  /** Pas porté par la mesure seule, pas par chaque relevé */
  pasGlobal?: boolean
  /** Compteur déjà choisi, dont la configuration arrive après les offres */
  compteurEnRetard?: boolean
  /** Réponses à la place de celles par défaut, par chemin (calendrier vide ou troué) */
  reponses?: Record<string, unknown>
}

function courbe(pas: 30 | 60, pasGlobal: boolean) {
  // Neuf semaines au pas horaire pour dépasser les 1 440 relevés du lancement automatique.
  const jours = pas === 30 ? 35 : 63
  const dates = Array.from({ length: jours + 1 }, (_, j) =>
    new Date(Date.UTC(2026, 3, 19 - jours + j)).toISOString().slice(0, 10))
  const interval_length = `PT${pas}M`
  const releves = dates.slice(1).flatMap((jour, j) => Array.from({ length: 1440 / pas }, (_, i) => {
    const heure = Math.floor(i * pas / 60)
    const minute = (i * pas) % 60
    return {
      date: `${jour}T${String(heure).padStart(2, '0')}:${minute ? '30' : '00'}:00`,
      value: 1000 + ((j * 179 + i * 307) % 1600) + (heure >= 20 || heure < 4 ? 3500 : 0),
      ...(pasGlobal ? {} : { interval_length }),
    }
  })).filter(({ date }) => !date.startsWith('2026-03-29T02'))
  const mesure = buildMeasure(releves, { grandeurMetier: 'CONS', unite: 'W', pas: interval_length })
  return { jours, dates, mesure }
}

export async function simuler(compteur: Compteur, offres: EnergyOffer[], pas: 30 | 60 = 30, options: Options = {}) {
  // La page sélectionne le compteur une fois sa configuration chargée.
  usePdlStore.setState({ selectedPdl: options.compteurEnRetard ? PDL_ID : '' })
  const { jours, dates, mesure } = courbe(pas, options.pasGlobal ?? false)
  const pdl: PDL = {
    id: 'pdl', name: options.nom, usage_point_id: PDL_ID, created_at: '2025-01-01', has_consumption: true,
    // Le type historique du PDL ne décrit pas les saisons et les jours cochés.
    offpeak_hours: compteur as unknown as PDL['offpeak_hours'],
  }
  const fournisseurs = [...new Set(offres.map(o => o.provider_id))].map(id => ({ id, name: id }))
  // Les calendriers commencent la veille pour la première nuit Tempo.
  const reponses: Record<string, unknown> = {
    pdl: [pdl],
    'energy/providers': fournisseurs,
    'energy/offers': offres,
    'tempo/days': dates.map((date, i) => ({ date, color: ['BLUE', 'WHITE', 'RED'][i % 3] })),
    // Jours EJP : un sur trois ; les jours d'avril ne comptent pas
    'ejp/days': dates.map((date, i) => ({ date, is_peak: i % 3 === 2 })),
    'zen-flex/days': dates.map((date, i) => ({ date, day_type: ['ECO', 'BONUS', 'SOBRIETE'][i % 3] })),
    ...options.reponses,
  }
  vi.mocked(apiClient.get).mockImplementation(async path => {
    if (!(path in reponses)) throw new Error(`Chemin inattendu ${path}`)
    // Au-delà des 100 ms du lancement automatique
    if (path === 'pdl' && options.compteurEnRetard) await new Promise(resolve => setTimeout(resolve, 300))
    return { success: true, timestamp: TS, data: reponses[path] }
  })
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } })
  client.setQueryData(['consumptionDetail', PDL_ID], { success: true, timestamp: TS, data: mesure })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const page = render(
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Simulator />
    </MemoryRouter>,
    { wrapper },
  )
  const tableau = await screen.findByRole('table')
  function deplier(offre: EnergyOffer) {
    const nom = within(tableau).getByText(offre.name)
    fireEvent.click(nom)
    const detail = nom.closest('tr')?.nextElementSibling
    if (!(detail instanceof HTMLElement)) throw new Error(`Détail absent pour ${offre.name}`)
    return within(detail)
  }
  return { pdl, wrapper, jours, deplier, unmount: page.unmount }
}
