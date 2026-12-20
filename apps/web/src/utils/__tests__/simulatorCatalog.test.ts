import { describe, it, expect } from 'vitest'
import { shouldSyncOfferCatalog } from '../simulatorCatalog'

describe('Copie du catalogue des offres', () => {
  const emptyCatalog = {
    isClientMode: true,
    offersCount: 0,
    providersCount: 0,
    loading: false,
    alreadyRequested: false,
  }

  it('ignore le catalogue vide en mode serveur', () => {
    expect(shouldSyncOfferCatalog({ ...emptyCatalog, isClientMode: false })).toBe(false)
  })

  it('attend la fin du chargement', () => {
    expect(shouldSyncOfferCatalog({ ...emptyCatalog, loading: true })).toBe(false)
  })

  it('évite une deuxième demande pendant la même visite', () => {
    expect(shouldSyncOfferCatalog({ ...emptyCatalog, alreadyRequested: true })).toBe(false)
  })

  it('laisse un catalogue rempli en place', () => {
    expect(shouldSyncOfferCatalog({ ...emptyCatalog, offersCount: 5, providersCount: 2 })).toBe(false)
  })

  it.each([
    { offersCount: 0, providersCount: 0 },
    { offersCount: 0, providersCount: 2 },
    { offersCount: 5, providersCount: 0 },
  ])('demande la copie avec $offersCount offres et $providersCount fournisseurs', counts => {
    expect(shouldSyncOfferCatalog({ ...emptyCatalog, ...counts })).toBe(true)
  })
})
