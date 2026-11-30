import { queryOptions } from '@tanstack/react-query'
import { exportApi } from './export'

/**
 * Clé du cache des configurations d'export (Home Assistant, MQTT, VictoriaMetrics).
 *
 * `main.tsx` exclut aussi cette clé de la persistance IndexedDB (#213) : si elle change,
 * mettre à jour `shouldDehydrateQuery` en même temps.
 */
export const exportConfigsQueryKey = ['export-configs'] as const

/**
 * Configurations d'export de l'utilisateur.
 *
 * Définition unique de cette entrée de cache : les trois pages d'export (Home Assistant, MQTT,
 * VictoriaMetrics) lisent la même clé, elles passent donc toutes par ici (même règle que
 * `energyQueries.ts`, MED-67).
 *
 * `staleTime: 0` : la configuration peut avoir changé côté serveur (autre onglet, autre appareil,
 * export supprimé), elle est donc toujours relue à l'ouverture de la page, malgré le `staleTime`
 * global de 24 h du `QueryClient` (#213).
 */
export const exportConfigsQueryOptions = () =>
  queryOptions({
    queryKey: exportConfigsQueryKey,
    queryFn: () => exportApi.listConfigs(),
    staleTime: 0,
  })
