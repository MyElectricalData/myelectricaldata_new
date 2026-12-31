// Clause de licence des données, affichée avant chaque envoi de données saisies (MED-302)

import { GITHUB_REPO_URL } from '@/utils/githubIssue'

const DATA_LICENCE_URL = `${GITHUB_REPO_URL}/blob/main/LICENSE-DATA.md`

export default function DataLicenceNotice({ className = '' }: { className?: string }) {
  return (
    <p className={`text-xs text-gray-600 dark:text-gray-400 ${className}`}>
      En validant, vous acceptez que les données saisies soient publiées dans le catalogue sous licence{' '}
      <a
        href={DATA_LICENCE_URL}
        target="_blank"
        rel="noopener noreferrer"
        className="underline text-primary-600 dark:text-primary-400 hover:text-primary-700 dark:hover:text-primary-300"
      >
        CC BY 4.0
      </a>
      , avec MyElectricalData comme source à citer.
    </p>
  )
}
