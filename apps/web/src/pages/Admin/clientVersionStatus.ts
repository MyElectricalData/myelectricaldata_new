// MED-249 : statut d'une version de client face à la version de la passerelle (Users et Dashboard)
export interface ClientVersionStatusInput {
  up_to_date: boolean
  ambiguous: boolean
  // Faux hors MyElectricalData-Client : le numéro est celui de l'outil (Home Assistant, scripts), pas de la passerelle
  comparable?: boolean
}

export type ClientVersionState = 'ambiguous' | 'not_comparable' | 'up_to_date' | 'obsolete'

// Un seul classement pour la pastille et pour le filtre de la page Utilisateurs
export function clientVersionState(c: ClientVersionStatusInput): ClientVersionState {
  if (c.ambiguous) return 'ambiguous'
  if (c.comparable === false) return 'not_comparable'
  return c.up_to_date ? 'up_to_date' : 'obsolete'
}

// Filtre « Client » de la page Utilisateurs : tous, sans client, ou au moins un client dans l'état voulu
export type ClientFilter = 'all' | 'obsolete' | 'ambiguous' | 'to_update' | 'up_to_date' | 'none'

export function matchesClientFilter(clients: ClientVersionStatusInput[] | undefined, filter: ClientFilter): boolean {
  if (filter === 'all') return true
  const states = (clients ?? []).map(clientVersionState)
  if (filter === 'none') return states.length === 0
  if (filter === 'to_update') return states.includes('obsolete') || states.includes('ambiguous')
  return states.includes(filter)
}

export function clientVersionStatus(c: ClientVersionStatusInput): { label: string; dotClass: string } {
  switch (clientVersionState(c)) {
    case 'ambiguous':
      return { label: 'Version indéterminée entre 1.9.0 et 2.0.0, à mettre à jour', dotClass: 'bg-gray-400' }
    case 'not_comparable':
      return { label: 'Non comparable à la version de la passerelle', dotClass: 'bg-gray-400' }
    case 'up_to_date':
      return { label: 'Version à jour', dotClass: 'bg-green-500' }
    default:
      return { label: 'Version obsolète', dotClass: 'bg-amber-500' }
  }
}
