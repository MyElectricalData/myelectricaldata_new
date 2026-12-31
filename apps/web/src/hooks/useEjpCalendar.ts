import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { ejpDaysQueryOptions } from '@/api/ejp'
import { buildEjpCalendar, type EjpCalendar } from '@/utils/ejp'

/**
 * Calendrier EJP : undefined pour un PDL qui n'est pas en EJP, null tant que la réponse n'est pas arrivée (rien à
 * calculer ni à signaler). Requête en échec : calendrier vide, tous les jours d'hiver sont alors signalés inconnus.
 */
export function useEjpCalendar(isEjp: boolean): EjpCalendar | null | undefined {
  const { data, isPending } = useQuery({ ...ejpDaysQueryOptions(), enabled: isEjp })
  return useMemo(() => {
    if (!isEjp) return undefined
    if (isPending) return null
    return buildEjpCalendar(data?.success && Array.isArray(data.data) ? data.data : [])
  }, [isEjp, isPending, data])
}
