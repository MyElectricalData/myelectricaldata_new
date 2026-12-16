// MED-249 : statut d'une version de client face à la version de la passerelle (Users et Dashboard)
export interface ClientVersionStatusInput {
  up_to_date: boolean
  ambiguous: boolean
  // Faux hors MyElectricalData-Client : le numéro est celui de l'outil (Home Assistant, scripts), pas de la passerelle
  comparable?: boolean
}

export function clientVersionStatus(c: ClientVersionStatusInput): { label: string; dotClass: string } {
  if (c.ambiguous) return { label: 'Version indéterminée entre 1.9.0 et 2.0.0, à mettre à jour', dotClass: 'bg-gray-400' }
  if (c.comparable === false) return { label: 'Non comparable à la version de la passerelle', dotClass: 'bg-gray-400' }
  return c.up_to_date
    ? { label: 'Version à jour', dotClass: 'bg-green-500' }
    : { label: 'Version obsolète', dotClass: 'bg-amber-500' }
}
