/**
 * Accès aux réponses Enedis de la passerelle (Data Connect 2026, MED-14).
 *
 * Seul point du front qui connaît le format des mesures et du contrat : les
 * écrans et les calculs passent par ces fonctions, jamais par `grandeur[0].points`
 * directement. Le format v5 (`meter_reading.interval_reading`) reste accepté en
 * lecture : le cache React Query restauré depuis IndexedDB peut encore en contenir.
 */
import type {
  EnedisContract,
  EnedisGrandeur,
  EnedisMeasure,
  EnedisPoint,
  EnedisSituationContrat,
  MeasureReading,
} from '@/types/api'
import { zenFlexClock } from './zenFlex'

type AnyRecord = Record<string, any>

const asRecord = (data: unknown): AnyRecord | null =>
  data && typeof data === 'object' && !Array.isArray(data) ? (data as AnyRecord) : null

const firstGrandeur = (data: unknown): EnedisGrandeur | undefined => {
  const grandeur = asRecord(data)?.grandeur
  return Array.isArray(grandeur) ? grandeur[0] : undefined
}

const v5MeterReading = (data: unknown): AnyRecord | undefined => asRecord(data)?.meter_reading

// Point sans valeur : ignoré (trou de la courbe, ni 0 ni NaN dans les calculs)
const hasValue = (value: unknown): boolean => value !== null && value !== undefined && value !== ''

/** Lectures numériques {date, value, interval_length?} d'une réponse de mesure (2026 ou v5) */
export function getReadings(data: unknown): MeasureReading[] {
  const grandeur = firstGrandeur(data)
  if (grandeur) {
    return (grandeur.points ?? []).filter((point: EnedisPoint) => hasValue(point.v)).map((point: EnedisPoint) => ({
      date: point.d,
      value: Number(point.v),
      ...(point.p ? { interval_length: point.p } : {}),
    }))
  }
  const readings = v5MeterReading(data)?.interval_reading
  if (!Array.isArray(readings)) return []
  return readings.filter((reading: AnyRecord) => hasValue(reading.value)).map((reading: AnyRecord) => ({
    date: reading.date,
    value: Number(reading.value),
    ...(reading.interval_length ? { interval_length: reading.interval_length } : {}),
  }))
}

export const hasReadings = (data: unknown): boolean => getReadings(data).length > 0

// Date-heure locale naïve « YYYY-MM-DD HH:MM[:SS] » (ou « T »), sans fuseau : seule forme où un horodatage se répète
const NAIVE_DATE_TIME = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):\d{2}(?::\d{2}(?:\.\d+)?)?$/

/**
 * Nombre d'occurrences légitimes d'un horodatage Enedis. La courbe est datée en heure locale SANS décalage :
 * le jour du passage à l'heure d'hiver (dernier dimanche d'octobre), l'heure 02:xx est vécue deux fois et la
 * réponse porte deux relevés au même horodatage (1re occurrence = heure d'été, 2e = heure d'hiver, MED-268).
 * Partout ailleurs, un horodatage répété est un doublon (deux lots qui se recouvrent).
 */
export function maxOccurrences(date: string): number {
  const match = NAIVE_DATE_TIME.exec(date ?? '')
  if (!match || match[2] !== '10' || match[4] !== '02') return 1
  const year = Number(match[1])
  // Dernier dimanche d'octobre, calculé en UTC pour ne pas dépendre du fuseau du navigateur
  const lastSunday = 31 - new Date(Date.UTC(year, 9, 31)).getUTCDay()
  return Number(match[3]) === lastSunday ? 2 : 1
}

/**
 * Relevés dédoublonnés sur (date, rang d'occurrence), dans l'ordre d'arrivée, le premier gagne : une date
 * n'est gardée qu'une fois, sauf l'heure répétée du passage à l'heure d'hiver, gardée deux fois (50 demi-heures
 * ce jour-là). Ne s'applique qu'à UN lot : deux lots se fusionnent par `mergeMeasures`,
 * ou se départagent par `dedupeLots`.
 */
export function dedupeReadings<T extends { date: string }>(readings: T[]): T[] {
  const seen = new Map<string, number>()
  return readings.filter((reading) => {
    const count = seen.get(reading.date) ?? 0
    if (count >= maxOccurrences(reading.date)) return false
    seen.set(reading.date, count + 1)
    return true
  })
}

// Clé d'un horodatage : heure murale normalisée (T, secondes) s'il est naïf, instant UTC s'il porte un décalage.
// Jamais d'instant pour une heure naïve : le navigateur y confondrait les deux 02:00 d'octobre (MED-308)
// Date impossible : null, elle deviendrait une borne de période illisible et le découpage bouclerait sans fin
const readingKey = (date: string): string | null => {
  const parsed = new Date(date?.replace(' ', 'T'))
  if (Number.isNaN(parsed.getTime())) return null
  if (NAIVE_DATE_TIME.test(date)) return `${date.slice(0, 10)}T${date.slice(11, 16)}:${date.slice(17, 19) || '00'}`
  return date.length > 10 ? parsed.toISOString() : date
}

/**
 * Relevés à compter dans chaque lot, quand plusieurs lots du cache se recouvrent : pour chaque horodatage, le lot
 * qui en porte le plus d'occurrences gagne (le premier à égalité), jamais l'addition (MED-308). Les lots restent
 * séparés, dans leur ordre, car chacun a son unité et son pas. Les relevés sans date ou valeur lisible sortent
 * AVANT ce choix, pour ne pas évincer la bonne valeur d'un autre lot.
 */
export function dedupeLots(lots: MeasureReading[][]): MeasureReading[][] {
  const keyed = lots.map((readings) =>
    dedupeReadings(
      readings
        .filter((reading) => !Number.isNaN(reading.value))
        .flatMap((reading) => {
          const date = readingKey(reading.date)
          return date === null ? [] : [{ date, reading }]
        }),
    ),
  )
  const winners = new Map<string, { lot: number; count: number }>()
  keyed.forEach((readings, lot) => {
    const counts = new Map<string, number>()
    for (const { date } of readings) counts.set(date, (counts.get(date) ?? 0) + 1)
    counts.forEach((count, date) => {
      if (count > (winners.get(date)?.count ?? 0)) winners.set(date, { lot, count })
    })
  })
  return keyed.map((readings, lot) =>
    readings.filter(({ date }) => winners.get(date)?.lot === lot).map(({ reading }) => reading),
  )
}

// Relevés d'un lot groupés par date, dans l'ordre d'arrivée
const groupByDate = (readings: MeasureReading[]): Map<string, MeasureReading[]> => {
  const groups = new Map<string, MeasureReading[]>()
  for (const reading of dedupeReadings(readings)) {
    const group = groups.get(reading.date)
    if (group) group.push(reading)
    else groups.set(reading.date, [reading])
  }
  return groups
}

/** Unité de la mesure (W, Wh, VA…) */
export function getUnit(data: unknown): string | undefined {
  const grandeur = firstGrandeur(data)
  if (grandeur) return grandeur.unite ?? undefined
  return v5MeterReading(data)?.reading_type?.unit
}

/** Pas de la mesure (PT30M, P1D…) : pas global, sinon celui du premier point */
export function getIntervalLength(data: unknown): string | undefined {
  const record = asRecord(data)
  if (firstGrandeur(data)) {
    return firstGrandeur(data)?.points?.[0]?.p ?? record?.pas
  }
  const meterReading = v5MeterReading(data)
  return meterReading?.reading_type?.interval_length ?? meterReading?.interval_reading?.[0]?.interval_length
}

/** Durée d'un pas en heures (PT10M → 1/6, PT30M → 0,5, PT1H → 1, P1D → 24) ; undefined si absent ou illisible */
export function intervalToHours(interval?: string): number | undefined {
  const match = interval?.match(/^P(?:(\d+)D|T(\d+)([HM]))$/)
  if (!match) return undefined
  const hours = match[1] ? parseInt(match[1], 10) * 24 : parseInt(match[2], 10) / (match[3] === 'H' ? 1 : 60)
  // Pas nul (PT0M) : illisible, la chaîne de repli prend le relais (pas de division par zéro)
  return hours > 0 ? hours : undefined
}

/** Pas distincts des relevés d'une mesure (plusieurs : le compteur a changé de pas sur la période) */
export function getIntervalLengths(data: unknown): string[] {
  const fallback = getIntervalLength(data)
  return Array.from(
    new Set(getReadings(data).map((reading) => reading.interval_length ?? fallback).filter((p): p is string => !!p)),
  )
}

// Pas historique des courbes de charge Enedis, quand ni le relevé ni la mesure n'en donnent un lisible
const DEFAULT_INTERVAL_HOURS = 0.5

/**
 * Durée couverte par un relevé, en heures : son propre pas, sinon le pas de la mesure, sinon 30 min.
 * Le pas peut changer au sein d'une même courbe (compteur reconfiguré PT30M → PT10M, passage en PT15M) :
 * ne jamais appliquer à toute la courbe le pas de son premier point (MED-24).
 */
export function readingHours(reading: MeasureReading, defaultInterval?: string): number {
  return intervalToHours(reading.interval_length) ?? intervalToHours(defaultInterval) ?? DEFAULT_INTERVAL_HOURS
}

/** Énergie d'un relevé en Wh : une puissance (W) × la durée de SON pas ; une valeur déjà en énergie reste telle quelle */
export function readingEnergyWh(reading: MeasureReading, unit?: string, defaultInterval?: string): number {
  return unit === 'W' ? reading.value * readingHours(reading, defaultInterval) : reading.value
}

// Minute de la journée d'une heure « HH:MM » du jour affiché
const minuteOfDay = (time: string): number | undefined => {
  const match = time.match(/^(\d{2}):(\d{2})/)
  return match ? parseInt(match[1], 10) * 60 + parseInt(match[2], 10) : undefined
}

// Minute de la journée d'un relevé à l'heure de Paris, comme les heures du jour affiché (MED-319)
const readingMinuteOfDay = (date: string): number | undefined => {
  if (!/\d{2}:\d{2}/.test(date ?? '') || isNaN(Date.parse(date.replace(' ', 'T')))) return undefined
  const { hour, minute } = zenFlexClock(date)
  return hour * 60 + minute
}

/**
 * Relevés d'une journée dans l'ordre du temps. Le jour du passage à l'heure d'hiver, 02:00 et 02:30 (Paris) reviennent
 * deux fois : le second passage suit le premier, un tri sur l'heure seule les entremêlerait (MED-313).
 */
export function sortDayPoints<T extends { time: string }>(points: T[]): T[] {
  const seen = new Map<string, number>()
  return points
    .map(point => {
      const pass = seen.get(point.time) ?? 0
      seen.set(point.time, pass + 1)
      const hour = point.time.slice(0, 2)
      return { point, rank: hour === '02' ? pass : hour < '02' ? -1 : Infinity }
    })
    .sort((a, b) => (a.rank === b.rank ? a.point.time.localeCompare(b.point.time) : a.rank < b.rank ? -1 : 1))
    .map(({ point }) => point)
}

/**
 * Puissance moyenne (kW) d'une courbe de comparaison, ramenée sur les créneaux du jour affiché.
 *
 * `times` : heures de début « HH:MM », à l'heure de Paris, du jour affiché, dans l'ordre du temps ; chaque créneau court
 * jusqu'au suivant, le dernier sur le même pas que l'avant-dernier. La valeur d'un créneau est la moyenne des puissances de la
 * comparaison qui le recouvrent, pondérée par la durée de recouvrement : juste quand les deux jours n'ont
 * pas le même pas (un pic de 10 min reste dans le créneau de 30 min qui le contient), null si rien ne le
 * couvre (MED-24).
 */
export function resamplePowerKw(
  readings: MeasureReading[],
  times: string[],
  unit?: string,
  defaultInterval?: string,
): (number | null)[] {
  const intervals = readings.flatMap((reading) => {
    const start = readingMinuteOfDay(reading.date)
    if (start === undefined) return []
    const hours = readingHours(reading, defaultInterval)
    return [{ start, end: start + hours * 60, kw: readingEnergyWh(reading, unit, defaultInterval) / hours / 1000 }]
  })
  const starts = times.map(minuteOfDay)
  // Durée jusqu'au créneau suivant, au plus une heure ; sinon (changement d'heure : 01:30 puis 03:00, ou 02:30 puis
  // 02:00 ; trou ; dernier créneau) la durée du créneau précédent (MED-319)
  let duration: number | undefined

  return starts.map((start, i) => {
    if (start === undefined) return null
    const gap = (starts[i + 1] ?? NaN) - start
    if (gap > 0 && gap <= 60) duration = gap
    const end = duration === undefined ? starts[i + 1] ?? 24 * 60 : start + duration
    let weighted = 0
    let covered = 0
    for (const interval of intervals) {
      const overlap = Math.min(end, interval.end) - Math.max(start, interval.start)
      if (overlap > 0) {
        weighted += interval.kw * overlap
        covered += overlap
      }
    }
    return covered > 0 ? weighted / covered : null
  })
}

/** Réponse 2026 reconstruite à partir de lectures (cache React Query, données de démo) */
export function buildMeasure(
  readings: MeasureReading[],
  options: { grandeurMetier: 'CONS' | 'PROD'; unite: string; grandeurPhysique?: string; pas?: string; start?: string; end?: string },
): EnedisMeasure {
  return {
    ...(options.start && options.end ? { periode: { dateDebut: options.start, dateFin: options.end } } : {}),
    ...(options.pas ? { pas: options.pas } : {}),
    grandeur: [
      {
        grandeurMetier: options.grandeurMetier,
        grandeurPhysique: options.grandeurPhysique ?? (options.unite === 'W' ? 'PA' : 'EA'),
        unite: options.unite,
        points: readings.map((reading) => ({
          v: String(reading.value),
          d: reading.date,
          ...(reading.interval_length ? { p: reading.interval_length } : {}),
        })),
      },
    ],
  }
}

/**
 * Ajoute les relevés de `next` à ceux de `previous` (même instant : `next` gagne, sauf heure répétée du passage
 * à l'heure d'hiver où le lot qui en a le plus gagne), triés par date.
 * Sert à une réponse PARTIELLE (MED-137) : elle ne doit pas réduire une série plus longue déjà en cache.
 * La période couvre l'union de celle de `previous` et de [start, end].
 */
export function mergeMeasures(
  previous: unknown,
  next: unknown,
  options: { grandeurMetier: 'CONS' | 'PROD'; unite: string; start: string; end: string },
): EnedisMeasure {
  // Un point sans pas propre prend celui de sa mesure d'origine. La mesure fusionnée n'a qu'un pas global
  // (celui de `next`) : si les deux diffèrent (compteur passé de PT30M à PT10M), le pas de chaque point est
  // figé avant la fusion, sinon les anciens points seraient relus au pas de la nouvelle réponse.
  const previousPas = getIntervalLength(previous)
  const nextPas = getIntervalLength(next)
  const stamp = (readings: MeasureReading[], pas?: string): MeasureReading[] =>
    previousPas && nextPas && previousPas !== nextPas && pas
      ? readings.map((reading) => (reading.interval_length ? reading : { ...reading, interval_length: pas }))
      : readings

  // Fusion PAR LOT (MED-268) : pour chaque horodatage, le lot qui en porte le plus d'occurrences gagne (à
  // égalité, `next`). Jamais l'addition des deux : l'ancienne 02:00 d'été et la 02:00 d'été reçue de nouveau
  // compteraient la même demi-heure deux fois. Hors heure répétée, les deux lots en ont une : `next` gagne.
  const previousGroups = groupByDate(stamp(getReadings(previous), previousPas))
  const nextGroups = groupByDate(stamp(getReadings(next), nextPas))
  const merged: MeasureReading[] = []
  for (const date of new Set([...previousGroups.keys(), ...nextGroups.keys()])) {
    const older = previousGroups.get(date) ?? []
    const newer = nextGroups.get(date) ?? []
    merged.push(...(older.length > newer.length ? older : newer))
  }
  // Tri stable : deux relevés au même horodatage gardent leur ordre (été puis hiver)
  const readings = merged.sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0))

  const grandeur = firstGrandeur(next) ?? firstGrandeur(previous)
  const previousPeriod = asRecord(previous)?.periode as { dateDebut?: string; dateFin?: string } | undefined
  const start = previousPeriod?.dateDebut && previousPeriod.dateDebut < options.start ? previousPeriod.dateDebut : options.start
  const end = previousPeriod?.dateFin && previousPeriod.dateFin > options.end ? previousPeriod.dateFin : options.end

  return buildMeasure(readings, {
    grandeurMetier: options.grandeurMetier,
    grandeurPhysique: grandeur?.grandeurPhysique,
    unite: getUnit(next) ?? getUnit(previous) ?? options.unite,
    pas: getIntervalLength(next) ?? getIntervalLength(previous),
    start,
    end,
  })
}

export interface ContractSummary {
  segment?: string
  contractType?: string
  subscribedPower?: string
  distributionTariff?: string
  offpeakHours?: string
  lastActivationDate?: string
}

const isInjection = (contract: EnedisSituationContrat): boolean =>
  (contract.contract_type ?? '').includes('GRD-A') || (contract.segment ?? '').startsWith('P')

const offpeakText = (raw: unknown): string | undefined => {
  if (typeof raw === 'string') return raw
  if (raw && typeof raw === 'object') return Array.from(new Set(Object.values(raw as Record<string, string>))).join(' ; ')
  return undefined
}

/** Champs du contrat à afficher (contrat agrégé 2026, ou contrat v5) */
export function getContractSummary(data: unknown): ContractSummary | null {
  const record = asRecord(data)
  if (!record) return null

  if (Array.isArray(record.situation_contrat)) {
    const contract = record as EnedisContract
    const situations = contract.situation_contrat ?? []
    const consumption = situations.find((c) => !isInjection(c)) ?? situations[0] ?? {}
    const power = consumption.subscribed_power
    return {
      segment: consumption.segment,
      contractType: consumption.contract_type,
      subscribedPower: power ? `${power.value} ${power.unit}` : undefined,
      distributionTariff: consumption.distribution_tariff,
      offpeakHours: offpeakText(contract.comptage?.relais?.plageHeuresCreuses),
      lastActivationDate: (
        contract.synthese_contrat?.consumption_last_activation_date ??
        contract.synthese_contrat?.generation_last_activation_date
      )?.slice(0, 10),
    }
  }

  const v5 = record.customer?.usage_points?.[0]?.contracts
  if (!v5) return null
  return {
    segment: v5.segment,
    contractType: v5.contract_type,
    subscribedPower: v5.subscribed_power,
    distributionTariff: v5.distribution_tariff,
    offpeakHours: offpeakText(v5.offpeak_hours),
    lastActivationDate: v5.last_activation_date?.slice(0, 10),
  }
}

export interface AddressSummary {
  street?: string
  postalCodeCity?: string
  inseeCode?: string
}

/** Adresse à afficher (donnees_generales_auto, ou adresse v5) */
export function getAddressSummary(data: unknown): AddressSummary | null {
  const record = asRecord(data)
  if (!record) return null

  if (record.address) {
    return {
      street: record.address.number_street_name,
      postalCodeCity: record.address.postal_code_city,
      inseeCode: record.address.insee_code,
    }
  }

  const v5 = record.customer?.usage_points?.[0]?.usage_point?.usage_point_addresses
  if (!v5) return null
  return {
    street: v5.street,
    postalCodeCity: [v5.postal_code, v5.city].filter(Boolean).join(' ') || undefined,
    inseeCode: v5.insee_code,
  }
}
