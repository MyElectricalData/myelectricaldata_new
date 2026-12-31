import { apiClient } from './client'

/** Message tel que la passerelle le diffuse. `severity` reste libre : une gravité inconnue s'affiche en information. */
export interface Announcement {
  id: number
  title: string
  body: string
  severity: string
  link: string | null
  revision: number
}

export type AnnouncementSeverity = 'info' | 'warning' | 'end_of_support'

/** Corps complet d'une écriture : la modification remplace tout le message. Dates ISO avec fuseau. */
export interface AnnouncementWrite {
  title: string
  body: string
  severity: AnnouncementSeverity
  link: string | null
  /** « Avant X » ; null = tout le monde */
  before_version: string | null
  starts_at: string | null
  ends_at: string | null
  active: boolean
}

export interface AdminAnnouncement extends AnnouncementWrite {
  id: number
  revision: number
  created_at: string
  updated_at: string
}

export const announcementsApi = {
  /** Messages à afficher ici (site de la passerelle ou client installé, même chemin) */
  list: () => apiClient.get<{ announcements: Announcement[] }>('announcements'),

  adminList: () => apiClient.get<{ announcements: AdminAnnouncement[] }>('admin/announcements'),

  /** Nombre de comptes visés ; sans version, tous les comptes actifs */
  audience: (beforeVersion: string | null) =>
    apiClient.get<{ accounts: number }>(
      'admin/announcements/audience',
      beforeVersion ? { before_version: beforeVersion } : undefined
    ),

  create: (data: AnnouncementWrite) => apiClient.post<AdminAnnouncement>('admin/announcements', data),

  update: (id: number, data: AnnouncementWrite) =>
    apiClient.put<AdminAnnouncement>(`admin/announcements/${id}`, data),

  remove: (id: number) => apiClient.delete<{ id: number }>(`admin/announcements/${id}`),
}
