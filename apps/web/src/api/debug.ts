/**
 * Rapport de debug et partage avec un administrateur (MED-251, mode client).
 * Le rapport est masqué par le backend du client avant d'arriver ici.
 */

import { apiClient } from './client'

interface Reponse<T> {
  success: boolean
  data?: T
  error?: { code: string; message: string }
}

export const debugApi = {
  /** Rapport masqué : versions, environnement, synchros, exports, dernières erreurs. */
  getReport: (): Promise<Reponse<{ text: string }>> => apiClient.get<{ text: string }>('debug/report'),

  /** État du partage des données avec les administrateurs de la passerelle. */
  getAdminSharing: (): Promise<Reponse<{ enabled: boolean }>> =>
    apiClient.get<{ enabled: boolean }>('accounts/admin-sharing'),

  /** Amène le partage à l'état voulu ; rend l'état réel de la passerelle. */
  setAdminSharing: (enabled: boolean): Promise<Reponse<{ enabled: boolean }>> =>
    apiClient.put<{ enabled: boolean }>('accounts/admin-sharing', { enabled }),
}
