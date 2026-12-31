/**
 * Jours fériés nationaux français (MED-303). Tout se calcule sur la chaîne du jour (YYYY-MM-DD, jour de
 * Paris), en UTC pur : le fuseau du navigateur n'intervient pas. Les deux jours propres à
 * l'Alsace-Moselle (Vendredi saint et 26 décembre) n'y sont pas.
 */

/** Dimanche de Pâques (algorithme de Meeus/Jones/Butcher, comme tempo_forecast.py), en millisecondes UTC. */
function easterSunday(year: number): number {
  const a = year % 19
  const b = Math.floor(year / 100)
  const c = year % 100
  const h = (19 * a + b - Math.floor(b / 4) - Math.floor((b - Math.floor((b + 8) / 25) + 1) / 3) + 15) % 30
  const l = (32 + 2 * (b % 4) + 2 * Math.floor(c / 4) - h - (c % 4)) % 7
  const m = Math.floor((a + 11 * h + 22 * l) / 451)
  const n = h + l - 7 * m + 114
  return Date.UTC(year, Math.floor(n / 31) - 1, (n % 31) + 1)
}

const holidaysByYear = new Map<number, ReadonlySet<string>>()

/** Les 11 jours fériés nationaux d'une année. */
function holidaysOf(year: number): ReadonlySet<string> {
  let holidays = holidaysByYear.get(year)
  if (!holidays) {
    const easter = easterSunday(year)
    const afterEaster = (days: number) => new Date(easter + days * 86_400_000).toISOString().slice(0, 10)
    holidays = new Set([
      ...['01-01', '05-01', '05-08', '07-14', '08-15', '11-01', '11-11', '12-25'].map(day => `${year}-${day}`),
      afterEaster(1), // lundi de Pâques
      afterEaster(39), // Ascension
      afterEaster(50), // lundi de Pentecôte
    ])
    holidaysByYear.set(year, holidays)
  }
  return holidays
}

/** Indique si le jour YYYY-MM-DD est un jour férié national. */
export function isFrenchHoliday(day: string): boolean {
  return holidaysOf(Number(day.slice(0, 4))).has(day.slice(0, 10))
}
