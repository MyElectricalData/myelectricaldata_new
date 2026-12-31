/**
 * Le simulateur compare des offres pour choisir aujourd'hui : un seul tarif par offre, le sien aujourd'hui.
 * Seule exception : l'offre actuelle de l'utilisateur, ajoutée même close, avec les prix de sa grille.
 * La page Euro dit ce qui a été payé, avec la grille réglementée de chaque jour (MED-284). Choix voulu (MED-310).
 */
export const TODAY_PRICES_NOTICE =
  "Les offres sont calculées aux prix d'aujourd'hui, sur votre consommation passée. " +
  "Si votre offre actuelle n'est plus proposée, elle est calculée avec ses anciens prix. " +
  'Au tarif réglementé, le montant peut différer de la page Consommation (€), qui applique le prix en vigueur chaque jour.'
