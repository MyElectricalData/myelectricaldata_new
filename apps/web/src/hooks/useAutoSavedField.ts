import { useCallback, useEffect, useRef, useState } from 'react'

const SAVE_DELAY_MS = 500

interface PendingSave<T> {
  value: T
  save: (value: T) => Promise<unknown>
  timer?: ReturnType<typeof setTimeout>
}

/**
 * Champ enregistré automatiquement 500 ms après le dernier changement (tout de suite si l'écran se ferme).
 *
 * - une relecture du PDL n'efface pas un choix encore en attente ou en route ;
 * - `save` rejetée : retour à la valeur enregistrée, sauf si un choix plus récent est en route ;
 * - `toKey` : deux valeurs de même clé s'enregistrent pareil (une ligne vide ajoutée à l'écran ne compte pas).
 *
 * Rend [valeur affichée, changer et enregistrer, changer à l'écran seulement].
 */
export function useAutoSavedField<T>(
  saved: T,
  save: (value: T) => Promise<unknown>,
  toKey: (value: T) => string = JSON.stringify,
): [T, (value: T) => void, (value: T) => void] {
  const [value, setValue] = useState(saved)
  const pendingRef = useRef<PendingSave<T> | null>(null)
  const latest = useRef({ saved, save, toKey, value })
  useEffect(() => { latest.current = { saved, save, toKey, value } })

  const savedKey = toKey(saved)
  useEffect(() => {
    const { saved, toKey, value } = latest.current
    if (!pendingRef.current && toKey(value) !== savedKey) setValue(saved)
  }, [savedKey])

  const send = useCallback((entry: PendingSave<T>) => {
    entry.timer = undefined
    const settle = (failed: boolean) => {
      if (pendingRef.current !== entry) return
      pendingRef.current = null
      if (failed) setValue(latest.current.saved)
    }
    entry.save(entry.value).then(() => settle(false), () => settle(true))
  }, [])

  const change = useCallback((next: T) => {
    setValue(next)
    clearTimeout(pendingRef.current?.timer)
    const entry: PendingSave<T> = { value: next, save: latest.current.save }
    entry.timer = setTimeout(() => send(entry), SAVE_DELAY_MS)
    pendingRef.current = entry
  }, [send])

  // Démontage pendant l'attente (section repliée, page quittée) : envoi immédiat, rien ne se perd
  useEffect(() => () => {
    const entry = pendingRef.current
    if (!entry?.timer) return
    clearTimeout(entry.timer)
    send(entry)
  }, [send])

  return [value, change, setValue]
}
