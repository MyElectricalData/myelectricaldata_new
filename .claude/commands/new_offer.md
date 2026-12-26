# Ajout d'un nouveau fournisseur d'énergie

## Objectif

Lire les tarifs d'un fournisseur depuis ses documents publics, pour l'aperçu de synchro de l'écran d'administration.

Références à lire d'abord :

- `docs/server-mode/offers/README.md` : règles de lecture, cellules fusionnées, étapes d'ajout
- `apps/api/src/services/price_scrapers/README.md` : rôle de chaque fichier

## Étape 1 : la source mérite-t-elle un scraper ?

Il faut un document du fournisseur lui-même (pas un comparateur), public, à une adresse stable, daté, et permis par le
`robots.txt` du site. Sinon, pas de scraper : le catalogue du fournisseur est tenu par les contributions.

## Étape 2 : lire le document

Afficher les lignes telles que le scraper les verra, depuis `apps/api` :

```bash
uv run python -c "
import pathlib, sys
from src.services.price_scrapers.pdf_lines import read_lines
for page in read_lines(pathlib.Path(sys.argv[1]).read_bytes()):
    print(*page, '---', sep='\n')
" ~/grille.pdf
```

Relever : le nom de l'offre, la formule qui précède la date, les intitulés des colonnes, la place des prix TTC, et les
prix écrits une seule fois pour plusieurs puissances (cellules fusionnées).

## Étape 3 : écrire les valeurs attendues avant le scraper

1. Relever la place des caractères (le PDF du fournisseur n'est pas ajouté au dépôt) ; `2` = nombre de pages lues :

   ```bash
   uv run python -m tests.grilles_pdf ~/grille.pdf 2
   ```

2. Ajouter le document à `apps/api/tests/fixtures/grilles_2026/attendus.json` : adresse, date de lecture, sha256, date de
   la grille et prix **transcrits à la main** depuis le document, jamais recopiés de la sortie du scraper.

Les tests de lecture, de perte de ligne, d'unité et de date s'y appliquent d'office. Ajouter ses colonnes à `INVERSIONS`
(`test_med283_lecture_refusee.py`).

## Étape 4 : le scraper

`apps/api/src/services/price_scrapers/{provider}_scraper.py`, sur le modèle de `alterna_scraper.py` (une ligne par
puissance) ou de `mint_scraper.py` (cellules fusionnées) :

- `DEFAULT_URLS` et `parse_document()`, rien d'autre : le téléchargement et la validation sont dans `base.py`
- reconnaître le document par son contenu, pas par son adresse
- `find_day()` pour la date, `require_headings()` pour l'ordre des colonnes
- `GrilleInattendueError` au moindre doute, `self._report_missing()` pour une puissance absente
- **aucun prix codé en dur** et aucun client HTTP

Puis l'exporter dans `__init__.py` et l'ajouter à `SCRAPERS` et `PROVIDER_DEFAULTS`
(`apps/api/src/services/price_update_service.py`).

## Étape 5 : vérifier

```bash
uv run python -m pytest tests/services/test_price_scrapers
```

Puis lire la vraie adresse par l'aperçu de l'écran d'administration, et comparer au document. Ajouter la page du
fournisseur dans `docs/server-mode/offers/` et dans `apps/docs/sidebars.ts`.
