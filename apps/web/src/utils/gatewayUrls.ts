/**
 * Adresses publiques de la passerelle MyElectricalData, ouvertes depuis le
 * client local (mode client) pour ce qu'il n'héberge pas : compte, contributions.
 */
export const GATEWAY_BASE_URL = 'https://www.v2.myelectricaldata.fr'

/** Tableau de bord de la passerelle (lien « Passerelle » du menu client). */
export const GATEWAY_DASHBOARD_URL = `${GATEWAY_BASE_URL}/dashboard`

/** Contribution aux offres du simulateur (page masquée dans le client local). */
export const GATEWAY_CONTRIBUTE_OFFERS_URL = `${GATEWAY_BASE_URL}/contribute/offers`
