# Licence des données du catalogue d'offres

Les données du catalogue d'offres d'électricité de MyElectricalData sont mises à disposition sous licence
[Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/deed.fr).
Le [texte complet de la licence](https://creativecommons.org/licenses/by/4.0/legalcode.fr) fait foi.

Vous pouvez les copier, les redistribuer et les modifier, y compris pour un usage commercial, à condition de citer la source.

## Ce qui est couvert

Tout le catalogue publié sur <https://www.myelectricaldata.fr>, grilles passées comprises, tel que le rend
[`GET /api/energy/offers?include_history=true`](https://www.myelectricaldata.fr/api/energy/offers?include_history=true) :

- les prix ;
- les abonnements ;
- les dates de validité, et les autres informations qui décrivent une offre (fournisseur, nom, type, puissance).

## Citer la source

Citez MyElectricalData avec un lien vers le site, indiquez la licence et signalez vos modifications. Phrase à recopier :

```markdown
Source : [MyElectricalData](https://www.myelectricaldata.fr), données sous licence [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/deed.fr).
```

Si vous avez modifié les données, ajoutez par exemple « données modifiées ».

Si vous reprenez des tarifs réglementés de la période du 1er août 2016 au 31 juillet 2023 (l'historique complet en
contient), ajoutez leur origine :

```markdown
Tarifs réglementés du 01/08/2016 au 31/07/2023 : [Commission de régulation de l'énergie](https://www.cre.fr/documents/open-data/historique-des-tarifs-reglementes-de-vente-delectricite-pour-les-consommateurs-residentiels.html), fichiers mis à jour le 26/08/2026.
```

## Ce qui n'est pas couvert

- les PDF et autres documents publiés par les fournisseurs, même quand le catalogue donne leur adresse ;
- les textes commerciaux des fournisseurs ;
- les marques et logos des fournisseurs ;
- les prix saisis à la main dans le client local (« Mes prix (saisie manuelle) ») : votre installation les affiche avec le catalogue, mais ils n'en font pas partie ;
- les données de consommation, de production et de compte des utilisateurs, qui ne font pas partie du catalogue ;
- les données d'Enedis et de RTE ;
- le code et la documentation du projet, sous licence [Apache 2.0](LICENSE).

## Limites

Cette licence ne porte que sur les droits que nous détenons. Nous ne pouvons pas garantir ceux de chaque fournisseur ni
d'autres tiers.

La plupart des prix ont été relevés dans les grilles publiées par les fournisseurs, par le projet ou par ses
contributeurs. Les tarifs réglementés (Tarif Bleu et Tempo) sont repris des grilles d'EDF, qui ne déclare pas de licence
pour elles.

Ceux du 1er août 2016 au 31 juillet 2023 viennent de la Commission de régulation de l'énergie (CRE) :
[Historique des tarifs réglementés de vente d'électricité pour les consommateurs résidentiels](https://www.cre.fr/documents/open-data/historique-des-tarifs-reglementes-de-vente-delectricite-pour-les-consommateurs-residentiels.html),
fichiers mis à jour le 26 août 2026. La CRE présente ces données comme « réutilisables librement », sans nommer de
licence, et demande de citer la source et sa date avec un lien. Seul changement : l'abonnement annuel est divisé par 12,
arrondi au centime. Si vous réutilisez ces lignes, citez aussi la CRE, avec la phrase
donnée dans « Citer la source ».

L'origine de chaque prix n'est pas toujours connue. Les champs `source_url`, `source_read_on` et `source_sha256` d'une
offre indiquent où son prix a été lu ; à `null`, sa source n'y est pas documentée.

Les données sont fournies en l'état, sans garantie d'exactitude ni de mise à jour. Seule la grille du fournisseur fait foi.
