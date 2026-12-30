/**
 * Fermeture des messages d'information, mémorisée dans le navigateur par message et révision (MED-317).
 *
 * Information (et gravité inconnue) : définitive. Avertissement : retour après 7 jours. Fin de support : non fermable.
 */
import type { Announcement } from '@/api/announcements'

const STORAGE_KEY = 'dismissedAnnouncements'
const WARNING_SNOOZE_MS = 7 * 24 * 60 * 60 * 1000

type Dismissable = Pick<Announcement, 'id' | 'revision' | 'severity'>
/** Par message, la dernière révision fermée et l'instant de la fermeture */
type Store = Record<string, { revision: number; at: number }>

function read(): Store {
  try {
    const parsed: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? '{}')
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? (parsed as Store) : {}
  } catch {
    return {}
  }
}

export function isDismissible(severity: string): boolean {
  return severity !== 'end_of_support'
}

/** Vrai tant qu'une fermeture faite à l'instant `at` masque encore un message de cette gravité */
export function stillHides(severity: string, at: number, now: number = Date.now()): boolean {
  return isDismissible(severity) && (severity !== 'warning' || now - at < WARNING_SNOOZE_MS)
}

export function dismiss(announcement: Dismissable, now: number = Date.now()): void {
  if (!isDismissible(announcement.severity)) return
  try {
    const store = { ...read(), [announcement.id]: { revision: announcement.revision, at: now } }
    localStorage.setItem(STORAGE_KEY, JSON.stringify(store))
  } catch {
    // Stockage interdit ou plein : le message reviendra au prochain chargement
  }
}

export function isDismissed(announcement: Dismissable, now: number = Date.now()): boolean {
  const entry = read()[announcement.id]
  if (!entry || entry.revision !== announcement.revision) return false
  return stillHides(announcement.severity, entry.at, now)
}
