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

  // Lien d'abord (choix MED-185) : c'est l'ordre de tous les lecteurs (page Production, PageHeader, Bilan), qui
  // passent tous par cette fonction (MED-198). Un PDL à la fois producteur et lié lit donc la production du PDL lié.
  if (selected.linked_production_pdl_id) {
    const linked = allPdls.find((p) => p.id === selected.linked_production_pdl_id)
    if (linked) return linked.usage_point_id
  }
  return selected.has_production ? selected.usage_point_id : null
}

/**
 * UUID (`id`) des PDL de production liés à un PDL de consommation. `linked_production_pdl_id` porte l'`id`, jamais
 * l'usage_point_id : la comparaison se fait donc toujours sur `p.id` (MED-198, la page Production comparait à
 * l'usage_point_id et ne masquait jamais un PDL de production lié).
 */
export function linkedProductionPdlIds(pdls: PDL[]): Set<string> {
  return new Set(
    pdls
      .filter((p) => p.has_consumption && p.linked_production_pdl_id)
      .map((p) => p.linked_production_pdl_id as string),
  )
}

/**
 * PDL proposés par la page Production (spec 03-production.md) : d'abord les PDL de consommation actifs liés à une
 * production, puis les PDL de production actifs qui ne sont liés à aucune consommation. Un PDL à la fois producteur
 * et lié n'apparaît qu'une fois, dans le premier groupe.
 */
export function productionPagePdls(pdls: PDL[]): PDL[] {
  const linkedIds = linkedProductionPdlIds(pdls)
  const consumptionWithProduction = pdls.filter((p) => p.has_consumption && p.is_active && p.linked_production_pdl_id)
  const listed = new Set(consumptionWithProduction.map((p) => p.id))
  const standaloneProduction = pdls.filter(
    (p) => p.is_active !== false && p.has_production === true && !linkedIds.has(p.id) && !listed.has(p.id),
  )
  return [...consumptionWithProduction, ...standaloneProduction]
}
