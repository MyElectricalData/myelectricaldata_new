// MED-198 : prouve la résolution de production et la sélection sans doublon des PDL de la page.
import { describe, it, expect } from 'vitest'
import * as mod from '@/utils/productionPdl'
import type { PDL } from '@/types/api'

const PROD = '99999999999991'
const CONSO = '12345678901234'
const pdl = (fields: Partial<PDL>) => ({ is_active: true, ...fields }) as unknown as PDL
const PROD_ONLY = pdl({ id: 'uuid-prod', usage_point_id: PROD, has_production: true, has_consumption: false })
const CONSO_LINKED = pdl({ id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: false, linked_production_pdl_id: 'uuid-prod' })
const CONSO_PROD_LINKED = pdl({ id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: true, linked_production_pdl_id: 'uuid-prod' })
const CONSO_PROD = pdl({ id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: true })

// Les exports futurs sont appelés séparément pour conserver les tests de résolution exécutables.
const helpers = mod as typeof mod & {
  linkedProductionPdlIds: (pdls: PDL[]) => Set<string>
  productionPagePdls: (pdls: PDL[]) => PDL[]
}

describe('resolveProductionPdl', () => {
  it('retourne null sans sélection', () => expect(mod.resolveProductionPdl(null, [])).toBeNull())
  it('privilégie le lien sur la production propre', () => expect(mod.resolveProductionPdl(CONSO_PROD_LINKED, [PROD_ONLY, CONSO_PROD_LINKED])).toBe(PROD))
  it('utilise la production propre sans lien', () => expect(mod.resolveProductionPdl(CONSO_PROD, [CONSO_PROD])).toBe(CONSO))
  it('retourne null pour un lien non résolu sans production propre', () => expect(mod.resolveProductionPdl(CONSO_LINKED, [CONSO_LINKED])).toBeNull())
})

describe('linkedProductionPdlIds', () => {
  it('identifie le PDL lié par son UUID', () => {
    const ids = helpers.linkedProductionPdlIds([PROD_ONLY, CONSO_LINKED])
    expect(ids.has('uuid-prod')).toBe(true)
    expect(ids.has(PROD)).toBe(false)
  })
})

describe('productionPagePdls', () => {
  it.each([
    ['exclut la production liée', [PROD_ONLY, CONSO_LINKED], [CONSO]],
    ['ne duplique pas la consommation productrice liée', [PROD_ONLY, CONSO_PROD_LINKED], [CONSO]],
    ['conserve la production seule', [PROD_ONLY], [PROD]],
    ['conserve la production propre', [CONSO_PROD], [CONSO]],
    ['exclut les PDL inactifs', [{ ...PROD_ONLY, is_active: false }], []],
    ['place la consommation liée avant une production indépendante', [pdl({ id: 'uuid-autre', usage_point_id: '88888888888888', has_production: true, has_consumption: false }), PROD_ONLY, CONSO_LINKED], [CONSO, '88888888888888']],
  ])('%s', (_label, pdls, expected) => {
    expect(helpers.productionPagePdls(pdls as PDL[]).map(p => p.usage_point_id)).toEqual(expected)
  })
})
