import { AlertTriangle, ExternalLink, Info, OctagonAlert, X } from 'lucide-react'
import type { Announcement } from '@/api/announcements'

const STYLES = {
  info: {
    icon: Info,
    box: 'bg-blue-50 dark:bg-blue-950 border-blue-300 dark:border-blue-800 text-blue-900 dark:text-blue-100',
    accent: 'text-blue-600 dark:text-blue-400',
  },
  warning: {
    icon: AlertTriangle,
    box: 'bg-yellow-50 dark:bg-yellow-950 border-yellow-400 dark:border-yellow-700 text-yellow-900 dark:text-yellow-100',
    accent: 'text-yellow-600 dark:text-yellow-400',
  },
  end_of_support: {
    icon: OctagonAlert,
    box: 'bg-red-50 dark:bg-red-950 border-red-400 dark:border-red-700 text-red-900 dark:text-red-100',
    accent: 'text-red-600 dark:text-red-400',
  },
} as const

interface AnnouncementCardProps {
  announcement: Pick<Announcement, 'title' | 'body' | 'severity' | 'link'>
  /** Absent : message non fermable */
  onDismiss?: () => void
  className?: string
}

/** Un message d'information, en texte brut : son contenu vient de la passerelle, jamais interprété comme du HTML. */
export default function AnnouncementCard({ announcement, onDismiss, className = '' }: AnnouncementCardProps) {
  // Une gravité ajoutée plus tard par la passerelle s'affiche en information sur les clients déjà installés
  const severity =
    announcement.severity === 'warning' || announcement.severity === 'end_of_support' ? announcement.severity : 'info'
  const { icon: Icon, box, accent } = STYLES[severity]

  return (
    <div
      data-testid="announcement"
      data-severity={severity}
      className={`flex items-start gap-3 border-b-2 px-4 py-4 ${box} ${className}`}
    >
      <Icon size={24} className={`flex-shrink-0 mt-0.5 ${accent}`} aria-hidden="true" />
      <div className="flex-1 min-w-0 break-words">
        <p className="text-lg font-semibold">{announcement.title}</p>
        <p className="mt-1 whitespace-pre-line">{announcement.body}</p>
        {announcement.link?.startsWith('https://') && (
          <a
            href={announcement.link}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-2 inline-flex items-center gap-2 font-medium underline rounded focus:outline-none focus:ring-2 focus:ring-primary-500"
          >
            En savoir plus
            <ExternalLink size={16} aria-hidden="true" />
          </a>
        )}
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label="Fermer le message"
          className="flex-shrink-0 p-1 rounded-md hover:bg-black/10 dark:hover:bg-white/10 transition-colors focus:outline-none focus:ring-2 focus:ring-primary-500"
        >
          <X size={20} aria-hidden="true" />
        </button>
      )}
    </div>
  )
}
