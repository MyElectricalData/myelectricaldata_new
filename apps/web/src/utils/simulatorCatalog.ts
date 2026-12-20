/**
 * Demande la copie uniquement en mode client, après chargement, si les offres ou les fournisseurs
 * sont absents et qu'aucune demande n'a encore été faite pendant cette visite.
 */
export function shouldSyncOfferCatalog(_state: {
  isClientMode: boolean
  offersCount: number
  providersCount: number
  loading: boolean
  alreadyRequested: boolean
}): boolean {
  throw new Error('MED-264 : a implementer')
}
