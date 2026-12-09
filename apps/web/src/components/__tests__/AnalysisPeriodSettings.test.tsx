import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { render, screen, fireEvent } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import AnalysisPeriodSettings from '../AnalysisPeriodSettings'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { useAppMode } from '@/hooks/useAppMode'
import { authApi } from '@/api/auth'

vi.mock('@/hooks/useAppMode', () => ({ useAppMode: vi.fn() }))
// Synchro vers le backend (exports HA/MQTT, MED-38) : simulée, pour compter les appels
vi.mock('@/api/auth', () => ({
  authApi: {
    saveAnalysisPeriod: vi.fn((period) => Promise.resolve({ success: true, data: { analysis_period: period } })),
    getAnalysisPeriod: vi.fn(() => Promise.resolve({ success: true, data: { analysis_period: null } })),
  },
}))

// L'aperçu lit la dernière date du cache de consommation (MED-38) : cache vide = repli sur hier
const renderSettings = () =>
  render(<QueryClientProvider client={new QueryClient()}><AnalysisPeriodSettings /></QueryClientProvider>)

const setMode = (mode: 'client' | 'server') => {
  vi.mocked(useAppMode).mockReturnValue({
    mode,
    isClientMode: mode === 'client',
    isServerMode: mode === 'server',
  })
}

/**
 * Section « Période d'analyse », partagée entre /settings (mode serveur)
 * et /preferences (mode client, PR #118).
 * Date figée au 6 octobre 2026 : la plage se termine la veille (5 octobre 2026).
 */
describe('AnalysisPeriodSettings', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date(2026, 9, 6, 10, 0, 0))
    useDatePreferencesStore.setState({ preset: 'tempo', customDate: { day: 1, month: 1 } })
    setMode('client')
    vi.mocked(authApi.saveAnalysisPeriod).mockClear()
    vi.mocked(authApi.getAnalysisPeriod).mockClear()
    vi.mocked(authApi.getAnalysisPeriod).mockResolvedValue({ success: true, data: { analysis_period: null } } as never)
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('propose les quatre périodes, la période active étant signalée', () => {
    renderSettings()

    expect(screen.getByRole('heading', { name: "Période d'analyse" })).toBeInTheDocument()
    for (const label of ['Année Tempo', 'Année glissante', 'Année calendaire', 'Date personnalisée']) {
      expect(screen.getByRole('button', { name: new RegExp(label) })).toBeInTheDocument()
    }
    expect(screen.getByRole('button', { name: /Année Tempo/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: /Année glissante/ })).toHaveAttribute('aria-pressed', 'false')
  })

  it("affiche par défaut l'année Tempo, sans conseil simulateur en mode client", () => {
    renderSettings()

    expect(screen.getByText('1 septembre 2026')).toBeInTheDocument()
    expect(screen.getByText('5 octobre 2026')).toBeInTheDocument()
    expect(screen.queryByText(/Période recommandée pour le simulateur/)).not.toBeInTheDocument()
    expect(screen.queryByText('Date de début personnalisée :')).not.toBeInTheDocument()
  })

  it("mode serveur : conseil simulateur affiché pour l'année Tempo", () => {
    setMode('server')
    renderSettings()

    expect(screen.getByText(/Période recommandée pour le simulateur/)).toBeInTheDocument()
  })

  it("enregistre la période choisie et met à jour l'aperçu", () => {
    setMode('server')
    renderSettings()

    fireEvent.click(screen.getByRole('button', { name: /Année calendaire/ }))

    expect(useDatePreferencesStore.getState().preset).toBe('calendar')
    expect(screen.getByRole('button', { name: /Année calendaire/ })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('1 janvier 2026')).toBeInTheDocument()
    expect(screen.queryByText(/Période recommandée pour le simulateur/)).not.toBeInTheDocument()
  })

  it('date personnalisée : facture à date anniversaire du 13 octobre', () => {
    renderSettings()

    fireEvent.click(screen.getByRole('button', { name: /Date personnalisée/ }))
    expect(screen.getByText('Date de début personnalisée :')).toBeInTheDocument()

    fireEvent.change(screen.getByLabelText(/Jour/), { target: { value: '13' } })
    fireEvent.change(screen.getByLabelText(/Mois/), { target: { value: '10' } })

    expect(useDatePreferencesStore.getState()).toMatchObject({
      preset: 'custom',
      customDate: { day: 13, month: 10 },
    })
    // Le 13 octobre 2026 n'est pas encore passé : la période démarre en 2025
    expect(screen.getByText('13 octobre 2025')).toBeInTheDocument()
    expect(screen.getByText('5 octobre 2026')).toBeInTheDocument()
  })

  it('date personnalisée : jours limités au mois, jour ramené au changement de mois', () => {
    useDatePreferencesStore.setState({ preset: 'custom', customDate: { day: 31, month: 1 } })
    renderSettings()

    const daySelect = screen.getByLabelText(/Jour/) as HTMLSelectElement
    expect(daySelect.options).toHaveLength(31)

    fireEvent.change(screen.getByLabelText(/Mois/), { target: { value: '9' } })

    expect(useDatePreferencesStore.getState().customDate).toEqual({ day: 30, month: 9 })
    expect((screen.getByLabelText(/Jour/) as HTMLSelectElement).options).toHaveLength(30)
    // Plus de période de 5 jours partant du « 31 septembre » (= 1er octobre)
    expect(screen.getByText('30 septembre 2026')).toBeInTheDocument()
  })

  describe('synchro pour les exports Home Assistant, MQTT et VictoriaMetrics (MED-38, MED-177)', () => {
    it('rien n’est envoyé au chargement : sans choix, les exports restent en année civile', () => {
      renderSettings()

      expect(authApi.saveAnalysisPeriod).not.toHaveBeenCalled()
      expect(screen.getByText(/exports Home Assistant, MQTT et VictoriaMetrics/)).toBeInTheDocument()
    })

    it('mode client : un preset choisi est enregistré, sans date', () => {
      useDatePreferencesStore.setState({ preset: 'tempo', customDate: { day: 13, month: 10 } })
      renderSettings()

      fireEvent.click(screen.getByRole('button', { name: /Année calendaire/ }))

      expect(authApi.saveAnalysisPeriod).toHaveBeenCalledWith({ preset: 'calendar', custom_date: null })
    })

    it('mode client : la date personnalisée est enregistrée normalisée', () => {
      useDatePreferencesStore.setState({ preset: 'custom', customDate: { day: 31, month: 1 } })
      renderSettings()

      fireEvent.change(screen.getByLabelText(/Mois/), { target: { value: '9' } })

      expect(authApi.saveAnalysisPeriod).toHaveBeenLastCalledWith({ preset: 'custom', custom_date: { day: 30, month: 9 } })
    })

    it('mode serveur : rien n’est envoyé, pas de mention des exports', () => {
      setMode('server')
      renderSettings()

      fireEvent.click(screen.getByRole('button', { name: /Année calendaire/ }))

      expect(authApi.saveAnalysisPeriod).not.toHaveBeenCalled()
      expect(screen.queryByText(/exports Home Assistant, MQTT et VictoriaMetrics/)).not.toBeInTheDocument()
    })

    it('choix du navigateur jamais envoyé (ex. 13/10 d’avant MED-38) : les exports annoncent l’année civile, le bouton l’applique', async () => {
      useDatePreferencesStore.setState({ preset: 'custom', customDate: { day: 13, month: 10 } })
      renderSettings()

      expect(await screen.findByText('année civile (aucun choix enregistré)')).toBeInTheDocument()
      expect(authApi.saveAnalysisPeriod).not.toHaveBeenCalled()

      fireEvent.click(screen.getByRole('button', { name: 'Appliquer ce choix aux exports' }))

      expect(authApi.saveAnalysisPeriod).toHaveBeenCalledWith({ preset: 'custom', custom_date: { day: 13, month: 10 } })
      expect(await screen.findByText('date personnalisée, 13 octobre')).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Appliquer ce choix aux exports' })).not.toBeInTheDocument()
    })

    it('choix déjà enregistré et identique : pas de bouton', async () => {
      vi.mocked(authApi.getAnalysisPeriod).mockResolvedValue({ success: true, data: { analysis_period: { preset: 'tempo', custom_date: null } } } as never)
      renderSettings()

      expect(await screen.findByText('Année Tempo')).toBeInTheDocument()
      expect(screen.queryByRole('button', { name: 'Appliquer ce choix aux exports' })).not.toBeInTheDocument()
    })

    it('mode serveur : aucune lecture de la préférence des exports', () => {
      setMode('server')
      renderSettings()

      expect(authApi.getAnalysisPeriod).not.toHaveBeenCalled()
      expect(screen.queryByTestId('exports-period-status')).not.toBeInTheDocument()
    })
  })
})

/**
 * Issue #240 (« 1 décembre au lieu de 31 décembre ») : l'aperçu s'arrête toujours à HIER
 * (dernier jour dont on peut avoir la donnée), ce que le libellé ne disait pas.
 * Contrat de l'aperçu :
 *  - la fin affichée est suivie de « (hier) » ;
 *  - une ligne « Période complète : jusqu'au <fin théorique> » donne la vraie fin de la période
 *    (début + 1 an - 1 jour), seulement quand cette fin est APRÈS hier. Elle est masquée pour
 *    l'année glissante (fin théorique = avant-hier) et quand la période se termine hier.
 * Le calcul de la plage (getDateRangeFromPreset) ne change pas.
 */
describe("AnalysisPeriodSettings : aperçu et fin théorique de la période (#240)", () => {
  const preview = () => screen.getByText("Aperçu de la plage actuelle :").closest('div') as HTMLElement

  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    // Le store est partagé entre les tests du fichier : repartir de l'année Tempo (défaut)
    useDatePreferencesStore.setState({ preset: 'tempo', customDate: { day: 1, month: 1 } })
    setMode('client')
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('régression #240 : le 2 décembre, l\'année calendaire s\'arrête hier (1 décembre) et annonce le 31 décembre', () => {
    vi.setSystemTime(new Date(2026, 11, 2, 10, 0, 0))
    useDatePreferencesStore.setState({ preset: 'calendar', customDate: { day: 1, month: 1 } })
    renderSettings()

    expect(preview()).toHaveTextContent('Du 1 janvier 2026 au 1 décembre 2026 (hier)')
    expect(preview()).toHaveTextContent(/Période complète : jusqu.au 31 décembre 2026/)
  })

  it('année Tempo : la période complète va jusqu\'au 31 août suivant, et suit le changement de période', () => {
    vi.setSystemTime(new Date(2026, 11, 2, 10, 0, 0))
    renderSettings()

    expect(preview()).toHaveTextContent('Du 1 septembre 2026 au 1 décembre 2026 (hier)')
    expect(preview()).toHaveTextContent(/Période complète : jusqu.au 31 août 2027/)

    fireEvent.click(screen.getByRole('button', { name: /Année calendaire/ }))

    expect(preview()).toHaveTextContent(/Période complète : jusqu.au 31 décembre 2026/)
    expect(preview()).not.toHaveTextContent('31 août 2027')
  })

  it('date personnalisée 13/10 : le 6 octobre, la période démarre en 2025 et se termine le 12 octobre 2026', () => {
    vi.setSystemTime(new Date(2026, 9, 6, 10, 0, 0))
    useDatePreferencesStore.setState({ preset: 'custom', customDate: { day: 13, month: 10 } })
    renderSettings()

    expect(preview()).toHaveTextContent('Du 13 octobre 2025 au 5 octobre 2026 (hier)')
    expect(preview()).toHaveTextContent(/Période complète : jusqu.au 12 octobre 2026/)
  })

  it('année glissante : « (hier) » mais pas de ligne « Période complète » (la période est déjà complète)', () => {
    vi.setSystemTime(new Date(2026, 11, 2, 10, 0, 0))
    useDatePreferencesStore.setState({ preset: 'rolling', customDate: { day: 1, month: 1 } })
    renderSettings()

    // Même début que les pages (MED-38) : lendemain de la même date un an avant, 365 jours
    expect(preview()).toHaveTextContent('Du 2 décembre 2025 au 1 décembre 2026 (hier)')
    expect(screen.queryByText(/Période complète/)).not.toBeInTheDocument()
  })

  it('année calendaire le 1er janvier : la période se termine hier (31 décembre), pas de ligne « Période complète »', () => {
    vi.setSystemTime(new Date(2027, 0, 1, 10, 0, 0))
    useDatePreferencesStore.setState({ preset: 'calendar', customDate: { day: 1, month: 1 } })
    renderSettings()

    expect(preview()).toHaveTextContent('Du 1 janvier 2026 au 31 décembre 2026 (hier)')
    expect(screen.queryByText(/Période complète/)).not.toBeInTheDocument()
  })
})
