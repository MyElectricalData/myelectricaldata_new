// Copie du catalogue d'offres depuis le simulateur (MED-264, issue #286) : en mode client,
// un premier accès au simulateur sans catalogue local le copie depuis la passerelle,
// comme le Dashboard. La route sync/* n'existe pas en mode serveur.

/**
 * Demande la copie uniquement en mode client, après chargement, si les offres ou les fournisseurs
 * sont absents et qu'aucune demande n'a encore été faite pendant cette visite.
 */
export function shouldSyncOfferCatalog(state: {
  isClientMode: boolean
  offersCount: number
  providersCount: number
  loading: boolean
  alreadyRequested: boolean
}): boolean {
  if (!state.isClientMode || state.loading || state.alreadyRequested) return false
  return state.offersCount === 0 || state.providersCount === 0
}
