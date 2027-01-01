// Groupe d'offres en cours de création

import { parisToday } from '@/utils/offerDates'
import type { NewGroup } from '../types'

export const createEmptyGroup = (): NewGroup => (
  { name: '', validFrom: parisToday(), validTo: '', powers: [{ power: 0, fields: {} }] }
)

/** Groupe sans nom, puissance ni prix : rien à perdre ni à envoyer. */
export const isBlankGroup = (group: NewGroup): boolean =>
  !group.name.trim() && group.powers.every(p => !p.power && Object.values(p.fields).every(value => !value))
