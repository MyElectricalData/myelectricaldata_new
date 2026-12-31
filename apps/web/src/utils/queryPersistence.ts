import type { Query } from '@tanstack/react-query'

/** Requêtes jamais gardées dans IndexedDB (cache persistant de 7 jours) : elles doivent venir du serveur. */
const NEVER_PERSISTED = new Set<unknown>([
  // Session
  'user',
  'admin-users',
  // La liste des PDL change souvent (consentement, ajout, suppression)
  'pdls',
  // Après une réinstallation (base neuve), l'ancienne configuration restait affichée et son identifiant donnait
  // des 404 (enregistrement, test et lancement des exports Home Assistant, MQTT, VictoriaMetrics)
  'export-configs',
  // Changent à chaque lecture des fournisseurs
  'energy-providers',
  'energy-offers',
  'energy-providers-with-scrapers',
  'sync-status',
  // Un message retiré par la passerelle resterait affiché jusqu'à 7 jours (MED-317)
  'announcements',
  'admin-announcements',
  'admin-announcements-audience',
])

export function shouldPersistQuery(query: Query): boolean {
  const key = query.queryKey[0]
  if (NEVER_PERSISTED.has(key)) return false
  // Courbes (~3 Mo par requête) : gardées dès qu'il y a des données, même si la dernière relecture a échoué
  if (key === 'consumptionDetail' || key === 'productionDetail') return query.state.data != null
  return query.state.status === 'success'
}
