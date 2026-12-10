import type { PDL } from '@/types/api'

/**
 * PDL (usage_point_id) sous lequel vivent les données de production d'un PDL sélectionné : clés
 * ['productionDaily', <pdl>] et ['productionDetail', <pdl>]. Une seule définition, partagée par l'écrivain
 * (useUnifiedDataFetch) et la page Production qui lit ces clés (MED-185) : deux résolutions différentes
 * écrivaient sous un PDL et lisaient sous l'autre.
 *
 * - Le PDL lié passe avant la production propre quand le PDL a les deux.
 * - `linked_production_pdl_id` porte l'UUID (`id`) du PDL de production lié, pas son usage_point_id.
 * - Retourne null quand le PDL n'a aucune production (ni propre, ni lien résolu dans `allPdls`) : l'écrivain ne
 *   récupère alors rien. Le repli « PDL sélectionné » éventuel est l'affaire du lecteur.
 */
export function resolveProductionPdl(selected: PDL | null | undefined, allPdls: PDL[]): string | null {
  if (!selected) return null

  // Lien d'abord (choix MED-185) : c'est l'ordre de tous les lecteurs (page Production, PageHeader, Bilan,
  // ConsumptionKwh). Un PDL à la fois producteur et lié lit donc la production du PDL lié.
  if (selected.linked_production_pdl_id) {
    const linked = allPdls.find((p) => p.id === selected.linked_production_pdl_id)
    if (linked) return linked.usage_point_id
  }
  return selected.has_production ? selected.usage_point_id : null
}
