import { Link, useLocation } from 'react-router-dom'
import { ExternalLink } from 'lucide-react'
import { useAppMode } from '@/hooks/useAppMode'

interface Tab {
  name: string
  path: string
}

// Pages d'aide internes, regroupées sous l'entrée « Aide » de la barre latérale
const tabs: Tab[] = [
  { name: 'FAQ Enedis', path: '/faq' },
  { name: 'Documentation API', path: '/api-docs' },
  { name: 'Authentification', path: '/api-docs/auth' },
]

const DOCS_BASE_URL = 'https://myelectricaldata.github.io/myelectricaldata_new'

const tabClass = (isActive: boolean) =>
  `flex-1 flex items-center justify-center gap-1.5 text-center px-4 py-3 text-sm font-medium border-b-2 transition-colors whitespace-nowrap ${
    isActive
      ? 'border-primary-500 text-primary-600 dark:text-primary-400'
      : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300 dark:text-gray-400 dark:hover:text-gray-300'
  }`

/** Onglets communs à /faq, /api-docs et /api-docs/auth, plus la documentation externe du mode courant. */
export default function HelpTabs() {
  const location = useLocation()
  const { isClientMode } = useAppMode()

  return (
    <div className="w-full bg-white dark:bg-gray-800">
      <div className="container mx-auto px-3 sm:px-4 lg:px-6 max-w-[1920px]">
        <div className="border-b border-gray-200 dark:border-gray-700">
          <nav className="flex -mb-px overflow-x-auto" aria-label="Tabs">
            {tabs.map((tab) => {
              // Égalité stricte : /api-docs ne doit pas être actif sur /api-docs/auth
              const isActive = location.pathname === tab.path
              return (
                <Link
                  key={tab.path}
                  to={tab.path}
                  aria-current={isActive ? 'page' : undefined}
                  className={tabClass(isActive)}
                >
                  {tab.name}
                </Link>
              )
            })}
            <a
              href={`${DOCS_BASE_URL}/${isClientMode ? 'local-client' : 'server-mode'}/`}
              target="_blank"
              rel="noopener noreferrer"
              className={tabClass(false)}
            >
              {isClientMode ? 'Docs Client' : 'Docs Serveur'}
              <ExternalLink size={14} aria-hidden="true" className="flex-shrink-0" />
            </a>
          </nav>
        </div>
      </div>
    </div>
  )
}
