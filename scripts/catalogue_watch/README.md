# Contrôle des grilles du catalogue

Chaque semaine, compare le catalogue public aux grilles publiées par les fournisseurs et signale ce qui a changé.
**Ne corrige rien** : chaque ligne se vérifie à la main, puis se corrige par une contribution ou l'administration.

## Ce qui est signalé

| Ligne | Règle |
| --- | --- |
| Offre retirée | la page de l'offre écrit elle-même qu'elle n'est plus disponible ; une absence ne compte jamais |
| Nouvelle édition | un prix du kWh a disparu du document cité, déposé après notre saisie |
| Nouvelle adresse | un document plus récent, lié par la page de l'offre ou cité par [EDF_Simulateur_Prix](https://github.com/JC144/EDF_Simulateur_Prix), porte d'autres prix |
| Nouvelle grille | une page du fournisseur lie une grille absente du catalogue ; une édition plus ancienne d'un fichier déjà cité est écartée |
| Prix introuvables | le document cité, plus ancien que notre saisie, ne porte pas nos prix |
| À vérifier | site qui refuse les robots, lien mort, tableau en image, offre sans adresse, prix ailleurs que dans un PDF |

Une ligne par écart, plus les pages à ouvrir à la main : elles restent tant qu'elles sont dans `pages.json`. Un écart
disparaît quand le catalogue est corrigé. Une grille saisie à l'avance est connue sans être contrôlée avant sa date.
Un site injoignable cache ses écarts sans déclencher de notification ; pendant sa panne, un écart corrigé chez le même
fournisseur ne notifie qu'à son retour.

## Limites

- Un document plus récent que notre saisie n'est pas forcément le dernier publié.
- EDF_Simulateur_Prix sert d'indice, rien n'en est recopié. S'il prend du retard, le contrôle aussi : le rapport donne
  la date de sa dernière mise à jour, qui ne dit rien d'une grille précise.
- Octopus publie chaque grille à une adresse neuve et refuse les robots sur ses pages de vente : le rapport en donne
  le lien, à ouvrir à la main. La ligne « Nouvelle adresse » peut donc montrer une grille intermédiaire.
- Une offre seulement absente de la page de vente n'est pas signalée.
- Un prix disparu passe inaperçu si le même nombre figure ailleurs dans le document.

## Règles de lecture

- Une lecture par adresse et par passage, avec une pause. Aucun document n'est gardé.
- Un refus (401, 403, 429) arrête les lectures de ce site. Les sites connus pour refuser sont dans `never_contact`
  de `pages.json` et ne sont jamais contactés. Ne pas contourner un refus.

## Fichiers

- `pages.json` : pages d'offres, pages de grilles, indices et sites jamais contactés. Seul fichier à tenir à jour.
  Une page d'offre sur un site jamais contacté devient un lien à ouvrir à la main. `links` dit quels liens d'une page
  sont des grilles.
- `publish.sh` : seul endroit qui connaît la destination du signalement. Le rapport est toujours dans le résumé du
  passage ; la variable de dépôt `CATALOGUE_WATCH_OUTPUT` à `issue` y ajoute une issue tenue à jour.
- `.github/workflows/catalogue-watch.yml` : passage du lundi, ou à la demande.

## Lancer à la main

Demande `pdftotext` (paquet `poppler-utils`), rien d'autre.

```bash
python3 scripts/catalogue_watch/catalogue_watch.py --output rapport.md
cd apps/api && uv run pytest ../../scripts/catalogue_watch
```
