import { useEffect, useState } from 'react'
import { useQueryClient, type QueryClient } from '@tanstack/react-query'
import type { APIResponse, EnedisMeasure } from '@/types/api'

export type DetailCacheResponse = APIResponse<EnedisMeasure> | null | undefined

/** Préfixes des clés de courbe de charge : [prefix, pdl, ...] */
export type DetailCachePrefix = 'consumptionDetail' | 'productionDetail'

/** `exact` : ne lire que la clé [prefix, pdl] (production : une seule clé écrite) ; sinon toutes les [prefix, pdl, ...] */
export interface DetailCacheOptions {
  exact?: boolean
}

// Requêtes du cache du PDL : par préfixe (consommation, comme le calcul des coûts) ou la clé exacte
const readDetailResponses = (
  queryClient: QueryClient,
  prefix: DetailCachePrefix,
  pdl: string | null,
  exact: boolean,
): DetailCacheResponse[] => {
  if (!pdl) return []
  return queryClient
    .getQueryCache()
    .findAll({ queryKey: [prefix, pdl], exact })
    .map((query) => query.state.data as DetailCacheResponse)
}

// Garde l'instantané précédent si aucune donnée n'a changé (début de fetch, invalidation) : pas de recalcul inutile
const sameResponses = (a: DetailCacheResponse[], b: DetailCacheResponse[]) =>
  a.length === b.length && a.every((response, i) => response === b[i])

/**
 * Relevés détaillés (courbe de charge) du PDL présents dans le cache React Query, tenus à jour par un abonnement
 * au cache (MED-181, généralisé à la production par MED-185). Remplace les sondages bornés des pages : un
 * « Récupérer » lancé n'importe quand, et chaque lot d'une récupération progressive, renvoient un nouvel
 * instantané ; un removeQueries le vide.
 */
export function useDetailCache(
  prefix: DetailCachePrefix,
  pdl: string | null,
  { exact = false }: DetailCacheOptions = {},
): DetailCacheResponse[] {
  const queryClient = useQueryClient()
  // L'instantané porte sa clé : au changement de PDL, aucun rendu ne doit exposer les relevés du précédent
  const [snapshot, setSnapshot] = useState(() => ({
    prefix,
    pdl,
    responses: readDetailResponses(queryClient, prefix, pdl, exact),
  }))

  useEffect(() => {
    const refresh = () => {
      const next = readDetailResponses(queryClient, prefix, pdl, exact)
      setSnapshot((prev) =>
        prev.prefix === prefix && prev.pdl === pdl && sameResponses(prev.responses, next)
          ? prev
          : { prefix, pdl, responses: next }
      )
    }
    // S'abonner AVANT de lire : un lot écrit entre la lecture et l'abonnement serait perdu
    const unsubscribe = queryClient.getQueryCache().subscribe((event) => {
      // « added » : la restauration du cache persisté (hydrate) construit la requête avec ses données et
      // n'émet rien d'autre. Sans données (observateur monté), l'ajout ne change rien : l'« updated » suivra.
      const relevant =
        event.type === 'updated' ||
        event.type === 'removed' ||
        (event.type === 'added' && event.query.state.data !== undefined)
      if (!relevant) return
      const key = event.query.queryKey
      if (key[0] !== prefix || key[1] !== pdl || (exact && key.length !== 2)) return
      refresh()
    })
    refresh()
    return unsubscribe
  }, [queryClient, prefix, pdl, exact])

  // Clé changée dans ce rendu, effet pas encore passé : relire le cache plutôt que rendre l'ancien instantané
  return snapshot.prefix === prefix && snapshot.pdl === pdl
    ? snapshot.responses
    : readDetailResponses(queryClient, prefix, pdl, exact)
}
