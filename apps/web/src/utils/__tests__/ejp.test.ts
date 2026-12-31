// @ts-expect-error @types/node n'est pas une dépendance du front
import { readFileSync } from 'node:fs'
// @ts-expect-error Même dépendance pour node:path
import { resolve } from 'node:path'
import { expect, it } from 'vitest'
import { ejpOffpeakRanges, isEjpTariff } from '../ejp'
import { offpeakFraction, type OffpeakRange } from '../offpeakHours'

declare const process: { cwd(): string }

interface CasEjp {
  name: string
  calendar: Record<string, boolean>
  day: string
  hour: number
  minute: number
  duration: number
  normal_share: number | null
}

const fichier = resolve(process.cwd(), '../api/tests/fixtures/ejp_rule.json')
const cas: CasEjp[] = JSON.parse(readFileSync(fichier, 'utf8'))

it.each(cas)('$name', ({ calendar, day, hour, minute, duration, normal_share }) => {
  const plages: OffpeakRange[] | null = ejpOffpeakRanges(day, new Map(Object.entries(calendar)))
  const part = plages === null ? null : offpeakFraction(hour, minute, duration, plages)
  expect(part).toBe(normal_share)
})

it.each([
  { option: 'EJP', offer: null, attendu: true },
  { option: 'HC_HP', offer: { offer_type: 'EJP' }, attendu: true },
  { option: 'EJP', offer: { offer_type: 'HC_HP' }, attendu: false },
  // Prix unique du catalogue : la répartition du compteur reste, comme dans les exports
  { option: 'EJP', offer: { offer_type: 'BASE' }, attendu: true },
  { option: 'EJP', offer: { offer_type: 'BASE', provider_id: 'custom-offers' }, attendu: false },
  { option: 'HC_HP', offer: { offer_type: 'BASE' }, attendu: false },
  { option: undefined, offer: undefined, attendu: false },
])('option $option et offre $offer : EJP $attendu', ({ option, offer, attendu }) => {
  expect(isEjpTariff(option, offer)).toBe(attendu)
})
