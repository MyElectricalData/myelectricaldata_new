import { expect, it, vi } from 'vitest'
import { screen, within } from '@testing-library/react'
import { apiClient } from '@/api/client'
import { ejp, nuit, offresIndependantes, saisonniere, simuler } from '@/test/simulatorPage'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

const unique = offresIndependantes.find(offre => offre.offer_type === 'BASE')!
const pointe = { ...saisonniere, id: 'pointe', name: 'Saisons et pointe', peak_day_price: 0.5 }
const horsClassement = () => screen.getByTestId('simulator-unpriceable')

// Jours simulés : du 16 mars au 19 avril 2026, veille comprise pour la première nuit
const calendrier = (jourEjp?: string, absent?: string) => Array.from({ length: 36 }, (_, i) =>
  new Date(Date.UTC(2026, 2, 15 + i)).toISOString().slice(0, 10))
  .filter(date => date !== absent)
  .map(date => ({ date, is_peak: date === jourEjp }))

const kwhDePointe = (texte: string) => Number(/Heures de pointe \(1 jour EJP\)\s*(\d+) kWh/.exec(texte)?.[1])

it('chiffre l’EJP sur le calendrier d’EDF, sans dépendre des couleurs Tempo', async () => {
  const page = await simuler(nuit, [ejp, pointe, unique], 30, { reponses: { 'tempo/days': [], 'ejp/days': calendrier('2026-03-18') } })
  const texte = page.deplier(ejp).getAllByText(/Heures de pointe \(1 jour EJP\)/)[0].closest('div.space-y-2')!.textContent!
  // Puissances du jeu de test, du 18/03 7 h au 19/03 1 h
  const watts = (jour: number, i: number) => {
    const heure = Math.floor(i / 2)
    return 1000 + ((jour * 179 + i * 307) % 1600) + (heure >= 20 || heure < 4 ? 3500 : 0)
  }
  let attendu = 0
  for (let i = 14; i < 48; i++) attendu += watts(2, i) / 2000
  for (let i = 0; i < 2; i++) attendu += watts(3, i) / 2000
  expect(kwhDePointe(texte)).toBe(Number(attendu.toFixed(0)))
  // Pointe Mobile suit toujours les jours rouges Tempo, ici absents
  expect(within(horsClassement()).getByText(/Saisons et pointe/)).toBeTruthy()
  expect(within(horsClassement()).queryByText(/Effacement/)).toBeNull()
})

it('écarte l’EJP du classement dès qu’un jour d’hiver manque au calendrier', async () => {
  await simuler(nuit, [ejp, pointe, unique], 30, { reponses: { 'ejp/days': calendrier(undefined, '2026-03-20') } })
  // Le 21 dépend du 20 de 0 h à 1 h
  expect(horsClassement().textContent).toContain('non chiffrable (2 jours hors calendrier EJP)')
  expect(within(horsClassement()).queryByText(/Saisons et pointe/)).toBeNull()
})

it('ne demande pas le calendrier sans offre EJP', async () => {
  await simuler(nuit, [unique])
  expect(apiClient.get).not.toHaveBeenCalledWith('ejp/days')
})
