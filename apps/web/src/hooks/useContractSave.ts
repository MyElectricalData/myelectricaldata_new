import { useCallback, useEffect, useRef } from 'react'
import { useIsMutating, useMutation, useQueryClient } from '@tanstack/react-query'
import { isAxiosError } from 'axios'
import { pdlApi } from '@/api/pdl'
import type { PDL } from '@/types/api'

export type ContractPatch = Parameters<typeof pdlApi.updateContract>[1]

/** Construit la saisie à partir des heures creuses enregistrées au moment de l'envoi, pas à celui du clic */
type ContractChange = (savedOffpeak: unknown) => ContractPatch

const mutationKey = (pdlId: string) => ['pdl-contract', pdlId]

/**
 * Enregistre le contrat d'un PDL (puissance, plages, saisons, jours entièrement HC). Une seule file par PDL,
 * partagée par la carte et l'éditeur de saisons : en mode client chaque envoi attend la passerelle, deux envois
 * croisés pourraient s'écraser. La promesse est rejetée quand la saisie n'est pas enregistrée.
 */
export function useContractSave(pdlId: string, offpeakHours: unknown): (change: ContractChange) => Promise<unknown> {
  const queryClient = useQueryClient()
  const offpeakRef = useRef(offpeakHours)
  useEffect(() => { offpeakRef.current = offpeakHours }, [offpeakHours])

  const { mutateAsync } = useMutation({
    mutationKey: mutationKey(pdlId),
    scope: { id: `pdl-contract-${pdlId}` },
    mutationFn: async (change: ContractChange) => {
      const cached = queryClient.getQueryData<PDL[]>(['pdls'])
      const known = Array.isArray(cached) ? cached.find((p) => p.id === pdlId) : undefined
      const response = await pdlApi.updateContract(pdlId, change(known ? known.offpeak_hours : offpeakRef.current))
      if (response.success === false) throw new Error(response.error?.message || 'Contrat non enregistré')
      return response.data
    },
    onSuccess: (saved) => {
      // Contrat confirmé rendu visible aussitôt : l'envoi suivant de la file part de lui, sans attendre la relecture
      if (saved && 'offpeak_hours' in saved && 'subscribed_power' in saved) {
        const { offpeak_hours, subscribed_power } = saved
        queryClient.setQueryData<PDL[]>(['pdls'], (pdls) =>
          Array.isArray(pdls) ? pdls.map((p) => (p.id === pdlId ? { ...p, offpeak_hours, subscribed_power } : p)) : pdls)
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
