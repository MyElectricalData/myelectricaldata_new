import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { announcementsApi, type Announcement } from '@/api/announcements'
import { dismiss, isDismissed, isDismissible } from '@/utils/announcementDismissal'
import AnnouncementCard from './AnnouncementCard'

const keyOf = (announcement: Announcement) => `${announcement.id}:${announcement.revision}`

/**
 * Messages d'information de la passerelle, en haut de toutes les pages des deux modes (MED-317).
 * Aucun état de chargement ni d'erreur : un bandeau indisponible ne doit pas gêner la page.
 */
export default function AnnouncementBanner() {
  // Fermés depuis cet affichage, pour le cas où le navigateur refuse le stockage
  const [closed, setClosed] = useState<ReadonlySet<string>>(new Set())

  const { data } = useQuery({
    queryKey: ['announcements'],
    queryFn: async () => {
      const response = await announcementsApi.list()
      const announcements = response.success ? response.data?.announcements : undefined
      return Array.isArray(announcements) ? announcements : []
    },
    retry: false,
    // Le défaut de l'application (24 h) garderait un message retiré dans un onglet laissé ouvert
    staleTime: 15 * 60 * 1000,
    refetchInterval: 60 * 60 * 1000,
  })

  const visible = (data ?? []).filter((a) => !closed.has(keyOf(a)) && !isDismissed(a))
  if (visible.length === 0) return null

  const close = (announcement: Announcement) => {
    dismiss(announcement)
    setClosed((previous) => new Set(previous).add(keyOf(announcement)))
  }

  return (
    <section aria-label="Messages d'information" className="flex-shrink-0">
      {visible.map((announcement) => (
        <AnnouncementCard
          key={keyOf(announcement)}
          announcement={announcement}
          onDismiss={isDismissible(announcement.severity) ? () => close(announcement) : undefined}
          // Mobile : place du bouton du menu, fixe en haut à gauche
          className="pl-[4.5rem] md:pl-6"
        />
      ))}
    </section>
  )
}
