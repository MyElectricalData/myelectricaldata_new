/** Couleur Tempo associée à un jour du calendrier. */
export type TempoColor = 'BLUE' | 'WHITE' | 'RED'

/** Nombre maximal de jours de pointe retenus pour chaque saison EJP. */
export const EJP_PEAK_DAYS_PER_SEASON = 22

/** Renvoie l'année d'ouverture de la saison EJP du 1er novembre au 31 mars inclus, ou null hors saison. */
export function ejpSeasonOf(_day: string): number | null {
  throw new Error('MED-264 : a implementer')
}

/** Retient, pour chaque saison EJP, les maxPerSeason premiers jours rouges distincts présents, par ordre chronologique. */
export function selectEjpPeakDays(
  _days: Iterable<string>,
  _colorOf: (day: string) => TempoColor | undefined,
  _maxPerSeason: number = EJP_PEAK_DAYS_PER_SEASON,
): Set<string> {
  throw new Error('MED-264 : a implementer')
}

/** Trie les jours distincts sans couleur et, si seasonOnly est activé, ignore les jours hors saison EJP. */
export function findUncoloredDays(
  _days: Iterable<string>,
  _colorOf: (day: string) => TempoColor | undefined,
  _options?: { seasonOnly?: boolean },
): string[] {
  throw new Error('MED-264 : a implementer')
}
