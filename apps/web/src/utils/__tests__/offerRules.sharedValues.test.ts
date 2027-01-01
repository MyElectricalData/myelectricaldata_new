/**
 * Règles des fournisseurs (week-end, FlexiWatt), page Euro contre exports du client (MED-311).
 *
 * La table apps/api/tests/fixtures/offer_rules_web.json est calculée ici par les modules de la page Euro, et relue par
 * apps/api/tests/unit/test_med311_regles_fournisseur.py : une règle changée d'un seul côté fait échouer un des deux tests.
 * La régénérer après un changement voulu : UPDATE_OFFER_RULES=1 npx vitest run offerRules.sharedValues
 */
// @ts-expect-error : @types/node n'est pas une dépendance du front
import { readFileSync, writeFileSync } from 'node:fs'
// @ts-expect-error : idem
import { resolve } from 'node:path'
import { expect, it } from 'vitest'
import { isOffpeakTime, offpeakRangesResolver, type OffpeakRange } from '../offpeakHours'
import { enercoopOffpeakRanges, isEnercoopTwoSeasonsOffer, seasonalDayPrices, seasonalPeakDays } from '../simulatorSeasonal'
import { weekendDayPrices, weekendOffpeakRanges, weekendRuleOf } from '../simulatorWeekend'

declare const process: { env: Record<string, string | undefined>; cwd(): string }

const TABLE = resolve(process.cwd(), '../api/tests/fixtures/offer_rules_web.json')

const METERS: Record<string, unknown> = {
  '22h-6h': { ranges: ['22:00-06:00'] },
  '1h-7h et 12h-14h': { ranges: ['01:00-07:00', '12:00-14:00'] },
  '23h32-5h32': { ranges: ['23:32-05:32'] },
  'sans plage': null,
  '22h-6h, mercredi coché creux': { ranges: ['22:00-06:00'], full_offpeak_weekdays: [2] },
  // Sans autre plage : heures pleines les autres jours, pas 22h-6h
  'mercredi coché creux, sans plage': { ranges: [], full_offpeak_weekdays: [2] },
  'saisons du compteur': {
    ranges: ['22:00-06:00'],
    seasons: { since: '2025-11-01', winter: ['00:00-06:00', '22:00-24:00'], summer: ['02:00-06:00', '11:00-15:00'] },
  },
  // Une seule saison saisie, sans plage habituelle (MED-318) : avant la date de début et pour l'autre saison, 22h-6h,
  // ou heures pleines dès qu'un jour est coché
  'été seul, sans plage': { ranges: [], seasons: { since: '2026-04-05', summer: ['02:00-06:00', '11:00-15:00'] } },
  'été seul, mercredi coché creux, sans plage': {
    ranges: [],
    full_offpeak_weekdays: [2],
    seasons: { since: '2026-04-05', summer: ['02:00-06:00', '11:00-15:00'] },
  },
  'hiver seul, mercredi coché creux, sans plage': {
    ranges: [],
    full_offpeak_weekdays: [2],
    seasons: { since: '2026-01-15', winter: ['01:00-07:00', '12:00-14:00'] },
  },
}

const WEEKEND_BASE = { base_price: 0.21, base_price_weekend: 0.15 }
const WEEKEND_HC = { hc_price: 0.16, hp_price: 0.23, hc_price_weekend: 0.14, hp_price_weekend: 0.19 }
const NIGHT = { hc_price: 0.17, hp_price: 0.24 }
const SEASONAL = { hc_price_winter: 0.18, hp_price_winter: 0.26, hc_price_summer: 0.12, hp_price_summer: 0.2 }

type Offer = { provider: string; name: string; offer_type: string } & Record<string, string | number>
const OFFERS: Record<string, Offer> = {
  'EDF Zen Week-End': { provider: 'EDF', name: 'Zen Week-End', offer_type: 'BASE_WEEKEND', ...WEEKEND_BASE },
  'EDF Zen Week-End HC/HP': { provider: 'EDF', name: 'Zen Week-End', offer_type: 'HC_WEEKEND', ...WEEKEND_HC },
  'EDF Zen Week-End Plus HC/HP, sans prix de week-end': { provider: 'EDF', name: 'Zen Week-End Plus', offer_type: 'HC_WEEKEND', hc_price: 0.16, hp_price: 0.23 },
  'Engie Happy Week-end': { provider: 'Engie', name: 'Happy Week-end', offer_type: 'BASE_WEEKEND', ...WEEKEND_BASE },
  'Enercoop Nuit & Week-end': { provider: 'Enercoop', name: 'FlexiWatt Nuit & Week-end', offer_type: 'HC_NUIT_WEEKEND', ...NIGHT },
  'OHM Week-end': { provider: 'OHM', name: 'Week-end', offer_type: 'HC_NUIT_WEEKEND', ...NIGHT },
  'Ohm Énergie Week-end': { provider: 'Ohm Énergie', name: 'Week-end', offer_type: 'HC_NUIT_WEEKEND', ...NIGHT },
  'Fournisseur inconnu BASE_WEEKEND': { provider: 'Alterna', name: 'Base week-end', offer_type: 'BASE_WEEKEND', ...WEEKEND_BASE },
  'Fournisseur inconnu HC_WEEKEND': { provider: 'Alterna', name: 'HC week-end', offer_type: 'HC_WEEKEND', ...WEEKEND_HC },
  'Fournisseur inconnu HC_NUIT_WEEKEND': { provider: 'Alterna', name: 'Nuit et week-end', offer_type: 'HC_NUIT_WEEKEND', ...NIGHT },
  'Fournisseur inconnu WEEKEND': { provider: 'Alterna', name: 'Ancien type', offer_type: 'WEEKEND', ...WEEKEND_HC },
  'Enercoop 2 saisons': { provider: 'Enercoop', name: 'FlexiWatt 2 saisons', offer_type: 'SEASONAL', ...SEASONAL },
  'Enercoop 2 saisons, ancien libellé': { provider: 'Enercoop', name: 'Flexi WATT - 2 saisons', offer_type: 'SEASONAL', ...SEASONAL },
  'Enercoop 2 saisons + Pointe Mobile': { provider: 'Enercoop', name: 'FlexiWatt 2 saisons + Pointe Mobile', offer_type: 'SEASONAL', ...SEASONAL, peak_day_price: 0.55 },
  'Enercoop 2 saisons HP/HC, offre fermée': { provider: 'Enercoop', name: '2 saisons HP/HC', offer_type: 'SEASONAL', ...SEASONAL },
  'Octopus Eco Fixe': { provider: 'Octopus', name: 'Eco Fixe HPHC', offer_type: 'SEASONAL', ...SEASONAL },
  'LLUM': { provider: 'LLUM energie', name: 'Offre HEURES PLEINES / HEURES CREUSES', offer_type: 'SEASONAL', ...SEASONAL },
}

// Calendrier Tempo fictif du 01/11/2025 au 31/12/2026, bleu hors de ces jours. 17 rouges la première saison, dont deux
// de trop pour Pointe Mobile (15 au plus), le quota repart au 1er novembre
const RED_DAYS = [
  '2025-11-18', '2025-12-02', '2025-12-03', '2025-12-16', '2026-01-06', '2026-01-07', '2026-01-08', '2026-01-13', '2026-01-14',
  '2026-01-15', '2026-01-20', '2026-01-21', '2026-01-22', '2026-02-03', '2026-02-04', '2026-02-05', '2026-02-10',
  '2026-11-17', '2026-11-24',
]

const DAYS = [
  '2025-12-25', '2026-01-01', // fériés en semaine, hiver
  '2026-02-04', // 15e rouge de la saison
  '2026-02-05', // 16e, hors quota
  '2026-03-29', '2026-03-31', '2026-04-01', // heure d'été un dimanche, puis bascule de saison
  '2026-04-03', '2026-04-06', // Vendredi saint (ouvré), lundi de Pâques
  '2026-05-01', '2026-05-08', '2026-05-14', '2026-05-15', '2026-05-25', // fériés, pont de l'Ascension, Pentecôte
  '2026-07-14', '2026-07-15', '2026-07-18', '2026-08-15', // férié, mercredi, samedi, férié un samedi
  '2026-10-25', '2026-10-30', '2026-11-01', '2026-11-02', // heure d'hiver, bascule, Toussaint un dimanche
  '2026-11-11', '2026-11-17', '2026-11-18', '2026-11-27', // férié un mercredi, rouge, mercredi, vendredi
  '2026-12-24', '2026-12-26', // ni l'un ni l'autre férié national (26 : un samedi)
]

/** Plages creuses d'un jour, minute par minute : « 00:00-06:00 22:00-24:00 ». */
function offpeakText(ranges: OffpeakRange[]): string {
  const label = (minute: number) => `${String(Math.floor(minute / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`
  const parts: string[] = []
  let start: number | null = null
  for (let minute = 0; minute <= 1440; minute++) {
    const offpeak = minute < 1440 && isOffpeakTime(Math.floor(minute / 60), minute % 60, ranges)
    if (offpeak && start === null) start = minute
    if (!offpeak && start !== null) {
      parts.push(`${label(start)}-${label(minute)}`)
      start = null
    }
  }
  return parts.join(' ')
}

function buildTable() {
  const colorOf = (day: string) => (RED_DAYS.includes(day) ? 'RED' as const : 'BLUE' as const)
  const expected: Record<string, Record<string, Record<string, [string, number, number]>>> = {}
  for (const [key, offer] of Object.entries(OFFERS)) {
    const isEnercoop = isEnercoopTwoSeasonsOffer(offer, offer.provider)
    const rule = weekendRuleOf(offer, offer.provider)
    const peakDays = seasonalPeakDays(offer as { peak_day_price?: number }, isEnercoop, RED_DAYS, colorOf)
    expected[key] = {}
    for (const [meter, config] of Object.entries(METERS)) {
      // Même choix que la page Euro (useConsumptionEuroCalcs, offpeakRangesAt)
      const meterRangesAt = offpeakRangesResolver(config)
      const rangesAt = isEnercoop
        ? enercoopOffpeakRanges
        : (day: string) => (rule && weekendOffpeakRanges(rule, day)) ?? meterRangesAt(day)
      expected[key][meter] = Object.fromEntries(DAYS.map(day => {
        const { hcPrice, hpPrice } = rule
          ? weekendDayPrices(offer, rule, day)
          : seasonalDayPrices(offer, day, { isEnercoop, isPeakDay: peakDays.has(day) })
        return [day, [offpeakText(rangesAt(day)), hcPrice, hpPrice]]
      }))
    }
  }
  return { red_days: RED_DAYS, meters: METERS, offers: OFFERS, expected }
}

/** Une ligne par jour : un écart se lit dans le diff. */
function serialize(table: unknown): string {
  return `${JSON.stringify(table, null, 1).replace(/\[\s+("[^"]*"),\s+([\d.]+),\s+([\d.]+)\s+\]/g, '[$1, $2, $3]')}\n`
}

it('la table lue par les exports est celle de la page Euro', () => {
  const table = buildTable()
  if (process.env.UPDATE_OFFER_RULES) writeFileSync(TABLE, serialize(table))
  expect(JSON.parse(readFileSync(TABLE, 'utf8'))).toEqual(table)
})
