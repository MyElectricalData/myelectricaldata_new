import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const maintenant = Date.UTC(2026, 11, 30, 12)
const jour = 24 * 60 * 60 * 1000
const annonce = { id: 17, revision: 1, severity: 'info' }

// Le chemin variable reporte la résolution au test, même si le module manque.
const chemin = '@/utils/announcementDismissal'
const charger = () => import(/* @vite-ignore */ chemin)

beforeEach(() => {
  localStorage.clear()
  vi.resetModules()
})

afterEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
})

describe('Fermeture locale des annonces', () => {
  it.each(['info', 'future'])('mémorise définitivement la gravité %s pour cet id et cette révision', async (severity) => {
    const message = { ...annonce, severity }
    const { isDismissible, dismiss, isDismissed } = await charger()
    expect(isDismissible(severity)).toBe(true)
    expect(isDismissed(message, maintenant)).toBe(false)
    dismiss(message, maintenant)
    expect(localStorage.length).toBeGreaterThan(0)

    vi.resetModules()
    const relu = await charger()
    expect(relu.isDismissed(message, maintenant + 365 * jour)).toBe(true)
    expect(relu.isDismissed({ ...message, id: 18 }, maintenant)).toBe(false)
    expect(relu.isDismissed({ ...message, revision: 2 }, maintenant)).toBe(false)
  })

  it('réaffiche un avertissement à sept jours pile, ou dès la révision suivante', async () => {
    const message = { ...annonce, severity: 'warning' }
    const { isDismissible, dismiss, isDismissed } = await charger()
    expect(isDismissible(message.severity)).toBe(true)
    expect(isDismissed(message, maintenant)).toBe(false)
    dismiss(message, maintenant)
    expect(isDismissed(message, maintenant)).toBe(true)
    expect(isDismissed({ ...message, revision: 2 }, maintenant)).toBe(false)
    vi.resetModules()
    const relu = await charger()
    expect(relu.isDismissed(message, maintenant + 7 * jour - 1)).toBe(true)
    expect(relu.isDismissed(message, maintenant + 7 * jour)).toBe(false)
  })

  it('garde la fin de support visible même après une fermeture', async () => {
    const { isDismissible, dismiss, isDismissed } = await charger()
    const message = { ...annonce, severity: 'end_of_support' }
    expect(isDismissible(message.severity)).toBe(false)
    dismiss(annonce, maintenant)
    expect(isDismissed(annonce, maintenant)).toBe(true)
    expect(isDismissed(message, maintenant)).toBe(false)
    dismiss(message, maintenant)
    expect(isDismissed(message, maintenant + 1)).toBe(false)
  })

  it('tolère les erreurs de lecture et d’écriture du stockage', async () => {
    const erreur = () => { throw new Error('Stockage interdit') }
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(erreur)
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(erreur)
    const { dismiss, isDismissed } = await charger()
    expect(isDismissed(annonce, maintenant)).toBe(false)
    expect(() => dismiss(annonce, maintenant)).not.toThrow()
    expect(isDismissed(annonce, maintenant)).toBe(false)
  })
})
