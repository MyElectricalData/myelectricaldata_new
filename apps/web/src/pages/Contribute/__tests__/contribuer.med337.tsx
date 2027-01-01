import { createRef, useImperativeHandle, type ReactNode } from 'react'
import { expect, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { QueryClientProvider } from '@tanstack/react-query'
import { energyApi, type EnergyOffer } from '@/api/energy'
import { useAllOffersState, type AllOffersState } from '../hooks/useAllOffersState'
import { useAIImport } from '../hooks/useAIImport'
import { useOfferSubmission } from '../hooks/useOfferSubmission'
import AIImportPanel from '../components/alloffers/AIImportPanel'
import ConfirmDialog from '../components/alloffers/ConfirmDialog'
import RecapModal from '../components/alloffers/RecapModal'
import { createTestQueryClient } from './test-helpers'

export const offre = (id: string, name: string, power_kva: number, valid_from = '2026-02-05'): EnergyOffer => ({
  id, provider_id: 'p1', name, offer_type: 'BASE', power_kva, valid_from,
  subscription_price: 10 + power_kva, base_price: 0.25, is_active: true,
})

export const grille = (offer_name: string, puissances: number[], valid_from?: string, valid_until?: string) => ({
  offer_name, offer_type: 'BASE', valid_from, valid_until,
  power_variants: puissances.map(power_kva => ({ power_kva, subscription_price: 20 + power_kva, base_price: 0.28 })),
})

export const fichier = (...offers: object[]) => ({ provider_name: 'Enercoop', offers })

export async function monter(enBase: EnergyOffer[], editeur?: (state: AllOffersState) => ReactNode) {
  vi.clearAllMocks()
  const timestamp = '2026-09-01T10:00:00Z'
  vi.mocked(energyApi.getProviders).mockResolvedValue({ success: true, timestamp, data: [{ id: 'p1', name: 'Enercoop' }] })
  vi.mocked(energyApi.getOffers).mockResolvedValue({ success: true, timestamp, data: enBase })
  vi.mocked(energyApi.submitContributionBatch).mockImplementation(async contributions => ({
    success: true, timestamp, data: { created: contributions.length, errors: 0 },
  }))

  const ref = createRef<AllOffersState>()
  function Contribuer() {
    const state = useAllOffersState()
    const { importAIJson } = useAIImport(state)
    const { submitAllModifications, submittingOffers } = useOfferSubmission(state)
    useImperativeHandle(ref, () => state)
    return (
      <>
        {state.isEditMode && editeur?.(state)}
        {/* Garder le résultat lisible même quand l’import ouvre le récapitulatif. */}
        <section aria-label="Import">
          <AIImportPanel state={state} importAIJson={importAIJson} />
        </section>
        <button onClick={state.openRecapModal}>Voir le récapitulatif</button>
        <section aria-label="Récapitulatif">
          <RecapModal state={state} submitAllModifications={submitAllModifications} submittingOffers={submittingOffers} />
        </section>
        {state.confirmDialog && (
          <ConfirmDialog dialog={state.confirmDialog} onClose={() => state.setConfirmDialog(null)} />
        )}
      </>
    )
  }

  render(<QueryClientProvider client={createTestQueryClient()}><Contribuer /></QueryClientProvider>)
  const etat = () => ref.current!
  await waitFor(() => expect(etat().filterOfferType).toBe('BASE'))
  act(() => etat().setIsEditMode(true))

  async function importer(donnees: object) {
    const panneau = within(screen.getByRole('region', { name: 'Import' }))
    fireEvent.change(panneau.getByRole('textbox'), { target: { value: JSON.stringify(donnees) } })
    fireEvent.click(panneau.getByRole('button', { name: 'Importer' }))
    await waitFor(() => expect(etat().aiImportResult).toMatchObject({ success: true }))
    return etat().aiImportResult!
  }

  return { etat, importer }
}

export const recap = () => within(screen.getByRole('region', { name: 'Récapitulatif' }))

export async function soumettre() {
  fireEvent.change(recap().getByPlaceholderText(/grille-tarifaire/), { target: { value: 'https://example.org/grille.pdf' } })
  const bouton = recap().getByRole('button', { name: 'Soumettre' })
  expect(bouton).toBeEnabled()
  await act(async () => { fireEvent.click(bouton) })
}

export async function envoyer() {
  await soumettre()
  expect(energyApi.submitContributionBatch).toHaveBeenCalledTimes(1)
  return vi.mocked(energyApi.submitContributionBatch).mock.calls[0][0]
}
