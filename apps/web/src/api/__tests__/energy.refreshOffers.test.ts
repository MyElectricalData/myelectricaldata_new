import { expect, it, vi } from 'vitest'

const { post } = vi.hoisted(() => ({ post: vi.fn() }))
vi.mock('../client', () => ({ apiClient: { post } }))

import { energyApi } from '../energy'

it('encode le fournisseur dans l’URL et envoie les choix dans le corps du POST', async () => {
  const choix = { fingerprint: 'grille-42', create: ['cle-brise'], close: ['tarif-dune'] }
  post.mockResolvedValue({ success: true, data: {} })

  const refreshOffers: (nom: string, selection: typeof choix) => Promise<unknown> = energyApi.refreshOffers
  await refreshOffers('Priméo Énergie', choix)

  expect(post).toHaveBeenCalledTimes(1)
  expect(post).toHaveBeenCalledWith('admin/offers/refresh?provider=Prim%C3%A9o%20%C3%89nergie', choix)
})
