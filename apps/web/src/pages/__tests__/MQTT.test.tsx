import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { exportApi } from '@/api/export'
import type { ExportConfig, MQTTConfig } from '@/api/export'
import MQTT from '../MQTT'

vi.mock('@/api/export', () => ({
  exportApi: {
    listConfigs: vi.fn(),
    getConfig: vi.fn(),
    updateConfig: vi.fn(),
    createConfig: vi.fn(),
    testConfig: vi.fn(),
    runExport: vi.fn(),
    readMetrics: vi.fn(),
  },
}))
vi.mock('@/stores/notificationStore', () => ({ toast: { success: vi.fn(), error: vi.fn() } }))

const mqttConfig: MQTTConfig = {
  broker: 'mqtt.example.com', port: 8883, use_tls: true,
  topic_prefix: 'maison', qos: 1, retain: true,
}
const config: ExportConfig = {
  id: 'mqtt-1', name: 'MQTT', export_type: 'mqtt', config: mqttConfig,
  is_enabled: true, export_consumption: true, export_production: true,
  export_detailed: true, export_interval_minutes: 30, export_count: 7,
}

const TIMESTAMP = '2026-12-04T00:00:00Z'
const ok = <T,>(data: T) => ({ success: true as const, data, timestamp: TIMESTAMP })

function afficherPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  render(<QueryClientProvider client={client}><MQTT /></QueryClientProvider>)
}

async function ouvrirNouvelleConfiguration() {
  afficherPage()
  fireEvent.click(await screen.findByRole('button', { name: 'Configurer MQTT' }))
  expect(screen.getByRole('button', { name: 'Enregistrer' })).toBeInTheDocument()
}

function apercuTopics() {
  const titre = screen.getByRole('heading', { name: 'Structure des topics' })
  return titre.parentElement!
}

function verifierOptionsAbsentes(corps: object) {
  expect(corps).not.toHaveProperty('export_consumption')
  expect(corps).not.toHaveProperty('export_production')
  expect(corps).not.toHaveProperty('export_detailed')
}

beforeEach(() => {
  vi.resetAllMocks()
  vi.mocked(exportApi.listConfigs).mockResolvedValue(ok({ configs: [], count: 0 }))
  vi.mocked(exportApi.getConfig).mockResolvedValue(ok(config))
  vi.mocked(exportApi.updateConfig).mockResolvedValue(ok({ id: config.id, name: 'MQTT', export_type: 'mqtt', is_enabled: true, message: 'OK' }))
  vi.mocked(exportApi.createConfig).mockResolvedValue(ok({ id: config.id, name: 'MQTT', export_type: 'mqtt', is_enabled: true, message: 'OK' }))
})

function avecConfigurationExistante() {
  vi.mocked(exportApi.listConfigs).mockResolvedValue(ok({ configs: [config], count: 1 }))
}

describe('Configuration MQTT', () => {
  it('présente exactement les dix topics publiés et aucun ancien topic', async () => {
    await ouvrirNouvelleConfiguration()
    const chemins = [
      '<pdl>/consumption/stats', '<pdl>/production/stats', '<pdl>/power/stats',
      'tempo/today', 'tempo/tomorrow', 'tempo/remaining',
      'zen_flex/today', 'zen_flex/tomorrow', 'ecowatt/today', 'status',
    ]
    const lignes = Array.from(apercuTopics().querySelectorAll('p'), p => p.textContent?.trim().split(/\s/)[0])
    expect(lignes.sort()).toEqual(chemins.map(chemin => `myelectricaldata/${chemin}`).sort())
    for (const ancien of ['consumption/daily', 'consumption/detailed', 'production/daily']) {
      expect(document.body).not.toHaveTextContent(ancien)
    }
  })

  it('actualise le préfixe dans tous les topics et dans l’exemple', async () => {
    await ouvrirNouvelleConfiguration()
    fireEvent.change(screen.getByPlaceholderText('myelectricaldata'), { target: { value: 'maison' } })
    const lignes = Array.from(apercuTopics().querySelectorAll('p'))
    expect(lignes.length).toBe(10)
    for (const ligne of lignes) expect(ligne.textContent).toMatch(/^maison\//)
    expect(screen.getByText((_, element) => element?.tagName === 'P' && element.textContent === 'Exemple: maison/12345678901234/consumption/stats')).toBeInTheDocument()
  })

  it('retire les options de données et conserve les cases TLS et Retain', async () => {
    await ouvrirNouvelleConfiguration()
    expect(screen.getByRole('checkbox', { name: /TLS/i })).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: /Retain/i })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: /Donn[eé]es [aà] exporter/i })).not.toBeInTheDocument()
    for (const nom of [/Consommation/i, /Production/i, /Donn[eé]es d[eé]taill[eé]es/i]) {
      expect(screen.queryByRole('checkbox', { name: nom })).not.toBeInTheDocument()
    }
  })

  it('conserve les badges TLS, Retain et exports sans badges de données', async () => {
    avecConfigurationExistante()
    afficherPage()
    const tls = await screen.findByText('TLS', { exact: true })
    const badges = within(tls.parentElement!)
    expect(badges.getByText('Retain', { exact: true })).toBeInTheDocument()
    expect(badges.getByText('7 exports', { exact: true })).toBeInTheDocument()
    for (const nom of ['Consommation', 'Production', 'Donnees detaillees']) {
      expect(badges.queryByText(nom, { exact: true })).not.toBeInTheDocument()
    }
  })

  it('met à jour la configuration sans les options de données', async () => {
    avecConfigurationExistante()
    afficherPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Configurer' }))
    await waitFor(() => expect(screen.getByPlaceholderText('mqtt.example.com')).toHaveValue('mqtt.example.com'))
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(exportApi.updateConfig).toHaveBeenCalledTimes(1))
    const [id, corps] = vi.mocked(exportApi.updateConfig).mock.calls[0]
    expect(id).toBe(config.id)
    expect(corps).toEqual(expect.objectContaining({ config: mqttConfig, is_enabled: true, export_interval_minutes: 30 }))
    verifierOptionsAbsentes(corps)
  })

  it('crée la configuration sans les options de données', async () => {
    await ouvrirNouvelleConfiguration()
    fireEvent.change(screen.getByPlaceholderText('mqtt.example.com'), { target: { value: 'broker.local' } })
    fireEvent.click(screen.getByRole('button', { name: 'Enregistrer' }))
    await waitFor(() => expect(exportApi.createConfig).toHaveBeenCalledTimes(1))
    const [corps] = vi.mocked(exportApi.createConfig).mock.calls[0]
    expect(corps).toEqual(expect.objectContaining({ name: 'MQTT', export_type: 'mqtt', config: expect.objectContaining({ broker: 'broker.local' }) }))
    verifierOptionsAbsentes(corps)
  })
})
