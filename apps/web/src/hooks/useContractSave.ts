import { useCallback, useEffect, useRef } from 'react'
import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { pdlApi, type ContractField, type ContractPatch } from '@/api/pdl'
import type { PDL } from '@/types/api'
import { SEASONS_KEY } from '@/utils/offpeakHours'

/**
 * Saisie à enregistrer. Saisons et jours entièrement HC (`extras`) : en mode serveur, ils partent avec les plages
 * enregistrées au moment de l'envoi, que l'API effacerait sans elles. En mode client ils partent seuls : l'API y
 * joint les plages de la passerelle, alors que celles de cet onglet peuvent dater (modifiées dans un autre).
 */
export type ContractChange =
  | { subscribed_power: number }
  | { ranges: string[] }
  | { extras: Record<string, unknown> }
  | { keep: ContractField[] }

function toPatch(change: ContractChange, savedOffpeak: unknown, isClientMode: boolean): ContractPatch {
  if ('subscribed_power' in change || 'keep' in change) return change
  if ('ranges' in change) return { offpeak_hours: change.ranges }
  if (isClientMode) return { offpeak_hours: change.extras }
  const saved = Array.isArray(savedOffpeak) ? { ranges: savedOffpeak } : (savedOffpeak as Record<string, unknown>) || {}
  // « seasons » n'est envoyée que si elle change : absente, le serveur garde les saisons enregistrées
  const kept = Object.fromEntries(Object.entries(saved).filter(([key]) => key !== SEASONS_KEY))
  return { offpeak_hours: { ...kept, ...change.extras } }
}

const mutationKey = (pdlId: string) => ['pdl-contract', pdlId]

/**
 * Enregistre le contrat d'un PDL (puissance, plages, saisons, jours entièrement HC). Une seule file par PDL,
 * partagée par la carte et l'éditeur de saisons : en mode client chaque envoi attend la passerelle, deux envois
 * croisés pourraient s'écraser. La promesse est rejetée quand la saisie n'est pas enregistrée.
 */
export function useContractSave(
  pdlId: string,
  offpeakHours: unknown,
  isClientMode: boolean,
): (change: ContractChange) => Promise<unknown> {
  const queryClient = useQueryClient()
  const offpeakRef = useRef(offpeakHours)
  useEffect(() => { offpeakRef.current = offpeakHours }, [offpeakHours])

  const { mutateAsync } = useMutation({
    mutationKey: mutationKey(pdlId),
    scope: { id: `pdl-contract-${pdlId}` },
    // Hors connexion : échec affiché tout de suite, au lieu d'une saisie envoyée plus tard sans prévenir
    networkMode: 'always',
    mutationFn: async (change: ContractChange) => {
      const cached = queryClient.getQueryData<PDL[]>(['pdls'])
      const known = Array.isArray(cached) ? cached.find((p) => p.id === pdlId) : undefined
      const savedOffpeak = known ? known.offpeak_hours : offpeakRef.current
      const response = await pdlApi.updateContract(pdlId, toPatch(change, savedOffpeak, isClientMode))
      if (response.success === false) throw new Error(response.error?.message || 'Contrat non enregistré')
      return response.data
    },
    onSuccess: (saved) => {
      // Contrat confirmé rendu visible aussitôt : l'envoi suivant de la file part de lui, sans attendre la relecture
      if (saved && 'offpeak_hours' in saved && 'subscribed_power' in saved) {
        const { offpeak_hours, subscribed_power, contract_sources } = saved
        const contract = { offpeak_hours, subscribed_power, contract_sources }
        queryClient.setQueryData<PDL[]>(['pdls'], (pdls) =>
          Array.isArray(pdls) ? pdls.map((p) => (p.id === pdlId ? { ...p, ...contract } : p)) : pdls)
      }
      queryClient.invalidateQueries({ queryKey: ['pdls'] })
      queryClient.invalidateQueries({ queryKey: ['pdl'] })
    },
  })
  return useCallback((change: ContractChange) => mutateAsync(change), [mutateAsync])
}

/** Un enregistrement du contrat de ce PDL est en cours ou attend son tour */
export function useIsContractSaving(pdlId: string): boolean {
  return useIsMutating({ mutationKey: mutationKey(pdlId) }) > 0
}

/** Raison donnée par le serveur (`detail`, en français), sinon le message de repli */
export function contractErrorMessage(error: unknown, fallback: string): string {
  const detail = isAxiosError(error) ? error.response?.data?.detail : undefined
  return typeof detail === 'string' && detail ? detail : fallback
}
