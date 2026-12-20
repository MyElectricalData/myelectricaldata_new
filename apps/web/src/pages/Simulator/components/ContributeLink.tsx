import { useAppMode } from '@/hooks/useAppMode'
import { GATEWAY_CONTRIBUTE_OFFERS_URL } from '@/utils/gatewayUrls'

const LINK_CLASS = 'font-semibold underline hover:text-blue-800 dark:hover:text-blue-200'

/**
 * Lien « Contribuez au simulateur ».
 * - Mode serveur (portail) : page /contribute du portail, même onglet (inchangé).
 * - Mode client : /contribute n'existe pas dans le client local, la contribution
 *   se fait sur la passerelle, ouverte dans un nouvel onglet.
 */
export function ContributeLink() {
  const { isClientMode } = useAppMode()

  if (isClientMode) {
    return (
      <a href={GATEWAY_CONTRIBUTE_OFFERS_URL} target="_blank" rel="noopener noreferrer" className={LINK_CLASS}>
        Contribuez au simulateur
      </a>
    )
  }

  return (
    <a href="/contribute" className={LINK_CLASS}>
      Contribuez au simulateur
    </a>
  )
}
