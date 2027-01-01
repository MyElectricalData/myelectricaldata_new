# Changelog

## [2.76.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.75.0...2.76.0) (2027-01-01)

### Features

* **api:** MED-322 / calendrier EJP lu chez EDF, une requête par saison, route /ejp/days ([d099b67](https://github.com/MyElectricalData/myelectricaldata_new/commit/d099b67ff0473bd7e260d0dc6e587360b883b43e))
* **api:** MED-322 / synchro du calendrier EJP dans le client, planifiée et à la lecture d'une page ([a6a0f1b](https://github.com/MyElectricalData/myelectricaldata_new/commit/a6a0f1b217150a16932c85423a6031b2b121045d))
* **codex:** MED-322 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : Projet MyElectricalData (FastAPI dans apps/api, React/Vite/vitest dans a ([035bcb5](https://github.com/MyElectricalData/myelectricaldata_new/commit/035bcb5d5dd4002c957d1ba97276cf07998acf95))
* **codex:** MED-336 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : Tu écris UNIQUEMENT DES TESTS (phase rouge d'un TDD) pour la tâche MED-3 ([ac35027](https://github.com/MyElectricalData/myelectricaldata_new/commit/ac35027ddc5b0262cb04c574953ff87e200be373))
* MED-322 / règle EJP commune aux exports et au web, jour sans calendrier inconnu ([1ca11b8](https://github.com/MyElectricalData/myelectricaldata_new/commit/1ca11b8098db72c6924da434a5ea2cc520f467c2))

### Bug Fixes

* **api:** MED-322 / calendrier ejp synchronisé pour un pdl inactif exporté vers mqtt ou victoriametrics ([fdb6ad5](https://github.com/MyElectricalData/myelectricaldata_new/commit/fdb6ad5df4c2ace3081a9a09aac76d15d6c1c77d))
* **api:** MED-322 / exports d'un PDL en EJP en heures normales et de pointe, d'après le calendrier d'EDF ([45ec991](https://github.com/MyElectricalData/myelectricaldata_new/commit/45ec991693cf97e36b98bccb6c37e8cfd437a9d5))
* **api:** MED-322 / exports ejp avec un calendrier incomplet, sans perte ni doublon ([6ef03a8](https://github.com/MyElectricalData/myelectricaldata_new/commit/6ef03a874801497d26ace62de5d01c1e26e4ad1b))
* **api:** MED-336 / création de compte par un administrateur et envoi réel du lien de mot de passe ([464f271](https://github.com/MyElectricalData/myelectricaldata_new/commit/464f2714c5d52f0a516b6c0ced6747b0fe378921))
* **api:** MED-336 / un seul lien valable après deux envois simultanés, rôle supprimé nommé ([8e7f015](https://github.com/MyElectricalData/myelectricaldata_new/commit/8e7f01565d3579df07275c6459fd143c5beac8ac))
* **client:** MED-318 / heures creuses sans plage habituelle, même partage que les pages dans tous les exports ([097b2f2](https://github.com/MyElectricalData/myelectricaldata_new/commit/097b2f2ee4856b831b905aee7dbe946a39357bcb))
* **web:** MED-322 / garde visible la ligne de puissance souscrite loin des pics ([2a4b616](https://github.com/MyElectricalData/myelectricaldata_new/commit/2a4b6167c356da4612bf2c972541e9b64c697a5c))
* **web:** MED-322 / page euro au prix de pointe les vrais jours ejp ([58e5653](https://github.com/MyElectricalData/myelectricaldata_new/commit/58e5653fdbdefa8f7fe25f4fa19f08fd80b031fd))
* **web:** MED-322 / page kwh d'un pdl en ejp en heures normales et de pointe ([e6d3d1b](https://github.com/MyElectricalData/myelectricaldata_new/commit/e6d3d1b52fefa3a0a1971756bf2259792e4a9add))
* **web:** MED-322 / pas de mention tempo pour une offre ejp, page kwh testée de bout en bout ([541ca73](https://github.com/MyElectricalData/myelectricaldata_new/commit/541ca73ff3d35eb82cd5825338f4c22394f16f52))
* **web:** MED-322 / simulateur ejp sur le calendrier d'edf ([24c0673](https://github.com/MyElectricalData/myelectricaldata_new/commit/24c0673d2282f6f4a19a25655e565bbb27fd8b64))
* **web:** MED-335 / « Proposer un nouveau fournisseur » garde la saisie en cours ([d71878a](https://github.com/MyElectricalData/myelectricaldata_new/commit/d71878ae5d9d18dde058ce664ad21586280c571e))
* **web:** MED-335 / corrections de revue sur l'import et l'envoi des grilles ([6d8dd72](https://github.com/MyElectricalData/myelectricaldata_new/commit/6d8dd72ef0e78a59170752844ffd6fa6f8357095))
* **web:** MED-335 / dates de grille affichées et envoyées en jours de Paris ([968cd25](https://github.com/MyElectricalData/myelectricaldata_new/commit/968cd25717406535e6edc3414c3cc997db702ee4))
* **web:** MED-335 / import et export des offres en jours de Paris ([5453d28](https://github.com/MyElectricalData/myelectricaldata_new/commit/5453d28634f75cae8b256e6ce5c1fb82db3d70c5)), closes [#301](https://github.com/MyElectricalData/myelectricaldata_new/issues/301)
* **web:** MED-336 / annonce le vrai résultat de la création de compte et de l’envoi du lien ([204b102](https://github.com/MyElectricalData/myelectricaldata_new/commit/204b1025340027d55ff8f6e4b4ba7654342a650b))
* **web:** MED-337 / clôture liée à la grille la plus ancienne du fichier, sélection globale complète ([886a51c](https://github.com/MyElectricalData/myelectricaldata_new/commit/886a51c1c1c332f792bfefa94bf51f946e91a013))
* **web:** MED-337 / grille historique gardée à l'import, groupe d'un type vide créé, suppressions annoncées à raison ([5d1a88e](https://github.com/MyElectricalData/myelectricaldata_new/commit/5d1a88eb627763dfc2265b00acaf0b986a98fbbc))
* **web:** MED-337 / la clôture d'une grille suit la nouvelle grille importée ([0b9fcfd](https://github.com/MyElectricalData/myelectricaldata_new/commit/0b9fcfdd9c2d1f8bbb1cc60e29ddf9c831387fdf))
* **web:** MED-337 / un groupe laissé vide ne bloque plus la soumission ([0963a91](https://github.com/MyElectricalData/myelectricaldata_new/commit/0963a911fff938f3d3795122df506a31b89a9cfa))

## [2.75.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.74.0...2.75.0) (2027-01-01)

### Features

* **ha:** MED-328 / signale les jours manquants du panneau Énergie ([1b1b478](https://github.com/MyElectricalData/myelectricaldata_new/commit/1b1b4784151db3dc92f0de05a70ead6bf58f6fc3))
* **web:** MED-328 / affiche les jours manquants du panneau Énergie ([dcf78fd](https://github.com/MyElectricalData/myelectricaldata_new/commit/dcf78fd6457378f9b73d1f411de18317f2b8e3e9))

### Bug Fixes

* **api:** MED-331 / aucune adresse mail dans les journaux de la passerelle ([e7bfa20](https://github.com/MyElectricalData/myelectricaldata_new/commit/e7bfa20908d7032b44c6d561c482eb7166607871))
* **api:** MED-331 / contenu reçu et erreurs HTTP hors des journaux ([97e2e5f](https://github.com/MyElectricalData/myelectricaldata_new/commit/97e2e5f226e84ef02b1a55b887a8cff1f1f72ff0))
* **api:** MED-331 / saisies non reconnues hors des journaux (callback Enedis, lots, erreurs de mail) ([9aba1b2](https://github.com/MyElectricalData/myelectricaldata_new/commit/9aba1b2fed68b4b95cdbc6b37adb6f3d9d4dab57))
* **api:** MED-331 / valeur refusée par asyncpg masquée dans les journaux ([31a7d93](https://github.com/MyElectricalData/myelectricaldata_new/commit/31a7d9324b61ccd8ffaded441d08b4479bad53c6))
* **api:** MED-74 / ne ressert plus une liste d'offres d'époque inconnue ([6c6a967](https://github.com/MyElectricalData/myelectricaldata_new/commit/6c6a96777db365897c196a7a2519e01bbc8ec57b))
* **client:** MED-330 / arrête la synchro d'un PDL partagé retiré en cours de route ([1c358ef](https://github.com/MyElectricalData/myelectricaldata_new/commit/1c358ef545f02e25086fee44bd5819853c013a01))
* **client:** MED-330 / efface du constat des jours un PDL partagé retiré ([55a2f98](https://github.com/MyElectricalData/myelectricaldata_new/commit/55a2f98b5cfb7ab62be81ebfac6dc0cd9de2112f))
* **client:** MED-330 / garde l'heure de reprise du quota quand le partage est retiré ([0c6880d](https://github.com/MyElectricalData/myelectricaldata_new/commit/0c6880db00a637416c00ab3e57dc7b3304bfd6f7))
* **client:** MED-330 / n'écrit plus contrat, adresse et puissance max d'un partage retiré ([62495a6](https://github.com/MyElectricalData/myelectricaldata_new/commit/62495a67af8cb849795b40fdeb5ed8804b5aeba2))
* **export:** MED-330 / arrête les lots restants d'un partage retiré pendant l'envoi ([225af4e](https://github.com/MyElectricalData/myelectricaldata_new/commit/225af4ed92d408a74ae995bd00de22843a88366e))
* **export:** MED-330 / n'envoie plus à VictoriaMetrics un PDL partagé retiré pendant l'export ([b9ba03c](https://github.com/MyElectricalData/myelectricaldata_new/commit/b9ba03c9c34329b7e4d94f878268ddea22524dad))
* **ha:** MED-328 / jours refusés par Home Assistant et pertes d'un import Complet ([f0b5b1e](https://github.com/MyElectricalData/myelectricaldata_new/commit/f0b5b1e87acbc2902126825797c422b1276f10d8))
* **ha:** MED-328 / une vérification impossible ne cache plus l'alerte précédente ([0ea9161](https://github.com/MyElectricalData/myelectricaldata_new/commit/0ea9161fb54eb8a53424d91d97c18410070457d3))
* **web:** MED-328 / relit le constat des jours manquants après un enregistrement ([efa4b28](https://github.com/MyElectricalData/myelectricaldata_new/commit/efa4b281a6d2f5f740f06f42f6c8e50b60adb294))

### Performance

* **api:** MED-74 / publie au retour de Valkey une écriture du catalogue manquée ([abb18bf](https://github.com/MyElectricalData/myelectricaldata_new/commit/abb18bfef4be8a22cd83692038d6c78438a1d082))
* **api:** MED-74 / sert la liste des offres en gzip depuis un cache partagé ([01b3a5a](https://github.com/MyElectricalData/myelectricaldata_new/commit/01b3a5aed18c62ba01eff90039116f46962c92ed))

## [2.74.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.73.1...2.74.0) (2026-12-31)

### Features

* **web:** MED-302 / licence des données affichée avant l'envoi d'une contribution ([01fe8bf](https://github.com/MyElectricalData/myelectricaldata_new/commit/01fe8bf2e58dee08eb12dc960489adf5e891f89a))

## [2.73.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.73.0...2.73.1) (2026-12-31)

### Bug Fixes

* **client:** MED-325 / les longues plages de relevés s'écrivent par lots ([394beeb](https://github.com/MyElectricalData/myelectricaldata_new/commit/394beebd313817d838861627bf290287a502d1b4))
* **client:** MED-325 / retrait d'un partage et écriture des relevés ne se croisent plus ([f69b516](https://github.com/MyElectricalData/myelectricaldata_new/commit/f69b516bbb69112773f8131f1bbdc67871578db2)), closes [#302](https://github.com/MyElectricalData/myelectricaldata_new/issues/302)
* **client:** MED-325 / un PDL retiré pendant une lecture ne revient pas en base ([ee67695](https://github.com/MyElectricalData/myelectricaldata_new/commit/ee67695898c6af7da9b5c254e57e1cf9ac5931c8))
* **client:** MED-325 / une écriture ratée n'empêche plus les blocs suivants ([94a7115](https://github.com/MyElectricalData/myelectricaldata_new/commit/94a71154254dcfa12f0588339dabc0db4502e165))
* **client:** persister les relevés lus par les routes de lecture ([#302](https://github.com/MyElectricalData/myelectricaldata_new/issues/302)) ([10b2f65](https://github.com/MyElectricalData/myelectricaldata_new/commit/10b2f654cbaae568f6c3604f27fdca8882890930))

## [2.73.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.72.0...2.73.0) (2026-12-31)

### Features

* **api:** MED-300 / colonnes de source des prix et reprise du Tarif Bleu et de Tempo ([83676f4](https://github.com/MyElectricalData/myelectricaldata_new/commit/83676f44c3c07b593bd4db967d99906aa88b517b))
* **api:** MED-300 / empreinte des grilles EDF passées, archives relues à l'identique ([519a3dd](https://github.com/MyElectricalData/myelectricaldata_new/commit/519a3dd4bf8e8123edd15128b729e0bab1952fe9))
* **api:** MED-300 / source de chaque prix dans le catalogue, les scrapers, les contributions et la synchro ([a86f788](https://github.com/MyElectricalData/myelectricaldata_new/commit/a86f788b89c2b8684ad18a7818c9e8761a458bbf))
* **web:** MED-300 / lecture déclarée et page de l'offre montrées au relecteur ([5998013](https://github.com/MyElectricalData/myelectricaldata_new/commit/5998013b1e5c6d15c2c9d23e504366be7c9c2f2a))

### Bug Fixes

* **api:** MED-300 / la migration de la source suit celle des annonces (MED-317) ([23e26dc](https://github.com/MyElectricalData/myelectricaldata_new/commit/23e26dcb825ccd2178e695186e8c19ee22d8655d))
* **api:** MED-300 / la source ne suit jamais un prix qu'elle ne prouve pas ([90db975](https://github.com/MyElectricalData/myelectricaldata_new/commit/90db975473075920c23b7d42d21908d876dccaac))
* **demo:** MED-323 / date les pics de puissance et aligne le contrat de secours ([9b0ed13](https://github.com/MyElectricalData/myelectricaldata_new/commit/9b0ed13531c8f2ea301441c0fb0ecc7efa8ac214))
* **demo:** MED-323 / rend les mesures du compte démo aux unités réelles d'Enedis ([e032592](https://github.com/MyElectricalData/myelectricaldata_new/commit/e032592ffd957cb8302e714d5cd20b6977822fde))

## [2.72.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.71.3...2.72.0) (2026-12-31)

### Features

* **announcements:** MED-317 / messages d'information de la passerelle et relais client ([17a2906](https://github.com/MyElectricalData/myelectricaldata_new/commit/17a2906c0a31e8b361bcea94af4f622000109397))
* **web:** MED-317 / bandeau d'information et page Administration, Messages ([609e82f](https://github.com/MyElectricalData/myelectricaldata_new/commit/609e82f8fa059f8b1e0712d24e376bb500de05a6))

### Bug Fixes

* **announcements:** MED-317 / trois défauts trouvés à la revue croisée ([d419953](https://github.com/MyElectricalData/myelectricaldata_new/commit/d4199532136b51b9f9b4974754d06017581a5203))

## [2.71.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.71.2...2.71.3) (2026-12-31)

### Bug Fixes

* **api:** MED-311 / exports au tarif du fournisseur, week-end, jours fériés, FlexiWatt et Pointe Mobile ([5929904](https://github.com/MyElectricalData/myelectricaldata_new/commit/59299043d9acec94944f8a3845e7fa4a8ea8c74c))
* **api:** MED-311 / reprise après relevé quotidien ou vieille de 30 jours, jours cochés sans plage, jour réduit au capteur ([f7c42e8](https://github.com/MyElectricalData/myelectricaldata_new/commit/f7c42e8629b72db7b1fb8d8f0de227b98ed5927d))
* **web:** MED-313 / la courbe détaillée ombre les heures creuses de l'offre ([ab1425d](https://github.com/MyElectricalData/myelectricaldata_new/commit/ab1425d1582d96d9012290401246cdeedf52aedc))
* **web:** MED-313 / la page kWh dit la règle d'heures creuses appliquée ([9ea5689](https://github.com/MyElectricalData/myelectricaldata_new/commit/9ea56893a09174c818c6c64a0018ec57363246e6))
* **web:** MED-313 / mention de la règle plus lisible, écart connu des exports documenté ([7d1410f](https://github.com/MyElectricalData/myelectricaldata_new/commit/7d1410f55b32d78b8caf1b06d8054159a875a94d))
* **web:** MED-313 / page kWh, corrections de la revue ([7ae813d](https://github.com/MyElectricalData/myelectricaldata_new/commit/7ae813d5f044116ed8dd72831f7e3c0975e21b05))
* **web:** MED-313 / page kWh, répartition HC/HP selon l'offre et à l'heure de Paris ([168352d](https://github.com/MyElectricalData/myelectricaldata_new/commit/168352dedb93c3c70c9fe600325ebbf99e1c738c))
* **web:** MED-319 / boutons de comparaison dans le cadre en petite largeur ([645dbc0](https://github.com/MyElectricalData/myelectricaldata_new/commit/645dbc0b059d25b394b01a00902a8099869549c0))
* **web:** MED-319 / calendrier de la courbe juste à l'ouest de Greenwich ([143cc60](https://github.com/MyElectricalData/myelectricaldata_new/commit/143cc60d9f8e5bf272e75836f0d314ca37a15c8b))
* **web:** MED-319 / comparaison « Semaine -1 » et « Année -1 » du jour affiché ([850ec95](https://github.com/MyElectricalData/myelectricaldata_new/commit/850ec9517cadb7f3c1ceed5481c1711220109148))
* **web:** MED-319 / courbe et comparaisons justes les jours de changement d'heure ([48dd1c1](https://github.com/MyElectricalData/myelectricaldata_new/commit/48dd1c1fbf647fd38f3df43b174e1de91404f800))
* **web:** MED-319 / datetime de l'export et page Production à l'heure de Paris ([7bf4f38](https://github.com/MyElectricalData/myelectricaldata_new/commit/7bf4f384652a3298abb3d80c2de6114b162d372d))
* **web:** MED-319 / l'export d'une carte annuelle contient les relevés de son total ([335025b](https://github.com/MyElectricalData/myelectricaldata_new/commit/335025b6e69cb1ebc319a865b926e16f5c07405f))
* **web:** MED-319 / la comparaison choisie survit à un rechargement de la courbe ([66cfd0a](https://github.com/MyElectricalData/myelectricaldata_new/commit/66cfd0afea55d0371807d77ba227cbe006be7106))
* **web:** MED-319 / mois des courbes annuelles sans le fuseau du navigateur ([e612e05](https://github.com/MyElectricalData/myelectricaldata_new/commit/e612e0517206c5bab7d93928d22632e33d39b99a))
* **web:** MED-320 / la case Zen Flex décochée reste visible jusqu'à l'enregistrement ([e088a8d](https://github.com/MyElectricalData/myelectricaldata_new/commit/e088a8d5e5d83511396b8a92807e3f557cf92506))
* **web:** MED-320 / la case Zen Flex par type de jour n'apparaît que si elle sert ([8fa683e](https://github.com/MyElectricalData/myelectricaldata_new/commit/8fa683e379cd84c19359c3e2dfaf4a8b8a24ad30))
* **web:** MED-320 / la case Zen Flex reste visible après une relecture en échec ou un décochage en cours d'envoi ([bebe80b](https://github.com/MyElectricalData/myelectricaldata_new/commit/bebe80b38d7f95c2fda9ba41fa3cbe407a7dec64))

### Refactoring

* **api:** MED-311 / jours fériés nationaux partagés entre la prévision Tempo et les règles des offres ([98e062c](https://github.com/MyElectricalData/myelectricaldata_new/commit/98e062c6f295f375d36b6a6cd0fa0dd83ec49f3c))
* **web:** MED-313 / règle d'heures creuses de l'offre partagée entre les pages ([b159ecf](https://github.com/MyElectricalData/myelectricaldata_new/commit/b159ecf7691986a946ccf0b3bb45ec15c71a9445))

## [2.71.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.71.1...2.71.2) (2026-12-31)

### Bug Fixes

* **api:** MED-314 / un lot de contributions annonce ce qui est réellement écrit ([497754a](https://github.com/MyElectricalData/myelectricaldata_new/commit/497754a69e79be468afd2f298e363a0b9e9672e1))
* **api:** MED-314 / un type d'offre illisible n'emporte plus tout le lot proposé ([2c71a73](https://github.com/MyElectricalData/myelectricaldata_new/commit/2c71a7390684f0b5791bcb81213145274bfafdd4))
* **api:** MED-314 / une contribution mal formée est refusée clairement ([01ee6f8](https://github.com/MyElectricalData/myelectricaldata_new/commit/01ee6f80fcceab8cac725ab9e76090d7337124d1))
* **api:** MED-314 / une erreur qui emporte tout le lot n'annonce plus rien de traité ([60e5583](https://github.com/MyElectricalData/myelectricaldata_new/commit/60e5583963fe3976229682fa42615482628f2785))
* **web:** MED-308 / date impossible écartée, moitiés d'un même mois distinguées ([c493ff0](https://github.com/MyElectricalData/myelectricaldata_new/commit/c493ff0b836bcf0778ebe08363cb67477749e536))
* **web:** MED-308 / l'infobulle d'un mois double tient sur un écran de mobile ([194eb8a](https://github.com/MyElectricalData/myelectricaldata_new/commit/194eb8a454902e07cb1948ceb670faf0bd7d45b4))
* **web:** MED-308 / la page Euro compte l'heure répétée du passage à l'heure d'hiver ([3cff045](https://github.com/MyElectricalData/myelectricaldata_new/commit/3cff045cc3257b8d42471ad31e43a5bc4ca3cf2f))
* **web:** MED-308 / la répartition HC/HP en kWh compte l'heure répétée d'octobre ([cc5bfd3](https://github.com/MyElectricalData/myelectricaldata_new/commit/cc5bfd3975e7f26f8007568da1b5537ea3d87621))
* **web:** MED-308 / un mois coupé en deux a deux points nommés sur la page Euro ([1d95d4f](https://github.com/MyElectricalData/myelectricaldata_new/commit/1d95d4f633ccf5eb00d80e992055431716d19b70))
* **web:** MED-310 / la phrase sur les prix dit le cas de l'offre actuelle close ([b782c4a](https://github.com/MyElectricalData/myelectricaldata_new/commit/b782c4a750f00b6577cb64b7e61809dfa5a6a748))
* **web:** MED-310 / le simulateur attend le compteur et garde le pas de la mesure ([a7a7ef7](https://github.com/MyElectricalData/myelectricaldata_new/commit/a7a7ef705215b0829b2ffe5f8e6d288ec0e7cc1f))
* **web:** MED-310 / le simulateur compte les heures creuses à la demi-heure et toutes les plages ([a1860c9](https://github.com/MyElectricalData/myelectricaldata_new/commit/a1860c9a59424b1fb35d7673af7f24207ac708c8))
* **web:** MED-310 / le simulateur compte les jours cochés entièrement en heures creuses ([c66acdc](https://github.com/MyElectricalData/myelectricaldata_new/commit/c66acdc519a29446b763b2e7fe234a59197b2cb8))
* **web:** MED-310 / le simulateur dit que les offres sont calculées aux prix d'aujourd'hui ([76ec0fd](https://github.com/MyElectricalData/myelectricaldata_new/commit/76ec0fd0a9ac1b4fd16e5fe4c10e9ec5ad1da654))
* **web:** MED-310 / retire les émojis illisibles des titres du PDF d'une offre ([29ed4f9](https://github.com/MyElectricalData/myelectricaldata_new/commit/29ed4f96058323a89c399a2a6e68427509ccf05f))
* **web:** MED-314 / le bilan d'un lot distingue les échecs et tient sur mobile ([960a945](https://github.com/MyElectricalData/myelectricaldata_new/commit/960a945645d73d009f344ad1fc793dccb913725f))
* **web:** MED-314 / nom des contributions lisible aussi sur tablette ([5d310a6](https://github.com/MyElectricalData/myelectricaldata_new/commit/5d310a66b7a95a1f18323d77e70168139dd9d425))
* **web:** MED-314 / une modification déjà approuvée ailleurs n'est plus dite « non appliquée » ([bd356f0](https://github.com/MyElectricalData/myelectricaldata_new/commit/bd356f0ea92470f4b6f702a3211f2dad66e2fb34))

### Performance

* **api:** MED-314 / un lot ne relit plus un contributeur déjà connu ([775b35c](https://github.com/MyElectricalData/myelectricaldata_new/commit/775b35c21ce41b810c5fceb235d760d2833cf7ca))

### Refactoring

* **web:** MED-310 / sort le calcul heures creuses du simulateur dans un module pur ([34d87e8](https://github.com/MyElectricalData/myelectricaldata_new/commit/34d87e811a6ec18e7516db5da809d6bb7bb1a4e9))

## [2.71.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.71.0...2.71.1) (2026-12-30)

### Bug Fixes

* **web:** MED-303 / FlexiWatt 2 saisons d'Enercoop chiffrée avec ses propres heures creuses ([aa1382f](https://github.com/MyElectricalData/myelectricaldata_new/commit/aa1382ffc955713947ca4501d4798263d06e026c))
* **web:** MED-303 / quota de pointe d'Enercoop compté depuis le début de la saison ([1a9fc5f](https://github.com/MyElectricalData/myelectricaldata_new/commit/1a9fc5ffce80fa48ce844578ea45efc1c179e2c6))
* **web:** MED-303 / simulateur, heures creuses et jours de pointe d'Enercoop expliqués à l'écran et dans le PDF ([7696ed3](https://github.com/MyElectricalData/myelectricaldata_new/commit/7696ed3fd827570a6fe41619cd678c7f22998f5c))
* **web:** MED-304 / carte de l'offre saisonnière avec ses prix d'hiver, d'été et de pointe ([d0cbbb8](https://github.com/MyElectricalData/myelectricaldata_new/commit/d0cbbb87632c5ba44749ba5743b6dafd6fdae465))
* **web:** MED-304 / page Euro, offres saisonnières au prix de la saison, comme au simulateur ([2865b13](https://github.com/MyElectricalData/myelectricaldata_new/commit/2865b13eb728f371217075a4bf4bea391623ab4a))
* **web:** MED-306 / carte de l'offre de week-end et libellés du simulateur avec les jours fériés ([d858e82](https://github.com/MyElectricalData/myelectricaldata_new/commit/d858e82ecab80c280edf544d0d440763c8e901a8))
* **web:** MED-306 / carte de l'offre sur mobile, badge et bouton à la ligne quand ils débordent ([2cb4ed7](https://github.com/MyElectricalData/myelectricaldata_new/commit/2cb4ed7b9654567e675da1195a78d35a3df97c0c))
* **web:** MED-306 / page Euro, offres de week-end au prix du jour, comme au simulateur ([341b316](https://github.com/MyElectricalData/myelectricaldata_new/commit/341b31694ba77da47cb106077a964f798f0c329a))
* **web:** MED-306 / règle de week-end d'OHM reconnue sous « Ohm Énergie » (import, contributions) ([f2e8098](https://github.com/MyElectricalData/myelectricaldata_new/commit/f2e809871cd0e656a38635f00c899f5fa9a9e119))
* **web:** MED-306 / simulateur, jours fériés et heures creuses des offres de week-end ([587b13a](https://github.com/MyElectricalData/myelectricaldata_new/commit/587b13ae7aa4b2e7aa910e950768e9838701e966))
* **web:** MED-306 / Zen Week-End Plus, jour choisi compté s'il est coché entièrement creux ([9c10ab9](https://github.com/MyElectricalData/myelectricaldata_new/commit/9c10ab93a380137438dc363c7cb1fe75cc25746f))

### Refactoring

* **web:** MED-303 / calcul saisonnier du simulateur extrait, tests des règles Enercoop (RED) ([1487be0](https://github.com/MyElectricalData/myelectricaldata_new/commit/1487be03aca2b668483929673e49bbff78d8a191))
* **web:** MED-304 / règle des offres saisonnières exportée du module du simulateur ([1171d5b](https://github.com/MyElectricalData/myelectricaldata_new/commit/1171d5b13f24abba7d7823668e4a818e477354f7))
* **web:** MED-306 / règle de week-end du simulateur dans un module partagé ([f9e4b3d](https://github.com/MyElectricalData/myelectricaldata_new/commit/f9e4b3d11208714f9d440c4585e56cb7dac97484))

## [2.71.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.70.0...2.71.0) (2026-12-30)

### Features

* **api:** MED-298 / conventions tarifaires annoncées par l'API des offres ([#295](https://github.com/MyElectricalData/myelectricaldata_new/issues/295)) ([a9dad2f](https://github.com/MyElectricalData/myelectricaldata_new/commit/a9dad2f1a21c992695d9dce86b7bbbaa2238dfd1))

### Bug Fixes

* **api:** MED-307 / application directe refusée avant la lecture des offres ([2abbae8](https://github.com/MyElectricalData/myelectricaldata_new/commit/2abbae8ec7d61499309a3c3dbb6cf14530942b9a))
* **api:** MED-307 / contributions et emprunt d'identité pour un compte à rôle sans is_admin ([068ddfe](https://github.com/MyElectricalData/myelectricaldata_new/commit/068ddfebaa1f215e986021a2ec4a7532d1d759a2))
* **api:** MED-307 / fiche des prix absente ou nulle acceptée d'un compte privilégié ([352fd43](https://github.com/MyElectricalData/myelectricaldata_new/commit/352fd433dce9d82412fd39dd10a263bde95e5d9d))
* **api:** MED-307 / fiche des prix nulle dans un lot de contributions ([ab7597d](https://github.com/MyElectricalData/myelectricaldata_new/commit/ab7597dd575ca5db6cee1963b18b2e65ca350ea4))
* **api:** MED-307 / nom ou date nuls dans un lot de contributions ([34f1d3c](https://github.com/MyElectricalData/myelectricaldata_new/commit/34f1d3c447417d1f0797562d3276d8ac201d3783))
* **api:** MED-312 / un lot relit le statut après le verrou, délai du serveur reconnu ([5a85c81](https://github.com/MyElectricalData/myelectricaldata_new/commit/5a85c81fe3c37313c977d11c1d8c9cbfcc015ca0))
* **api:** MED-312 / une contribution n'est appliquée qu'une fois au catalogue ([82d29b2](https://github.com/MyElectricalData/myelectricaldata_new/commit/82d29b277c215c4663d90d7b2df13fc0aa131f80))
* **web:** MED-312 / un refus de l'API ne s'affiche plus comme une réussite ([4b3bb0c](https://github.com/MyElectricalData/myelectricaldata_new/commit/4b3bb0cb0d9092cb46c0b81708917b3a5e195791))
* **web:** MED-312 / une demande d'information refusée relit la liste ([ac6f8db](https://github.com/MyElectricalData/myelectricaldata_new/commit/ac6f8db38928a1bcc19d1bbe3d1e8a1c77a2c88f))
* **web:** MED-312 / une suppression refusée affiche la raison donnée par l'API ([fd5378b](https://github.com/MyElectricalData/myelectricaldata_new/commit/fd5378b2cb5bbfefd61ec18f557579da70e9434d))

## [2.70.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.69.0...2.70.0) (2026-12-29)

### Features

* **mqtt:** jours Zen Flex restants dans l'export MQTT générique ([092609b](https://github.com/MyElectricalData/myelectricaldata_new/commit/092609b9bebac2f2607dbbc9ea2c5576071030a9))
* **zen-flex:** jours Sobriété et Éco restants, comptés par année civile ([f3f8838](https://github.com/MyElectricalData/myelectricaldata_new/commit/f3f8838274bb24cea511b2aeb3fb319c85263fba))

### Bug Fixes

* **export:** MED-296 / jours Tempo restants alignés dans MQTT et VictoriaMetrics, demain déduit ([#298](https://github.com/MyElectricalData/myelectricaldata_new/issues/298)) ([2667750](https://github.com/MyElectricalData/myelectricaldata_new/commit/2667750cb0da8361e7a74e56bf336c4d785892a1))
* **web:** MED-296 / demain Zen Flex déduit dès son annonce, légende Tempo à 301 jours bleus ([fe11220](https://github.com/MyElectricalData/myelectricaldata_new/commit/fe112202cf774224d554cbd75b5a26f1267ee3d1))

## [2.69.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.68.5...2.69.0) (2026-12-29)

### Features

* **client:** MED-295 / la carte du PDL dit si les exports suivent votre valeur ou celle d'Enedis ([389ff8e](https://github.com/MyElectricalData/myelectricaldata_new/commit/389ff8eb4e6f05de8943552427fc311d0442ded5))

### Bug Fixes

* **client:** MED-295 / corrections de la revue sur l'origine du contrat ([4938583](https://github.com/MyElectricalData/myelectricaldata_new/commit/4938583291fb41401de9ddeebd5b88aff832d8c7))
* **client:** MED-295 / une puissance ou une plage saisie à la main est suivie par les exports ([ce53125](https://github.com/MyElectricalData/myelectricaldata_new/commit/ce53125c9754dcc14e9dd0071116e85705f93914))

## [2.68.5](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.68.4...2.68.5) (2026-12-29)

### Bug Fixes

* **client:** MED-294 / corrections de la revue sur l'enregistrement du contrat ([896d291](https://github.com/MyElectricalData/myelectricaldata_new/commit/896d291e7eba87947f7a1b368f5b811ca2bb9440))
* **client:** MED-294 / heures creuses et puissance enregistrées aussi sur la passerelle ([7aa96d2](https://github.com/MyElectricalData/myelectricaldata_new/commit/7aa96d2dcfbb9dcfcc9582564d78b0ffaa92d8cb)), closes [#293](https://github.com/MyElectricalData/myelectricaldata_new/issues/293)
* **client:** MED-294 / un refus de la passerelle n'est journalisé qu'une fois ([acec27d](https://github.com/MyElectricalData/myelectricaldata_new/commit/acec27d8fc06f3d11d7d83d9d7142b629a13662a))
* **client:** MED-294 / une saisie en attente ne bloque plus les suivantes après un rechargement ([e866121](https://github.com/MyElectricalData/myelectricaldata_new/commit/e866121b364e7aea959d0c950aa42b43f05e131e))

## [2.68.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.68.3...2.68.4) (2026-12-29)

### Bug Fixes

* **exports:** MED-293 / corrections de la revue sur la bascule de séries et le retrait d'offre ([f14f359](https://github.com/MyElectricalData/myelectricaldata_new/commit/f14f35931aa180bb13a198f7f23a0ad08beb2c63))
* **exports:** MED-293 / l'offre choisie dans le client décide des exports ([c2ee35d](https://github.com/MyElectricalData/myelectricaldata_new/commit/c2ee35daba1418ab9f0ce5e9d4d8b57c43f3caca))
* **exports:** MED-293 / séries du panneau Énergie changées, sans heure en double ([2b66f76](https://github.com/MyElectricalData/myelectricaldata_new/commit/2b66f768d1acafd98c6c322c35cc20e19c839e1d))
* **web:** MED-293 / heures creuses de l'offre choisie dans les pages de consommation ([3eaad4e](https://github.com/MyElectricalData/myelectricaldata_new/commit/3eaad4e36b44d0707052de127658d7f754517a29))

## [2.68.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.68.2...2.68.3) (2026-12-28)

### Bug Fixes

* **offers:** MED-290 / panne de lecture signalée aussitôt, document refusé libéré ([9f799be](https://github.com/MyElectricalData/myelectricaldata_new/commit/9f799be1b51970221da96e953049c064258961ac))

### Performance

* **offers:** MED-290 / documents d'un fournisseur lus deux à la fois ([a6224f2](https://github.com/MyElectricalData/myelectricaldata_new/commit/a6224f2f64eecacf71bdc6a9a0af1e0ea0bea08b))
* **offers:** MED-290 / lecture des grilles PDF deux fois moins coûteuse ([9217d9e](https://github.com/MyElectricalData/myelectricaldata_new/commit/9217d9eacf63554332dd35fbe2dd6feedb5ee801))

## [2.68.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.68.1...2.68.2) (2026-12-28)

### Bug Fixes

* **export:** MED-286 / calendrier Tempo vide, export Home Assistant arrêté au lieu d'être rangé en bleu ([23ef07f](https://github.com/MyElectricalData/myelectricaldata_new/commit/23ef07fc877d04671698fff89587c8673cd13117))
* **export:** MED-286 / import Complet, historique épargné non réécrit si le calendrier se remplit pendant l'import ([4f9eb2a](https://github.com/MyElectricalData/myelectricaldata_new/commit/4f9eb2a2e2234d5109eacd58d532285cb0c0c985))
* **export:** MED-286 / Zen Flex par type de jour, historique conservé à l'import Complet sans calendrier ([f42c2fe](https://github.com/MyElectricalData/myelectricaldata_new/commit/f42c2fee6f1e609c0f32af078707d9bb58943ea0))
* **export:** MED-286 / Zen Flex, calendrier synchronisé pour un PDL inactif encore exporté vers Home Assistant ([50c5254](https://github.com/MyElectricalData/myelectricaldata_new/commit/50c52540ee150b188661af15fd11b796a3c7c1ee))

## [2.68.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.68.0...2.68.1) (2026-12-28)

### Bug Fixes

* **offers:** MED-290 / Heures Eco en Base refusée si son prix quitte le tarif réglementé ([7125018](https://github.com/MyElectricalData/myelectricaldata_new/commit/7125018c7bc7068ff0a5972454d878102cca45a6))
* **offers:** MED-290 / une offre non lue n'est plus dite absente, 902 offres lues ([e9a0710](https://github.com/MyElectricalData/myelectricaldata_new/commit/e9a07106fb8967bb2e1518637c9d719c5aef2a5b))
* **web:** MED-290 / onglet « Non suivies » dans l'aperçu des tarifs ([2280e3b](https://github.com/MyElectricalData/myelectricaldata_new/commit/2280e3baf6008149e6a4a2aa3f309a3997112f51))

## [2.68.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.67.0...2.68.0) (2026-12-28)

### Features

* **export:** séries Zen Flex par type de jour dans le panneau Énergie ([8512356](https://github.com/MyElectricalData/myelectricaldata_new/commit/8512356e6798c68e13eda1cb16350d4131f13f91)), closes [#291](https://github.com/MyElectricalData/myelectricaldata_new/issues/291)

### Bug Fixes

* **api:** MED-285 / export HA, activation des séries Zen Flex par type de jour sans heures en double ([64a00cb](https://github.com/MyElectricalData/myelectricaldata_new/commit/64a00cb5b4374be7b9dac2f528e1e315ae626690))
* **api:** MED-285 / export HA, activation Zen Flex par type de jour après un import partiel ou sans coût total ([974221d](https://github.com/MyElectricalData/myelectricaldata_new/commit/974221dd4495c98e4a88f90d12f1b1698565c8c8))
* **api:** MED-285 / export HA, historique de consommation perdu quand seule la production a un point de reprise ([345b73b](https://github.com/MyElectricalData/myelectricaldata_new/commit/345b73b005f392348d1fa5d93b39397109fc64d5))
* **api:** MED-285 / export HA, jours sautés ou historique incomplet au changement de découpage Zen Flex ([8fcef75](https://github.com/MyElectricalData/myelectricaldata_new/commit/8fcef75519c918ed08b38215237ed3828b517781))
* **web:** MED-285 / avertissements de l'export HA affichés (jours absents des calendriers Tempo et Zen Flex) ([b4d7ed1](https://github.com/MyElectricalData/myelectricaldata_new/commit/b4d7ed13456c03fe8a25fbf303baf7940c92f8eb))

## [2.67.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.66.0...2.67.0) (2026-12-28)

### Features

* **api:** MED-283 / grilles des fournisseurs lues pour de vrai, six scrapers retirés, adresses internes refusées ([4a08558](https://github.com/MyElectricalData/myelectricaldata_new/commit/4a08558d857c0e905b70e8da0784fde789fd2080))
* **api:** MED-283 / migration des adresses périmées d'Alterna et d'ALPIQ ([258ba43](https://github.com/MyElectricalData/myelectricaldata_new/commit/258ba43f5d635d77168a2c405667f0f100227027))
* **web:** MED-283 / lecture partielle nommée et fournisseurs sans synchronisation listés à part ([739bf2b](https://github.com/MyElectricalData/myelectricaldata_new/commit/739bf2b86c4539c66f6782956806cad3f4723a71))

### Bug Fixes

* **api:** MED-283 / revue : colonnes, unité et dates contrôlées, grille servie deux fois nommée, réponse compressée refusée ([0070b1d](https://github.com/MyElectricalData/myelectricaldata_new/commit/0070b1d473d89771f8e92947962054cf3a2f1db4))
* **api:** MED-283 / revue : migration des adresses par défaut verrouillée et étendue à EDF, TotalEnergies et Mint ([fab062b](https://github.com/MyElectricalData/myelectricaldata_new/commit/fab062b7b2d404cf2c77333c1e4aa85ed9e90f7d))

## [2.66.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.65.0...2.66.0) (2026-12-28)

### Features

* **api:** MED-284 / coûts exportés vers Home Assistant à la grille réglementée en vigueur chaque jour ([f14195d](https://github.com/MyElectricalData/myelectricaldata_new/commit/f14195d0f64cebe640d708c2c842c11925e05a69))
* **api:** MED-284 / historique des tarifs réglementés d'EDF au catalogue, août 2023 à juillet 2026 ([519e457](https://github.com/MyElectricalData/myelectricaldata_new/commit/519e457b62ec25406a88dca9928b1a9ea94d29ca))
* **web:** MED-284 / calcul des coûts jour par jour aux grilles réglementées en vigueur ([f2026e7](https://github.com/MyElectricalData/myelectricaldata_new/commit/f2026e7e748bcb4d36ab97e4ee0592fdf36e0baa))
* **web:** MED-284 / carte au prix en vigueur, taxes du mois consommé et jours sans grille signalés ([ed4462d](https://github.com/MyElectricalData/myelectricaldata_new/commit/ed4462dba6b6c8d100847d9feb3b3467bcfcbc7b))

### Bug Fixes

* **api:** MED-284 / la synchro du client efface une date de validité devenue nulle sur la passerelle ([27bdb83](https://github.com/MyElectricalData/myelectricaldata_new/commit/27bdb83999afc0f01dd658b9bc2c211442ffac18))
* **api:** MED-284 / revue : Base 18 à 36 kVA historisée, période d'août 2025 ajoutée si absente ([cd65ddd](https://github.com/MyElectricalData/myelectricaldata_new/commit/cd65ddd363cdf6a8cb67f4cb430077cc2e0658de))
* **web:** MED-284 / à début égal, la grille réglementée qui finit le plus tard l'emporte ([3a6d23b](https://github.com/MyElectricalData/myelectricaldata_new/commit/3a6d23b1e305ab2d26300664d5ff1bf3139b6d95))

## [2.65.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.64.6...2.65.0) (2026-12-28)

### Features

* **web:** MED-282 / l'aperçu d'un fournisseur fait choisir les créations et les fermetures ([7ad1254](https://github.com/MyElectricalData/myelectricaldata_new/commit/7ad125419b87f5896affc8580b18b457c35a826a))

### Bug Fixes

* **api:** MED-282 / ALPIQ garde l'offre lisible quand l'autre ne l'est pas ([43b2ee6](https://github.com/MyElectricalData/myelectricaldata_new/commit/43b2ee6e632063d78de50cad856708e75c11ece4))
* **api:** MED-282 / la synchro d'un fournisseur n'écrit que le plan prévisualisé ([a2ef716](https://github.com/MyElectricalData/myelectricaldata_new/commit/a2ef71623cce77113225150dcfc224e24f692a23))
* **api:** MED-282 / message d'une lecture impossible valable pour tout nom de fournisseur ([a4491d4](https://github.com/MyElectricalData/myelectricaldata_new/commit/a4491d479e197e8530f76e67f316e74c858ce8cf))
* **api:** MED-282 / motif de refus d'une synchro nommé sans ressembler à un code OAuth ([2328ccf](https://github.com/MyElectricalData/myelectricaldata_new/commit/2328ccf60cf318e98cc14851f426efdae0a2aca8))
* **api:** MED-282 / prix codés en dur signalés par ALPIQ, Priméo et Vattenfall ([777bd80](https://github.com/MyElectricalData/myelectricaldata_new/commit/777bd80d40906054976a1945c53a2a209b3f28d4))
* **api:** MED-282 / revue : motifs de refus lisibles, verrou des grilles, prix en dur d'ALPIQ et Vattenfall refusés ([9ced6dd](https://github.com/MyElectricalData/myelectricaldata_new/commit/9ced6dd15304fa284fb629f7ee35446c4f57ccf7))
* **web:** MED-282 / le motif d'un aperçu en échec disparaît à l'aperçu suivant ([df01923](https://github.com/MyElectricalData/myelectricaldata_new/commit/df019235b2d07dce8f10ecca1f3574a0383bc6eb))
* **web:** MED-282 / libellé des nouvelles offres et historique documenté ([b79d3b1](https://github.com/MyElectricalData/myelectricaldata_new/commit/b79d3b12ec64ec99b886381229bc41bdc4bffe79))

### Refactoring

* **api:** MED-282 / règles de grille du catalogue dans un module de service ([011b778](https://github.com/MyElectricalData/myelectricaldata_new/commit/011b778f9f056532fe70ebfd80259a5462283fd1))

## [2.64.6](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.64.5...2.64.6) (2026-12-28)

### Bug Fixes

* **api:** MED-288 / aucun secret, jeton ni code dans les journaux ([1889b8c](https://github.com/MyElectricalData/myelectricaldata_new/commit/1889b8c6a35b0699afd2bd47e72125b89a5c0328))
* **api:** MED-288 / fuites trouvées en revue : WebSocket, DETAIL PostgreSQL, URL imbriquée ([e1d212f](https://github.com/MyElectricalData/myelectricaldata_new/commit/e1d212f3704a90da9779e0dac0d978c52e0da631))
* **api:** MED-288 / identifiants d'URL masqués dans toutes les lignes et les traces ([cb3d87e](https://github.com/MyElectricalData/myelectricaldata_new/commit/cb3d87e601fd2876b2151460a0198fbf982ca7aa))
* **web:** MED-288 / cause d'un backend muet au journal d'accès nginx ([156d0b5](https://github.com/MyElectricalData/myelectricaldata_new/commit/156d0b5bc5a8fb00ca650bb36f52632fe42dba9d))
* **web:** MED-288 / journal d'accès nginx sans paramètres d'URL ni Referer ([e7f4850](https://github.com/MyElectricalData/myelectricaldata_new/commit/e7f485061ed9c2bb10df06c7fa20d33560967710))
* **web:** MED-288 / ni mot de passe, ni jeton, ni code dans la console et les erreurs nginx ([0206c15](https://github.com/MyElectricalData/myelectricaldata_new/commit/0206c15eb3ab5a5cc459f4e6fbf37f11a40d5a82))

## [2.64.5](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.64.4...2.64.5) (2026-12-28)

### Bug Fixes

* **api:** MED-287 / revue : un en-tête Basic en latin-1 est un mauvais secret, pas des identifiants absents ([e6554d9](https://github.com/MyElectricalData/myelectricaldata_new/commit/e6554d924d64afa91460af7790ea476173d4add4))
* **api:** MED-287 / un secret, un jeton ou un mot de passe hors norme ne donne plus d'erreur 500 ([d073ea8](https://github.com/MyElectricalData/myelectricaldata_new/commit/d073ea88fe45a486e3459dead31bf14ed5ddc609))
* **web:** MED-287 / le refus d'un changement de mot de passe s'affiche dans les paramètres ([17c5258](https://github.com/MyElectricalData/myelectricaldata_new/commit/17c52588994099fdadec7f6413430b9f56087d73))
* **web:** MED-287 / paramètres : ancien mot de passe faux et échec de régénération du secret annoncés en français ([6fdb448](https://github.com/MyElectricalData/myelectricaldata_new/commit/6fdb448f057baa3109e482135507a0080335d911))

## [2.64.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.64.3...2.64.4) (2026-12-28)

### Bug Fixes

* **api:** MED-281 / dates des versions client relues avec leur fuseau sous SQLite ([632f19b](https://github.com/MyElectricalData/myelectricaldata_new/commit/632f19bb88e278b0c40c9ac7d3068e1066191f6d))
* **api:** MED-281 / scraper EDF lit la grille Tarif Bleu du 01/08/2026 et refuse une ligne inattendue ([8d7a5e9](https://github.com/MyElectricalData/myelectricaldata_new/commit/8d7a5e9666e0ec084748196a563242159b7b943d))
* **api:** MED-281 / scraper EDF refuse une option sans ligne ou une ligne réduite à sa puissance ([f26b125](https://github.com/MyElectricalData/myelectricaldata_new/commit/f26b1256d6709f657c368576aaed3117cd9ba9a4))

## [2.64.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.64.2...2.64.3) (2026-12-28)

### Bug Fixes

* **api:** MED-280 / revue : refus de file comptés, batch sans alerte par refus, cache rendu par paquets ([90cebc5](https://github.com/MyElectricalData/myelectricaldata_new/commit/90cebc519d86d4aaabb9b268303a9fb1bd271adf))

### Performance

* **api:** MED-280 / lectures du cache Enedis groupées, refus locaux non journalisés ([266dcd8](https://github.com/MyElectricalData/myelectricaldata_new/commit/266dcd85a3dba95b440ad6c68b2b8515e114459a))
* **api:** MED-280 / propriété du PDL et jeton global lus par colonnes ([7248627](https://github.com/MyElectricalData/myelectricaldata_new/commit/72486276451111360e5de9b8e72c10964688569d))

## [2.64.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.64.1...2.64.2) (2026-12-24)

### Bug Fixes

* **api:** MED-258 / revue : réservation Valkey alignée sur l'instant de la capture ([60612b4](https://github.com/MyElectricalData/myelectricaldata_new/commit/60612b4ec62f3b9dd94ca3ba76c99f7b8a66a0c9))
* **api:** MED-258 / versions client dédoublonnées dans Valkey, un écrivain par worker, commit avant purge de cache ([d3656b3](https://github.com/MyElectricalData/myelectricaldata_new/commit/d3656b32d18825146306b0d9ba0ae994b0c12452))

## [2.64.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.64.0...2.64.1) (2026-12-23)

### Bug Fixes

* **web:** MED-279 / le don PayPal passe par paypal.me ([cb3fc3e](https://github.com/MyElectricalData/myelectricaldata_new/commit/cb3fc3eccaa66719d435945dcd9155f0392db410))
* **web:** MED-279 / le QR code PayPal devient un QR standard, lisible par plus de lecteurs ([8792153](https://github.com/MyElectricalData/myelectricaldata_new/commit/879215314bcb235ca734db0eeda55fbd3b46cfc3))

## [2.64.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.63.5...2.64.0) (2026-12-22)

### Features

* **api:** MED-271 / prévision Tempo : les P(rouge) des derniers candidats du mois se partagent les rouges requis ([497e35b](https://github.com/MyElectricalData/myelectricaldata_new/commit/497e35b06535af6c5d800a52025c2c87a7f76169))

### Bug Fixes

* **api:** MED-271 / cle de cache tempo:forecast versionnee par MODEL_VERSION ([3e85424](https://github.com/MyElectricalData/myelectricaldata_new/commit/3e854245691538b009241e26e9a5f37c9e6d77e4))
* **api:** MED-271 / invariant de somme : horizon complet, somme a 100,0 % et blanc avant arrondi ([45fe3c5](https://github.com/MyElectricalData/myelectricaldata_new/commit/45fe3c51f7f1a9979cfb28f21e1264b3e0686348))

## [2.63.5](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.63.4...2.63.5) (2026-12-22)

### Bug Fixes

* **api:** MED-277 / export HA : quotidien sur 25 heures en octobre, courbe partielle au-dessus du quotidien loggée ([d26c4f1](https://github.com/MyElectricalData/myelectricaldata_new/commit/d26c4f11dcb070af0e8b3102de7247dc9a06a277))
* **api:** MED-277 / export HA : repli sur le relevé quotidien jour par jour quand la courbe s'arrête avant ([22451df](https://github.com/MyElectricalData/myelectricaldata_new/commit/22451df5f323510a0ff8e2be3bff8c8b6af67c42))
* **api:** MED-277 / export HA : reste du quotidien sur les heures sans courbe, heures locales du jour ([58bf969](https://github.com/MyElectricalData/myelectricaldata_new/commit/58bf9691643bbc0f298785693ed8947e6585a501))

## [2.63.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.63.3...2.63.4) (2026-12-21)

### Bug Fixes

* **api:** MED-274 / revue : historique Tempo controle depuis le 11/12/2015, garde posee apres commit ou refus HTTP de RTE, J-1 hors du rejeu ([a7b3039](https://github.com/MyElectricalData/myelectricaldata_new/commit/a7b3039bb8fcccc5cb80bdffd3affecb85318c71))
* **api:** MED-274 / Tempo : rejouer aussi les trous d'un ou deux jours, une relance par jour manquant et par jour ([ebb815d](https://github.com/MyElectricalData/myelectricaldata_new/commit/ebb815dc17df38a99894aeedb5b229c6758e10c6))
* **api:** MED-274 / verify : trou Tempo demande a RTE de la veille au surlendemain (3 jours minimum) ([ea0ac6d](https://github.com/MyElectricalData/myelectricaldata_new/commit/ea0ac6daf16e045dc1fe859e869acb7c2000c077))

## [2.63.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.63.2...2.63.3) (2026-12-21)

### Bug Fixes

* **web:** MED-273 / page Euro : bandeau des jours Tempo sans couleur exclus des euros et des kWh ([7eb25d5](https://github.com/MyElectricalData/myelectricaldata_new/commit/7eb25d56f2ea2271953dc57d8293424793b15c16))
* **web:** MED-273 / page Euro : couleurs Tempo depuis la plus ancienne periode analysee, jour sans couleur non chiffre ([ac440f3](https://github.com/MyElectricalData/myelectricaldata_new/commit/ac440f38974a45f36887cda67bda56ef6acc5f04))
* **web:** MED-273 / revue : bandeau Tempo hors des sections repliables, pas de comparaison face a une periode sans jour chiffre ([b09f1d7](https://github.com/MyElectricalData/myelectricaldata_new/commit/b09f1d7e8fa07533166e2e06909bb1fd7f08c382))

## [2.63.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.63.1...2.63.2) (2026-12-21)

### Bug Fixes

* **web:** MED-269 / page Euro : couleur Tempo du jour Tempo 6 h-6 h et HC/HP a l heure de Paris ([4c5ce2d](https://github.com/MyElectricalData/myelectricaldata_new/commit/4c5ce2d818900356985d8493ec99f70ba360990a))
* **web:** MED-269 / page Euro : mois et jours du detail mensuel au jour de Paris, libelle de mois sans decalage de fuseau ([95761fd](https://github.com/MyElectricalData/myelectricaldata_new/commit/95761fd64c8d3698f9d42c8dda40d9b3e801d985))
* **web:** MED-269 / revue Codex : jour de Paris pour les periodes et les plages creuses, formateurs Intl reutilises ([4b23b42](https://github.com/MyElectricalData/myelectricaldata_new/commit/4b23b42231750c88961f30876509fdde12a2650c))

## [2.63.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.63.0...2.63.1) (2026-12-21)

### Bug Fixes

* **api:** MED-268 / lot detaille : un jour partiel du cache redemande a Enedis n est plus servi deux fois ([956bca1](https://github.com/MyElectricalData/myelectricaldata_new/commit/956bca11208c47976b7060231198a08b8e3ad3ab))
* **web:** MED-268 / heure repetee du passage a l heure d hiver gardee : dedoublonnage sur (date, rang) ([41463d4](https://github.com/MyElectricalData/myelectricaldata_new/commit/41463d4ecc0c937710060433c852849f5f867338))

## [2.63.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.62.1...2.63.0) (2026-12-21)

### Features

* **api:** MED-270 / prévision Tempo : tunnel mensuel des jours rouges de la CRE ([ef68ecb](https://github.com/MyElectricalData/myelectricaldata_new/commit/ef68ecbd2e47fb7d90fd4dfff7bc2c24deb8d9bb))
* **api:** MED-270 / stock du seuil rouge au taux du mois ramené à la saison ([b5dcf38](https://github.com/MyElectricalData/myelectricaldata_new/commit/b5dcf38eda219628c1a2f20ad6a8a4501270d578))

### Bug Fixes

* **api:** MED-270 / tunnel rouge : rouge publié plus loin, borne du mois précédent, stock ouvert ([207c617](https://github.com/MyElectricalData/myelectricaldata_new/commit/207c617df51abdc2272c2934646217ee405f2164))

## [2.62.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.62.0...2.62.1) (2026-12-21)

### Bug Fixes

* **api:** MED-267 / jours Tempo : bornes inclusives sur le jour civil, premier jour plus exclu au portail ([f8cf131](https://github.com/MyElectricalData/myelectricaldata_new/commit/f8cf131d0db3ef3972c3b2f4b33d065408be1781))
* **web:** MED-267 / jour Tempo 6 h-6 h : tempoDayOf, agregation et cout Tempo en fonctions pures ([5fdb2a4](https://github.com/MyElectricalData/myelectricaldata_new/commit/5fdb2a4e5d7f0afb8cc634cae5f64e6e9669e3ce))
* **web:** MED-267 / simulateur : offres Tempo chiffrees sur la journee Tempo 6 h-6 h ([ad9ea54](https://github.com/MyElectricalData/myelectricaldata_new/commit/ad9ea54f45fb491f517fec92d0c5dcebc12a3a96))

## [2.62.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.61.0...2.62.0) (2026-12-21)

### Features

* **web:** MED-264 / periodes tirees du cache, EJP par saison, offres non chiffrables, copie du catalogue (fonctions pures) ([e5e646b](https://github.com/MyElectricalData/myelectricaldata_new/commit/e5e646b9abe39136a586f88f766166fe0ef30d09))
* **web:** MED-264 / simulateur : annees tirees du cache, periode initiale sur la donnee locale, selecteur avant le premier resultat ([ae61b64](https://github.com/MyElectricalData/myelectricaldata_new/commit/ae61b642e98f06efc8d63db30070c10de0e85a14))
* **web:** MED-264 / simulateur : copie du catalogue des offres au premier acces en mode client ([cf89145](https://github.com/MyElectricalData/myelectricaldata_new/commit/cf89145d6a810fe40f7f563da153b13f8476f96a))
* **web:** MED-264 / simulateur : EJP a 22 jours par saison, offres Tempo et EJP sans couleur hors classement ([75fe872](https://github.com/MyElectricalData/myelectricaldata_new/commit/75fe8725b1ce18f32e4f2e3e5ecd1f9bd3971daa))
* **web:** MED-264 / simulateur : offres saisonnieres a jour de pointe non chiffrables sans couleur Tempo ([6fe3d34](https://github.com/MyElectricalData/myelectricaldata_new/commit/6fe3d3464b7070c0d85664121773f3ac15f8b19f))

### Bug Fixes

* **web:** MED-264 / copie du catalogue : ne pas relancer une copie si le catalogue est arrive pendant l'attente ([ee84471](https://github.com/MyElectricalData/myelectricaldata_new/commit/ee84471a9b7fa36dea6e06bf090768885f0eb3b1))
* **web:** MED-264 / revue : relance sur choix de periode, copie du catalogue deja en cours, historique troue, textes EJP ([94fe31a](https://github.com/MyElectricalData/myelectricaldata_new/commit/94fe31ad807c92dee5113d3ac46280a429e996c8))

## [2.61.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.60.3...2.61.0) (2026-12-20)

### Features

* **web:** MED-263 / simulateur visible dans le client local (menu, lien Contribuez vers la passerelle) ([0c3146c](https://github.com/MyElectricalData/myelectricaldata_new/commit/0c3146cd34cf09b7e822d362fbaf5160e4216751)), closes [#286](https://github.com/MyElectricalData/myelectricaldata_new/issues/286)

## [2.60.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.60.2...2.60.3) (2026-12-19)

### Bug Fixes

* **api:** MED-261 / dailyweek_MP de la carte Linky lu de la PMA au lieu de la courbe ([#285](https://github.com/MyElectricalData/myelectricaldata_new/issues/285)) ([564c07e](https://github.com/MyElectricalData/myelectricaldata_new/commit/564c07ee864e674ff3e0de402e69427308227025)), closes [#211](https://github.com/MyElectricalData/myelectricaldata_new/issues/211)
* **api:** MED-261 / revue : dépassement comparé en VA, heure de PMA bornée ([5dde156](https://github.com/MyElectricalData/myelectricaldata_new/commit/5dde156dec1945089f6477046370a9ea0a63406c))

## [2.60.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.60.1...2.60.2) (2026-12-19)

### Performance

* **api:** MED-240 / compteur d'auth : vidage des minutes restantes à l'arrêt du worker ([56e6651](https://github.com/MyElectricalData/myelectricaldata_new/commit/56e66511b0613b04640ecd6b2c51cea924346e8b))
* **api:** MED-240 / compteur d'auth : vidage hors du pic, causes croisées avec l'issue ([223bb15](https://github.com/MyElectricalData/myelectricaldata_new/commit/223bb154f19f647ae65847a5f1177f8986d01577))
* **api:** MED-240 / compteur par minute des issues du cache d'authentification client_secret ([149d7bb](https://github.com/MyElectricalData/myelectricaldata_new/commit/149d7bb1f31d93509f8dee6b214c83915180216f))

## [2.60.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.60.0...2.60.1) (2026-12-18)

### Bug Fixes

* **api:** MED-259 / relecture VictoriaMetrics sur 5 ans avec l'horodatage réel des points ([162f075](https://github.com/MyElectricalData/myelectricaldata_new/commit/162f07527b031f535e21801f8933aaf772edea66))
* **api:** MED-259 / revue : relecture VM encadrée par deux lectures d'horodatages, fenêtre de 30 ans ([a08bd02](https://github.com/MyElectricalData/myelectricaldata_new/commit/a08bd02dca26d4d473306dfaeed81dc70fe96b6b))

## [2.60.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.59.0...2.60.0) (2026-12-18)

### Features

* **client:** MED-257 / export VictoriaMetrics/InfluxDB : energy_wh et power_w sur la courbe detailed ([b72fc1c](https://github.com/MyElectricalData/myelectricaldata_new/commit/b72fc1c4a2296a7360e211821a0a6878e1865f5c))

### Refactoring

* **client:** MED-257 / revue : power_w sans pas connu, exemple PromQL en fenêtre glissante ([24be852](https://github.com/MyElectricalData/myelectricaldata_new/commit/24be852a302c71a7a4ba33293b856aa5c3c59cd6))

## [2.59.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.58.0...2.59.0) (2026-12-18)

### Features

* **api:** MED-240 / cache d'authentification client_secret partagé dans Valkey (C3) ([55fd5b4](https://github.com/MyElectricalData/myelectricaldata_new/commit/55fd5b4fe849f7ebae1229d9f982aafc2ae00b64))

### Bug Fixes

* **api:** MED-240 / cache d'auth partagé : époque évincée, TTL glissant, une seule attente Valkey ([08e322c](https://github.com/MyElectricalData/myelectricaldata_new/commit/08e322c7bbcc2f064fd2b4ffc1cacab1298a5df3))

### Refactoring

* **api:** MED-240 / retrait du micro-cache de GET /api/pdl (C2) ([cfe63d8](https://github.com/MyElectricalData/myelectricaldata_new/commit/cfe63d8546d8513667214c73e0936bf1017ccbec))

## [2.58.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.57.1...2.58.0) (2026-12-18)

### Features

* **exporter:** MED-253 / séries heures creuses et pleines de l'export VictoriaMetrics/InfluxDB ([cd6b16e](https://github.com/MyElectricalData/myelectricaldata_new/commit/cd6b16eca2f1cfc431ecccaeb5430cad183e504f))

### Bug Fixes

* **exporter:** MED-253 / total du mois HA, MQTT et VM juste si la période d'analyse commence en cours de mois, revue de l'export HC/HP ([d655730](https://github.com/MyElectricalData/myelectricaldata_new/commit/d65573027d53c490f47ef2e373fc516be43a74fc))

## [2.57.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.57.0...2.57.1) (2026-12-18)

### Bug Fixes

* **client:** MED-254 / message lisible pour l'enveloppe d'erreur JSON de la passerelle ([ab3b1fc](https://github.com/MyElectricalData/myelectricaldata_new/commit/ab3b1fc69cabb74c3fed1f7f2178d65b564359c4))
* **client:** MED-254 / POST /sync/pdl-list répond un 502 explicite quand la passerelle est indisponible ([78dd0d2](https://github.com/MyElectricalData/myelectricaldata_new/commit/78dd0d2a01a7f8a3e149489505a11e51f35c2b3c)), closes [#281](https://github.com/MyElectricalData/myelectricaldata_new/issues/281)

## [2.57.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.56.3...2.57.0) (2026-12-18)

### Features

* **web:** MED-255 / alerte de couverture partielle dans le simulateur ([755e7c5](https://github.com/MyElectricalData/myelectricaldata_new/commit/755e7c577db0491148f418f2d192732a0de856b7))
* **web:** MED-255 / utilitaire de couverture des donnees du simulateur ([4dce838](https://github.com/MyElectricalData/myelectricaldata_new/commit/4dce838569bac36b83f4aa4b61c48078e19cb6a4))

### Bug Fixes

* **web:** MED-255 / corrections de la revue de la couverture du simulateur ([3810c70](https://github.com/MyElectricalData/myelectricaldata_new/commit/3810c70d205643b6cf2013f84e8d3da7ac37954a))
* **web:** MED-255 / tolerance de fin jugee sur la fin de la plage et espace du texte A propos ([7a05a17](https://github.com/MyElectricalData/myelectricaldata_new/commit/7a05a173a506ef9398cd43304295a99403052b32))

## [2.56.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.56.2...2.56.3) (2026-12-17)

### Bug Fixes

* **api:** MED-252 / accepte un Host avec point final (www.v2.myelectricaldata.fr.) ([26575a5](https://github.com/MyElectricalData/myelectricaldata_new/commit/26575a5f14f9d3d803ced4ba4c53b91d6668ea1f)), closes [#283](https://github.com/MyElectricalData/myelectricaldata_new/issues/283)
* **api:** MED-252 / normalise aussi les entrées ALLOWED_HOSTS écrites avec un point final ([d5e38e7](https://github.com/MyElectricalData/myelectricaldata_new/commit/d5e38e7e7f9b9df187364cd8efc8aa52d3e5136b)), closes [#283](https://github.com/MyElectricalData/myelectricaldata_new/issues/283)

## [2.56.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.56.1...2.56.2) (2026-12-17)

### Bug Fixes

* **admin:** MED-249 / couleurs et ordre du graphe d'historique des versions ([41746cf](https://github.com/MyElectricalData/myelectricaldata_new/commit/41746cf841c8f6fec9b83d08ebb5f7eaec666ad7))

## [2.56.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.56.0...2.56.1) (2026-12-17)

### Bug Fixes

* **web:** MED-251 / la confirmation du partage couvre tout l'ecran meme quand le popup a defile ([f9cf8b3](https://github.com/MyElectricalData/myelectricaldata_new/commit/f9cf8b303ce82241069ba2032578165ec73f0b81))

## [2.56.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.55.0...2.56.0) (2026-12-17)

### Features

* **api:** MED-240 / cache partagé de /api/consumption-france ([5ec707d](https://github.com/MyElectricalData/myelectricaldata_new/commit/5ec707d8f9952549121963eec3e4537582765a1d))
* **api:** MED-240 / micro-cache de GET /api/pdl pour les clients client_secret ([44b4016](https://github.com/MyElectricalData/myelectricaldata_new/commit/44b4016eb8b340d0457ba2069cb491cf30557482))

### Bug Fixes

* **api:** MED-240 / /api/pdl rend la connexion PG avant l'écriture du micro-cache ([5ae5b1d](https://github.com/MyElectricalData/myelectricaldata_new/commit/5ae5b1d91e60ebd563570c6ed24fe49a6e2f362d))

## [2.55.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.54.0...2.55.0) (2026-12-17)

### Features

* **client:** MED-251 / rapport de debug masque, partage admin et formulaires d'issue GitHub ([7f6096b](https://github.com/MyElectricalData/myelectricaldata_new/commit/7f6096b6c0d2b8c8a83db6f218817a012923b8f5))
* **web:** MED-251 / bouton GitHub, popup Signaler un probleme, rapport de debug et partage admin ([067bc7a](https://github.com/MyElectricalData/myelectricaldata_new/commit/067bc7ab42b77b008839e6b6ee281ab7aad49515))

### Bug Fixes

* **client:** MED-251 / masquage jusqu'au dernier @ d'une URL, masquage avant troncature, secrets connus ([181a36a](https://github.com/MyElectricalData/myelectricaldata_new/commit/181a36abeccbe340124c56b48be0ef2725898cdf))
* **client:** MED-251 / masquage par union de zones (motifs et valeurs connues sur le texte d'origine) ([853a4f7](https://github.com/MyElectricalData/myelectricaldata_new/commit/853a4f79871b4fee8ea54ab4221a1009841416d3))
* **client:** MED-251 / revue : masquage des valeurs a guillemets et etat reel du partage admin ([63bac84](https://github.com/MyElectricalData/myelectricaldata_new/commit/63bac849a6a681cac3e61646aefcd9ba7241d051))
* **client:** MED-251 / URL a identifiants gourmande jusqu'au dernier @, motifs avant valeurs connues ([98c3819](https://github.com/MyElectricalData/myelectricaldata_new/commit/98c381928462205c844616b32d39c6f22331a9b5))
* **web:** MED-251 / revue : popup signalement, relecture du partage, copie sans presse-papiers, focus ([9592488](https://github.com/MyElectricalData/myelectricaldata_new/commit/9592488a3c58fe419f447ec7cc2e276da6ded1ea))
* **web:** MED-251 / verify : Tab reste dans le popup meme quand le focus tombe sur le body ([06eb200](https://github.com/MyElectricalData/myelectricaldata_new/commit/06eb2007ae610a58b36e4c31c5bca78d802ed94b))

## [2.54.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.53.0...2.54.0) (2026-12-17)

### Features

* **admin:** MED-249 / filtre des utilisateurs par état de leur client ([afcc3be](https://github.com/MyElectricalData/myelectricaldata_new/commit/afcc3be63633493c0a1dcb96adbda6b88a25ddac))
* **admin:** MED-249 / historique quotidien des versions de clients ([03af641](https://github.com/MyElectricalData/myelectricaldata_new/commit/03af641ba92dccd08a5da5835bec8c066d7cffc3))
* **admin:** MED-249 / statistiques des clients vus sur 7, 30 ou 90 jours ([846ae20](https://github.com/MyElectricalData/myelectricaldata_new/commit/846ae20ae7d996cd57151b13c0ef3d96b204cd14))

### Bug Fixes

* **admin:** MED-249 / MyElectricalData-Client/1.0 = client local 1.9.0 à 2.0.0, pas le client V1 ([e9d2ac1](https://github.com/MyElectricalData/myelectricaldata_new/commit/e9d2ac14d34e40c9e1e73f73b62c65c3b1d7a2f4))

## [2.53.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.52.1...2.53.0) (2026-12-16)

### Features

* **admin:** MED-249 / onglet Statistiques, versions des clients triées ([844186c](https://github.com/MyElectricalData/myelectricaldata_new/commit/844186c098edb423b107821f6a6f33f2a712e520))

## [2.52.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.52.0...2.52.1) (2026-12-16)

### Bug Fixes

* **admin:** MED-249 / revue, famille non comparable, échec d'écriture retenté, mode client ([e46934c](https://github.com/MyElectricalData/myelectricaldata_new/commit/e46934cd5358f69d595ab4567a2697bca5e73bef))
* **api:** MED-249 / capture aussi la version cliente des appels JWT en en-tête Authorization ([8b0339d](https://github.com/MyElectricalData/myelectricaldata_new/commit/8b0339d02b5e294c2adb7b8dcc865045dcf49410))

## [2.52.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.51.0...2.52.0) (2026-12-16)

### Features

* **codex:** MED-250 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : Depot : myelectricaldata (front React + Vite + vitest dans apps/web). Ta ([d3b07d1](https://github.com/MyElectricalData/myelectricaldata_new/commit/d3b07d1c86ccba1646a28b8777bc9851b410d46b))
* **web:** MED-250 / bloc des jours entièrement HC aligné sur la carte, enregistrement auto ([d49f83e](https://github.com/MyElectricalData/myelectricaldata_new/commit/d49f83ee12fa6bbedfd37af7d3d43981635e70eb))

### Bug Fixes

* **web:** MED-250 / revue, envois des jours en file, choix récent gardé, envoi au démontage ([0b5d452](https://github.com/MyElectricalData/myelectricaldata_new/commit/0b5d452c4e7dc7f0765f819068747866463f5ecf))

## [2.51.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.50.1...2.51.0) (2026-12-16)

### Features

* **api:** MED-249 / capture de la version cliente dans get_current_user(_optional) ([f33b5d7](https://github.com/MyElectricalData/myelectricaldata_new/commit/f33b5d7712cb40a6c4a185753b6c88cd59bf0fcb))
* **api:** MED-249 / capture des versions de clients, modèle et migration ([d47362a](https://github.com/MyElectricalData/myelectricaldata_new/commit/d47362a29bf96d9e4ead7ccc4e75cc62f7ac7d4a))
* **api:** MED-249 / clients par utilisateur et répartition famille/version en admin ([abbe3a8](https://github.com/MyElectricalData/myelectricaldata_new/commit/abbe3a87631aca58b60e5e8a654e8a64e4a75f80))
* **codex:** MED-249 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : Dépôt : myelectricaldata_new (passerelle FastAPI + front React). Tâche M ([afd984b](https://github.com/MyElectricalData/myelectricaldata_new/commit/afd984b4eca9b4e0d8cd92636d3d135f29abb6bf))
* **web:** MED-249 / colonne Clients en admin et encart Versions des clients ([896261b](https://github.com/MyElectricalData/myelectricaldata_new/commit/896261bf943c5c0f8e510f742f8edb9c3ce6579e))

### Refactoring

* **web:** MED-249 / revue, types de l'encart versions et style du test admin ([a5f198f](https://github.com/MyElectricalData/myelectricaldata_new/commit/a5f198f2a7512a2f81066c043b79dd0165da70fc))

## [2.50.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.50.0...2.50.1) (2026-12-15)

### Bug Fixes

* **api:** MED-246 / coûts Tempo de la carte Linky avec une offre Tempo choisie sur option HC_HP ([1b952cd](https://github.com/MyElectricalData/myelectricaldata_new/commit/1b952cdfa34bb8c227cce96dc1c9516be6b47a30)), closes [#280](https://github.com/MyElectricalData/myelectricaldata_new/issues/280)
* **api:** MED-246 / heures creuses Tempo fixes et capteurs de coût sans 0 € sur option HC_HP ([b61ef53](https://github.com/MyElectricalData/myelectricaldata_new/commit/b61ef5381905579ff07d5904bc5db539095f43b6))

## [2.50.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.49.3...2.50.0) (2026-12-15)

### Features

* **api:** MED-240 / cache partagé de /api/ecowatt/forecast ([d4172be](https://github.com/MyElectricalData/myelectricaldata_new/commit/d4172be6846a020b364ac937fa3d343f9d523df9))
* **codex:** MED-240 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : Contexte : dépôt myelectricaldata_new, dossier de travail `apps/api` (Py ([dc37d1a](https://github.com/MyElectricalData/myelectricaldata_new/commit/dc37d1abbb5feed4d4a6878a3e6ebc2eb1ccccbf))

### Bug Fixes

* **api:** MED-240 / échec d'écriture du jeton global journalisé sans le message SQLAlchemy (paramètres liés) ([c54476d](https://github.com/MyElectricalData/myelectricaldata_new/commit/c54476d858163e533e149bd6674b78dee948a750))
* **api:** MED-240 / l'authentification rend la connexion PG avant d'attendre Valkey ([e230190](https://github.com/MyElectricalData/myelectricaldata_new/commit/e23019074b25a1348537c9dff0b4cf007ee19b93))
* **api:** MED-240 / la session de get_db est rendue avant l'envoi de la réponse ([97212e8](https://github.com/MyElectricalData/myelectricaldata_new/commit/97212e85c5b4ba57a60d6d3b2d2ccfc996d191f5))
* **api:** MED-240 / renouvellement du jeton global connexion rendue et une seule fois par process ([0eedd79](https://github.com/MyElectricalData/myelectricaldata_new/commit/0eedd79005096eef7680c5ad02a6084dd20ee29f))
* **api:** MED-240 / renouvellement réussi du jeton global publié tant qu'il vit ([e9437df](https://github.com/MyElectricalData/myelectricaldata_new/commit/e9437df61ce4c5a639c45af3cec71afb91a118db))
* **api:** MED-240 / revue Codex : la synchro EcoWatt du client invalide la prévision en cache ([7cbf3d4](https://github.com/MyElectricalData/myelectricaldata_new/commit/7cbf3d46817f21861b90cd740837702981639cd4))
* **api:** MED-240 / revue Codex : le jeton global renouvelé est écrit par la tâche partagée ([29b7081](https://github.com/MyElectricalData/myelectricaldata_new/commit/29b7081f373c79ee307336c6a6799fa95e139d11))

## [2.49.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.49.2...2.49.3) (2026-12-14)

### Bug Fixes

* **api:** MED-243 / refus de budget sur un historique ancien : statut retenu, reprise reportee ([6950f4b](https://github.com/MyElectricalData/myelectricaldata_new/commit/6950f4b5e9f99575c1ff3545a1ca49a57ee1b969)), closes [#249](https://github.com/MyElectricalData/myelectricaldata_new/issues/249)
* **api:** MED-243 / revue : next_sync_at = passage planifié suivant, message sans reprise promise ([b7ee637](https://github.com/MyElectricalData/myelectricaldata_new/commit/b7ee63707b9582a5be4200534e9fc67147f93f1c))

## [2.49.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.49.1...2.49.2) (2026-12-14)

### Bug Fixes

* **web:** MED-242 / revue : année glissante de février à 12 mois, prix mensuel jusqu'à 5 décimales ([f03adf7](https://github.com/MyElectricalData/myelectricaldata_new/commit/f03adf7acac88e8478d402086cbebe774c669caa))
* **web:** MED-242 / simulateur, abonnement au nombre reel de mois et libelles de periode ([#279](https://github.com/MyElectricalData/myelectricaldata_new/issues/279)) ([46fc126](https://github.com/MyElectricalData/myelectricaldata_new/commit/46fc126ee354cb05686d38311233157b63a94b3e))

### Refactoring

* **web:** MED-242 / utilitaire de proratisation de l'abonnement au mois calendaire ([32a67f1](https://github.com/MyElectricalData/myelectricaldata_new/commit/32a67f14a0dcc224112481d4a45e3e311ea82f1b))

## [2.49.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.49.0...2.49.1) (2026-12-14)

### Bug Fixes

* **web:** MED-239 / blocs HC/HP recalcules quand la courbe arrive apres le premier rendu ([cb4cea0](https://github.com/MyElectricalData/myelectricaldata_new/commit/cb4cea07dde043a55eb55c4e869b63cc1ecb3181))

## [2.49.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.48.0...2.49.0) (2026-12-14)

### Features

* **api:** MED-232 / reessai unique apres un refus bref sur une mesure, coupe par defaut ([2c5082f](https://github.com/MyElectricalData/myelectricaldata_new/commit/2c5082fa38b6c07e26641fd5b3f728abb769db76))

### Bug Fixes

* **api:** MED-232 / revue Codex : un quota horaire a reprise estimee n'est jamais un refus bref ([da1f7bc](https://github.com/MyElectricalData/myelectricaldata_new/commit/da1f7bc9c320fd842b74ebe650aafabf9381444e))

## [2.48.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.47.1...2.48.0) (2026-12-14)

### Features

* **api:** MED-228 / historique refuse aux heures de pointe UTC (ENEDIS_PEAK_HOURS_UTC) ([4ff5aca](https://github.com/MyElectricalData/myelectricaldata_new/commit/4ff5acaa157c1e1e0fb3af22722b60bf6cebd930))
* **client:** MED-228 / premier passage du matin etale par PDL de 6 h a 8 h 30 ([7524b12](https://github.com/MyElectricalData/myelectricaldata_new/commit/7524b12d41326847b4d57380b19654a6bb191a67))

### Bug Fixes

* **api:** MED-228 / en pointe, une courbe d'historique refusee garde load_curve_budget ([9ce9f43](https://github.com/MyElectricalData/myelectricaldata_new/commit/9ce9f4371868cd13a477e3bb2d4daab5830f5d84))
* **api:** MED-228 / revue Codex : quotidien en pointe repris a l'heure suivante, courbes non-batch du plus recent ([ff9d06e](https://github.com/MyElectricalData/myelectricaldata_new/commit/ff9d06e5c3bf212a7d6207f15d91bad494a0ae55))

### Refactoring

* **client:** MED-228 / constantes de rafraichissement regroupees et chiffres du pic corriges ([f0e6bf1](https://github.com/MyElectricalData/myelectricaldata_new/commit/f0e6bf126cc4947ee75de12ac6ad6e68187b2f83))

## [2.47.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.47.0...2.47.1) (2026-12-14)

### Bug Fixes

* **tempo:** MED-238 / journée Tempo calculée seulement avec 12 heures de son propre jour ([b6668d5](https://github.com/MyElectricalData/myelectricaldata_new/commit/b6668d5eb2f6f6e7a1c733e1a6fa1f6f0e28dabf))
* **tempo:** MED-238 / revue : couverture de la journée Tempo mesurée sur end_date ([0683308](https://github.com/MyElectricalData/myelectricaldata_new/commit/068330862b140953702588e2e1192f3a2ff1bfc6))

## [2.47.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.46.0...2.47.0) (2026-12-14)

### Features

* **api:** MED-233 / export VictoriaMetrics/InfluxDB incrémental et rattrapage de l'historique ([3ede683](https://github.com/MyElectricalData/myelectricaldata_new/commit/3ede683dd5586b67ee10c5e4790cc98fd96ff56f))
* **web:** MED-233 / section « Rattrapage de l'historique » de la page VictoriaMetrics ([59b4aa4](https://github.com/MyElectricalData/myelectricaldata_new/commit/59b4aa45c41ec5e9d167683afaa5c6204fd40e33))

### Bug Fixes

* **api:** MED-233 / le bouton Lancer pendant une synchro ne déplace pas le curseur de l'export ([b47c466](https://github.com/MyElectricalData/myelectricaldata_new/commit/b47c4664d44217d010a06ce8429c761e8ef0bd8a))
* **api:** MED-233 / un relevé relu à l'identique par la synchro ne repousse plus son updated_at ([d77cfbe](https://github.com/MyElectricalData/myelectricaldata_new/commit/d77cfbea09f688f7a59cae6f5b70ae92b89407fe))

## [2.46.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.45.0...2.46.0) (2026-12-14)

### Features

* **web:** MED-234 / page VictoriaMetrics : relecture annoncée pour InfluxDB 1.8 et 2.x ([091be1d](https://github.com/MyElectricalData/myelectricaldata_new/commit/091be1d6ab08f111465907c859067728e8785610))

### Bug Fixes

* **api:** MED-234 / base ou bucket InfluxDB inconnu : erreur, pas une liste vide ([beb468f](https://github.com/MyElectricalData/myelectricaldata_new/commit/beb468f0831792e7b281089e3fd18e14b9c620d5))
* **api:** MED-234 / relecture VictoriaMetrics et InfluxDB sans succès silencieux ([45c0b90](https://github.com/MyElectricalData/myelectricaldata_new/commit/45c0b90fe2b97d17bc673573711db6c62b9c3fe7))
* **api:** MED-234 / revue : filtre PDL vide, réponse InfluxDB sans résultat, catégorie EcoWatt ([8d2b9a3](https://github.com/MyElectricalData/myelectricaldata_new/commit/8d2b9a362ce895b817ebd9967364b7d9a492b695))

## [2.45.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.44.0...2.45.0) (2026-12-14)

### Features

* **web:** MED-237 / page kWh : grille Zen Flex (13h-18h, 20h-8h) au lieu des plages Enedis ([c7b77f4](https://github.com/MyElectricalData/myelectricaldata_new/commit/c7b77f42f7af22470b9df109394f2b9cf3c2f7eb))

### Bug Fixes

* **web:** MED-237 / revue : plages multiples d'une chaîne et mention Zen Flex fidèle ([992f6c4](https://github.com/MyElectricalData/myelectricaldata_new/commit/992f6c491f304c0722b46e3372ed5530f5c5bbb1))

## [2.44.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.43.0...2.44.0) (2026-12-13)

### Features

* **codex:** MED-238 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : Tâche MED-238 (dépôt myelectricaldata_new, dossier apps/api, Python 3.11 ([3b36b69](https://github.com/MyElectricalData/myelectricaldata_new/commit/3b36b69638f4a5694529dde000f18c7d9780cdfa))
* **tempo:** MED-238 / consommation moyennée sur la journée Tempo 6 h-6 h (méthode RTE) ([e05daba](https://github.com/MyElectricalData/myelectricaldata_new/commit/e05daba733a81f6f52dba89774866c3233d8e1ba))
* **tempo:** MED-238 / historique des prévisions émises et route de justesse mesurée ([67c1610](https://github.com/MyElectricalData/myelectricaldata_new/commit/67c16101f8f12cfe93a15168348c5fa66013a1c8))
* **tempo:** MED-238 / normalisation RTE 46050/2160 recalibrée, éolien additionné, jamais de rouge un férié ni les 24/31 décembre ([9415613](https://github.com/MyElectricalData/myelectricaldata_new/commit/94156130152b39f489520550851ca09c112ba1eb))
* **tempo:** MED-238 / route publique GET /tempo/forecast/history (prévisions émises comparables, format du rejeu) ([d668f80](https://github.com/MyElectricalData/myelectricaldata_new/commit/d668f80a27f4bea1915a21951a834bf372fd6e84))
* **tempo:** MED-238 / scripts/tempo_fit.py : recalibrage versionné (rejeu ou historique réel), variantes normalisation et fériés ([64fd877](https://github.com/MyElectricalData/myelectricaldata_new/commit/64fd87791aa7a0d85164c6ed24273d70df925bbb))
* **web:** MED-238 / page Tempo : justesse mesurée des prévisions émises au-delà de 30 prévisions ([ef5a5c6](https://github.com/MyElectricalData/myelectricaldata_new/commit/ef5a5c659cee2bb2b3026ffbbfb2a3257456c1d0))

### Bug Fixes

* **tempo:** MED-238 / revue : nuit suivante absente reprise par persistance, tempo_fit sans KeyError ni versions mélangées ([9c789bb](https://github.com/MyElectricalData/myelectricaldata_new/commit/9c789bb6b29621503a6e346564a86e67a9bf109f))
* **tempo:** MED-238 / valeur RTE journalière gardée sur son jour civil ; tempo_fit lit l'échelle du rejeu, fériés par défaut ([81ab19b](https://github.com/MyElectricalData/myelectricaldata_new/commit/81ab19badae499d40b1f85d83dcaa5423e1061f3))

## [2.43.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.42.0...2.43.0) (2026-12-13)

### Features

* **web:** MED-236 / Tempo sans plage HC remontée : répartition HC/HP sur 22 h-6 h ([841f697](https://github.com/MyElectricalData/myelectricaldata_new/commit/841f697ee6414b16f01bbefbe621a8ef46ea21d5)), closes [#274](https://github.com/MyElectricalData/myelectricaldata_new/issues/274)

## [2.42.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.41.0...2.42.0) (2026-12-13)

### Features

* **web:** MED-235 / page Tempo : prévision dite indicative, justesse mesurée et légende de confiance ([89da838](https://github.com/MyElectricalData/myelectricaldata_new/commit/89da838a181da757d732c93e3fe41fb1a91fb472)), closes [#278](https://github.com/MyElectricalData/myelectricaldata_new/issues/278)

### Bug Fixes

* **tempo:** MED-235 / la couleur Tempo publiée par RTE prime sur la prévision ([c23af6c](https://github.com/MyElectricalData/myelectricaldata_new/commit/c23af6cea96d5520ef9586c7d195de21cca20c70)), closes [#278](https://github.com/MyElectricalData/myelectricaldata_new/issues/278)
* **tempo:** MED-235 / mode client : prévision de la passerelle relue après une publication RTE ([a592193](https://github.com/MyElectricalData/myelectricaldata_new/commit/a592193dfb693a08e4767c57b0b06782dc9b6b9d)), closes [#278](https://github.com/MyElectricalData/myelectricaldata_new/issues/278)
* **tempo:** MED-235 / probabilités Tempo calibrées sur les couleurs publiées, confiance prudente ([e507c1e](https://github.com/MyElectricalData/myelectricaldata_new/commit/e507c1ee73a2980e95c5847414c3cf2dd69c96a9)), closes [#278](https://github.com/MyElectricalData/myelectricaldata_new/issues/278)
* **web:** MED-235 / page Tempo : un jour déjà publié par RTE s'affiche en couleur réelle ([08cfcec](https://github.com/MyElectricalData/myelectricaldata_new/commit/08cfcec681bb45c50b480f41c8b07259cb8cc322)), closes [#278](https://github.com/MyElectricalData/myelectricaldata_new/issues/278)

## [2.41.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.40.0...2.41.0) (2026-12-13)

### Features

* **web:** MED-227 / InfluxDB visible dans l'export VictoriaMetrics ([0ace8a8](https://github.com/MyElectricalData/myelectricaldata_new/commit/0ace8a8762bd190b65238711f72f9fd846d24f42))

### Bug Fixes

* **web:** MED-227 / relecture des métriques réservée à VictoriaMetrics, dite dans la page et la doc ([23c48e2](https://github.com/MyElectricalData/myelectricaldata_new/commit/23c48e215c21591543f1a8b3c60b7e50ccf63c91))

## [2.40.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.39.1...2.40.0) (2026-12-13)

### Features

* **web:** case à cocher des jours entièrement HC dans l'éditeur saisonnier ([bb4715e](https://github.com/MyElectricalData/myelectricaldata_new/commit/bb4715e3c197ffe90d8a8b7f47194f259f449e07))
* **web:** jours entièrement HC (full_offpeak_weekdays) dans offpeakHours + tests ([3fca26b](https://github.com/MyElectricalData/myelectricaldata_new/commit/3fca26b5cddc8f0f58782e3032a24f9280c9235d))
* **web:** MED-230 / jours entièrement HC dans une section à part, sans les saisons ([1789405](https://github.com/MyElectricalData/myelectricaldata_new/commit/1789405b7a4b89a792449dcc8b86622ed608a07b))

### Bug Fixes

* **api:** applique full_offpeak_weekdays côté API ([c2a92c0](https://github.com/MyElectricalData/myelectricaldata_new/commit/c2a92c08b63889290c5318da8a152170bab3eb36))
* **api:** MED-230 / jours entièrement HC : débordement de minuit, repli Enedis, helper unique ([48bcb28](https://github.com/MyElectricalData/myelectricaldata_new/commit/48bcb281c3444877d9ab8fe4af21df857c9eefd7))
* **api:** MED-230 / offpeak_fraction : la suite d'un créneau qui déborde d'un jour creux suit le lendemain ([124d793](https://github.com/MyElectricalData/myelectricaldata_new/commit/124d7939cadb022cc5dafdd6d7430dd6cf025e62))
* **api:** MED-230 / sync.py : un seul _strip_nul, sans trace DEBUG du contrat ([e923f45](https://github.com/MyElectricalData/myelectricaldata_new/commit/e923f454d0e5c5b2a5faa1147151921284208f9d)), closes [#268](https://github.com/MyElectricalData/myelectricaldata_new/issues/268)
* **api:** MED-230 / ventilation HP/HC d'un PDL qui n'a que des jours entièrement HC ([f3d3709](https://github.com/MyElectricalData/myelectricaldata_new/commit/f3d3709789c859169e5c2d8d0ed5ce977fd3cdf3))
* **web:** MED-230 / décocher le dernier jour entièrement HC, Tempo et courbe sans plage ([170263a](https://github.com/MyElectricalData/myelectricaldata_new/commit/170263a1786a1009de85f412ff8726d567b5a92f))
* **web:** MED-230 / jours cochés sans plage : HP le reste du temps, et saisies saisons et jours indépendantes ([e6eae93](https://github.com/MyElectricalData/myelectricaldata_new/commit/e6eae93fc4a5765070a59d0e7b48292480461fd6))
* **web:** MED-230 / ratio HC/HP en Base : un PDL qui n'a que des jours entièrement HC reste affiché (interaction MED-231) ([75e9b55](https://github.com/MyElectricalData/myelectricaldata_new/commit/75e9b55a4c4898a28e0067ed357d1fc03897e091))
* **web:** un jour coché HC (full_offpeak_weekdays) est HC toute la journée ([f5a981d](https://github.com/MyElectricalData/myelectricaldata_new/commit/f5a981d9f7d5a924cdc821b46213d54c8feb6294))

## [2.39.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.39.0...2.39.1) (2026-12-13)

### Bug Fixes

* **api:** MED-229 / un refus bref du contrat ou de l'adresse ne bloque plus la synchro ([#277](https://github.com/MyElectricalData/myelectricaldata_new/issues/277)) ([f4b3132](https://github.com/MyElectricalData/myelectricaldata_new/commit/f4b313291c3cc739ee43804ec8fee16a0e2825b9))
* **api:** MED-229 / une raison de quota explicite reste un quota, meme proche de son echeance ([42b6315](https://github.com/MyElectricalData/myelectricaldata_new/commit/42b631553973963674c8b080a0f790413f89fef8))

## [2.39.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.38.0...2.39.0) (2026-12-13)

### Features

* **web:** MED-231 / ratio HC/HP affiché en Base avec plages HC, en estimation ([#274](https://github.com/MyElectricalData/myelectricaldata_new/issues/274)) ([bc061be](https://github.com/MyElectricalData/myelectricaldata_new/commit/bc061becf0546d728532a2ad8704ba4d96d2ecdb))

### Bug Fixes

* **web:** MED-231 / en Base, ratio HC/HP masqué sans plage HC lisible ([#274](https://github.com/MyElectricalData/myelectricaldata_new/issues/274)) ([4dce82f](https://github.com/MyElectricalData/myelectricaldata_new/commit/4dce82f95aed120b48c6a53df68094c1e178139e))

## [2.38.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.37.7...2.38.0) (2026-12-13)

### Features

* **helm:** MED-216 / workers uvicorn et pool PostgreSQL par process dans le chart serveur ([cec4b65](https://github.com/MyElectricalData/myelectricaldata_new/commit/cec4b65900db513093dfa10442acb2c930ace007))

## [2.37.7](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.37.6...2.37.7) (2026-12-13)

### Performance

* **api:** MED-216 / cache court de l'auth par client_secret, logs alleges vers Valkey, workers uvicorn ([b5180b1](https://github.com/MyElectricalData/myelectricaldata_new/commit/b5180b108db30329adedec440f272bd2b5f893f1))
* **api:** MED-216 / cache d'auth : epoque globale lue avant la requete SQL ([833114e](https://github.com/MyElectricalData/myelectricaldata_new/commit/833114e66ad2e4eeb3dd6776241a98be1f78131d))
* **api:** MED-216 / cache d'auth reserve aux lectures (GET, HEAD) ([517bd37](https://github.com/MyElectricalData/myelectricaldata_new/commit/517bd3700ab6e673556785b72a767f6df9472be0))

## [2.37.6](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.37.5...2.37.6) (2026-12-12)

### Bug Fixes

* **api:** MED-217 / bascule horaire sans course et synthese durable dans Valkey ([e8fb332](https://github.com/MyElectricalData/myelectricaldata_new/commit/e8fb332492309ef9b0fac3f134dfd1d484a49f8a))
* **api:** MED-217 / synthese horaire publiee meme si la requete qui bascule est annulee (revue) ([af47db9](https://github.com/MyElectricalData/myelectricaldata_new/commit/af47db91243735077c7329381f6aba3f694741a7))

## [2.37.5](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.37.4...2.37.5) (2026-12-12)

### Bug Fixes

* **api:** MED-215 / liste des PDL illisible levee, jamais une liste vide qui purge ([52d24f4](https://github.com/MyElectricalData/myelectricaldata_new/commit/52d24f45150ee11d7f802b0d3026a5817eee2eda))
* **client:** MED-215 / liste des PDL illisible en 502 explicite sur POST /sync/pdl-list (revue) ([a56e2c6](https://github.com/MyElectricalData/myelectricaldata_new/commit/a56e2c6f552f3bc02ad6bf46ac6d6a11e486c9e1))
* **client:** MED-215 / POST /sync/pdl-list : identifiants refuses (401) en 502 explicite ([70f8ade](https://github.com/MyElectricalData/myelectricaldata_new/commit/70f8ade9313d408eeb02247f0679b0ecb6bd536f))

## [2.37.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.37.3...2.37.4) (2026-12-11)

### Bug Fixes

* **api:** MED-211 / jobs Tempo et Zen Flex sautes sans lecteur planifie ([#272](https://github.com/MyElectricalData/myelectricaldata_new/issues/272)) ([5a6b46e](https://github.com/MyElectricalData/myelectricaldata_new/commit/5a6b46e00df5bb76fcbe96ceca8e143c66645250))
* **api:** MED-211 / pages Tempo et Zen Flex rafraichies a la lecture en mode client ([#272](https://github.com/MyElectricalData/myelectricaldata_new/issues/272)) ([f69ac00](https://github.com/MyElectricalData/myelectricaldata_new/commit/f69ac003930e4ed4a4345f2a26b4b73c27d8b587))
* **api:** MED-211 / rafraichissement a la lecture attendu 5 s et historique Zen Flex verifie (revue) ([4e38ce9](https://github.com/MyElectricalData/myelectricaldata_new/commit/4e38ce909a72c8e363d54eb11a92d3727e927ddc))

## [2.37.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.37.2...2.37.3) (2026-12-11)

### Bug Fixes

* **api:** MED-210 / ajout admin d'un PDL vérifie le consentement chez Enedis ([e4d7c9a](https://github.com/MyElectricalData/myelectricaldata_new/commit/e4d7c9a564a4170aa7bf4dcde9b6b51f086e2e9e)), closes [#273](https://github.com/MyElectricalData/myelectricaldata_new/issues/273)
* **api:** MED-210 / revue de l'ajout admin : 403 API non souscrite, production et contournement ([09e0f90](https://github.com/MyElectricalData/myelectricaldata_new/commit/09e0f90feabc021c3c5ff7cbea36d5c39f58a5a0))
* **web:** MED-210 / ajout admin d'un PDL : refus affichés et contrôle du consentement ([2c91dc3](https://github.com/MyElectricalData/myelectricaldata_new/commit/2c91dc3ec2c5f11a417b4aa99e623ca2910d80d8))

## [2.37.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.37.1...2.37.2) (2026-12-11)

### Bug Fixes

* **api:** MED-209 / message actionnable sur un 401 de la passerelle dans sync_ecowatt ([699bb3a](https://github.com/MyElectricalData/myelectricaldata_new/commit/699bb3a9d7e509e58053bb61cbdd562253364ab7))

## [2.37.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.37.0...2.37.1) (2026-12-11)

### Bug Fixes

* **api:** MED-208 / refresh_tempo_cache compte created + updated au lieu de synced ([889e4a0](https://github.com/MyElectricalData/myelectricaldata_new/commit/889e4a08c613d55bab01a5f91558300288a268ce))
* **api:** MED-208 / sync_ecowatt précharge et n'écrit que les signaux changés ([3894e76](https://github.com/MyElectricalData/myelectricaldata_new/commit/3894e76ffaf8ad429b7ee3463d4390cdbfe23b97)), closes [#263](https://github.com/MyElectricalData/myelectricaldata_new/issues/263)

## [2.37.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.36.4...2.37.0) (2026-12-11)

### Features

* **api:** MED-190 / batch et plages quotidiennes de la passerelle du plus récent au plus ancien ([4b69511](https://github.com/MyElectricalData/myelectricaldata_new/commit/4b69511a549e0a91f754ade081cb8f354d62c4ea))
* **api:** MED-190 / client : budgets locaux différés pour toutes les mesures, blocs du plus récent au plus ancien ([39a8297](https://github.com/MyElectricalData/myelectricaldata_new/commit/39a82973411fe8211fae94552641d002837fffba))
* **api:** MED-190 / réserve horaire des jours récents (classe d appel, paliers, refus compensés, STATS par classe) ([8447432](https://github.com/MyElectricalData/myelectricaldata_new/commit/84474324e646ac871de7108bf4189fb645b2ca57))
* **helm:** MED-190 / réglages de la réserve des jours récents (recentDays, recentHourlyReserve) ([13f7166](https://github.com/MyElectricalData/myelectricaldata_new/commit/13f71665cfa7ed577aeff060178d65c00ca32eb9))
* **web:** MED-190 / textes des refus history_budget et load_curve_budget ([8095ebf](https://github.com/MyElectricalData/myelectricaldata_new/commit/8095ebf927adeac94cafd0043a8397f110cf68e5))

### Bug Fixes

* **api:** MED-190 / revue : historique lu avant comptage, compensations perdues rejouées ([dae1922](https://github.com/MyElectricalData/myelectricaldata_new/commit/dae192255739b3ddc6b03d7b5e3c8243fd6619f2))

## [2.36.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.36.3...2.36.4) (2026-12-11)

### Bug Fixes

* **web:** MED-207 / libellé de période sur les onglets du HC/HP mensuel ([ab2476b](https://github.com/MyElectricalData/myelectricaldata_new/commit/ab2476bbff7b1fc08a4c5de30146fb1b5c9fa1ca))

## [2.36.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.36.2...2.36.3) (2026-12-11)

### Bug Fixes

* **api:** MED-197 / exporteur VictoriaMetrics, repli courbe [#238](https://github.com/MyElectricalData/myelectricaldata_new/issues/238) sur this_year, this_month et this_week ([381666c](https://github.com/MyElectricalData/myelectricaldata_new/commit/381666cb79716ba8f96a52856ec0fe65e96027e3))

## [2.36.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.36.1...2.36.2) (2026-12-11)

### Bug Fixes

* **api:** MED-195 / capteurs Tempo republiés au démarrage, exports Tempo sérialisés ([a1222a4](https://github.com/MyElectricalData/myelectricaldata_new/commit/a1222a48c9894d57d57a246a6fdeabfcb34683b9))
* **api:** MED-195 / tempo_info vaut le prix courant, journée Tempo de 6 h à 6 h ([e9c3aba](https://github.com/MyElectricalData/myelectricaldata_new/commit/e9c3aba264370a81227f40e16731eff701e5332f)), closes [#261](https://github.com/MyElectricalData/myelectricaldata_new/issues/261)

## [2.36.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.36.0...2.36.1) (2026-12-11)

### Bug Fixes

* **api:** MED-194 / la synchro Tempo n'écrit que les jours changés ([#263](https://github.com/MyElectricalData/myelectricaldata_new/issues/263)) ([20dd31b](https://github.com/MyElectricalData/myelectricaldata_new/commit/20dd31bff18986831d89696b9e11af7fb509da75))

## [2.36.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.35.2...2.36.0) (2026-12-11)

### Features

* **api:** MED-174 / époque du cache de réponses partagée entre pods ([159d050](https://github.com/MyElectricalData/myelectricaldata_new/commit/159d050a567932c55f106b25d6ed03bed558b100))
* **api:** MED-174 / fenêtre du seau Enedis réglable, 5 appels par 1,25 s par défaut ([c1c4264](https://github.com/MyElectricalData/myelectricaldata_new/commit/c1c42642ad2f96e5a866a5fb909592008f8ae9a2))
* **api:** MED-174 / plusieurs pods : migrations et init_db sous verrou PostgreSQL, tâches de fond sur un leader ([65287bc](https://github.com/MyElectricalData/myelectricaldata_new/commit/65287bc9fb9a0efe2957824f5bf5150b7b16a72d))
* **api:** MED-174 / seau global 5/s partagé dans Valkey, file bornée et partage des GET identiques ([019c634](https://github.com/MyElectricalData/myelectricaldata_new/commit/019c634eb0889e6a7a031af8bb2679583920a8d7))

### Bug Fixes

* **api:** MED-174 / revue : période du seau lue dans ENEDIS_RATE_WINDOW par défaut ([f27f795](https://github.com/MyElectricalData/myelectricaldata_new/commit/f27f7958411cb2c7d4cb57efb31a2deb003e36d2))
* **api:** MED-174 / revue Codex : attente du créneau comptée depuis la réservation, coalescence après annulation ([c1541dd](https://github.com/MyElectricalData/myelectricaldata_new/commit/c1541dd004039ca932da86bace48e758c352ba03))

## [2.35.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.35.1...2.35.2) (2026-12-11)

### Bug Fixes

* **web:** MED-184 / libellé de période sur les onglets de la répartition HC/HP ([9e9ede8](https://github.com/MyElectricalData/myelectricaldata_new/commit/9e9ede8a3ea058a89a7c50539921f0567313e5c9))

## [2.35.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.35.0...2.35.1) (2026-12-11)

### Bug Fixes

* **sync:** MED-200 / predicat du refus d'identifiants de la passerelle, arret des chunks au 401 ([915d91c](https://github.com/MyElectricalData/myelectricaldata_new/commit/915d91c7008fec2168bea447be676bd64e362043))
* **sync:** MED-200 / repli sur les PDL locaux arrete au premier 401 ([1f343f7](https://github.com/MyElectricalData/myelectricaldata_new/commit/1f343f73e90c5d3608975fa791261e969e17b011))
* **sync:** MED-200 / sync_all, PDL suivants et volet partage arretes au premier 401 ([3982d67](https://github.com/MyElectricalData/myelectricaldata_new/commit/3982d67cab226b139363ef33790ba12165e2efb6))
* **sync:** MED-200 / sync_pdl s'arrete au premier 401 de la passerelle ([768da10](https://github.com/MyElectricalData/myelectricaldata_new/commit/768da10bee0ff310e22240c2466c607a29fc36f3))

## [2.35.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.34.2...2.35.0) (2026-12-10)

### Features

* **api:** MED-202 / routes d'affichage du client sans redemander les trous confirmés ([555f236](https://github.com/MyElectricalData/myelectricaldata_new/commit/555f23625b3c303f967913f4ecbe9d3e1c365816)), closes [#253](https://github.com/MyElectricalData/myelectricaldata_new/issues/253)

## [2.34.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.34.1...2.34.2) (2026-12-10)

### Bug Fixes

* **offers:** MED-193 / le type d'une offre suit dans les PDL, garde week-end à l'approbation ([#256](https://github.com/MyElectricalData/myelectricaldata_new/issues/256)) ([37ed101](https://github.com/MyElectricalData/myelectricaldata_new/commit/37ed101067bce0435384ffc1a7a294983dd53bdc))

## [2.34.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.34.0...2.34.1) (2026-12-10)

### Bug Fixes

* **web:** MED-198 / lecteurs de la cle de production sur resolveProductionPdl et filtre des PDL de production par UUID ([6560bcf](https://github.com/MyElectricalData/myelectricaldata_new/commit/6560bcf9f43838e83815b642006bd0dad493a766))

## [2.34.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.33.6...2.34.0) (2026-12-10)

### Features

* **client:** MED-191 / la synchro ne redemande plus les trous Enedis confirmes pendant 7 jours ([94031aa](https://github.com/MyElectricalData/myelectricaldata_new/commit/94031aa6cdf52dd18aa2d26574b66a29edcd56ae))
* **client:** MED-191 / table confirmed_empty_days des jours anciens confirmes sans mesure ([5bfd6d4](https://github.com/MyElectricalData/myelectricaldata_new/commit/5bfd6d4ffb5aede9673fa1ab90c802454bdb16e0))

### Bug Fixes

* **api:** MED-191 / 404 Enedis ancien = succes vide memorise 7 jours, /consumption/daily sur le cache jour par jour ([42b9618](https://github.com/MyElectricalData/myelectricaldata_new/commit/42b96184cd236cac0c5e9aff72c98247a1df6804)), closes [#253](https://github.com/MyElectricalData/myelectricaldata_new/issues/253)

## [2.33.6](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.33.5...2.33.6) (2026-12-10)

### Bug Fixes

* **api:** MED-192 / /detail/batch écrit en base la courbe lue à la passerelle ([#265](https://github.com/MyElectricalData/myelectricaldata_new/issues/265)) ([1b4db1a](https://github.com/MyElectricalData/myelectricaldata_new/commit/1b4db1aa4b4a70a76a90cbff410457d061d64ea9))

## [2.33.5](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.33.4...2.33.5) (2026-12-10)

### Bug Fixes

* **sync:** MED-153 / repli sur les PDL locaux sans MissingGreenlet après un rollback ([a82d35b](https://github.com/MyElectricalData/myelectricaldata_new/commit/a82d35b88a9c138804e80802614b6548f8ddef10))

## [2.33.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.33.3...2.33.4) (2026-12-10)

### Bug Fixes

* **web:** MED-185 / la page Production ne lit que la cle exacte productionDetail (revue) ([5705045](https://github.com/MyElectricalData/myelectricaldata_new/commit/5705045695354b24304f9e413988736cfd8bb6b3))
* **web:** MED-185 / Production suit le cache par abonnement, une recuperation tardive actualise l'ecran ([3562c30](https://github.com/MyElectricalData/myelectricaldata_new/commit/3562c301728a234f465094d99880ac22479b1e3b))
* **web:** MED-185 / retire queryClient inutilise de la page Production (tsc) ([8dfa515](https://github.com/MyElectricalData/myelectricaldata_new/commit/8dfa515e6d2eae45078d25218c087b5f934e371c))
* **web:** MED-185 / une seule resolution du PDL de production pour useUnifiedDataFetch et la page ([1be4ee2](https://github.com/MyElectricalData/myelectricaldata_new/commit/1be4ee27d5e5a891dfff35fae42ebfa4bcf7d2ea))

## [2.33.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.33.2...2.33.3) (2026-12-10)

### Bug Fixes

* **api:** MED-189 / export HA, repli journalier plus divise par 2 ([#251](https://github.com/MyElectricalData/myelectricaldata_new/issues/251), [#262](https://github.com/MyElectricalData/myelectricaldata_new/issues/262)) ([0ced827](https://github.com/MyElectricalData/myelectricaldata_new/commit/0ced827f8ae0a266a3e3cb7ce5deb44529e384e2))

## [2.33.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.33.1...2.33.2) (2026-12-10)

### Performance

* **api:** MED-182 / logs/clear sans parcours des anciennes cles de logs (0 en prod) ([9b40a13](https://github.com/MyElectricalData/myelectricaldata_new/commit/9b40a13a95bdf7dfce9a866ac3618eb34e73132b))
* **api:** MED-182 / purges et stats admin en un seul SCAN a count=1000 ([9a065ca](https://github.com/MyElectricalData/myelectricaldata_new/commit/9a065ca102490e52d3ce11206f57430b4092be36))

## [2.33.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.33.0...2.33.1) (2026-12-10)

### Bug Fixes

* **web:** MED-181 / ConsumptionEuro suit le cache par abonnement, un Récupérer tardif actualise l'écran ([2968a38](https://github.com/MyElectricalData/myelectricaldata_new/commit/2968a3833f1bc6a064aca5a22d0521e33016a0f7))
* **web:** MED-181 / revue Codex, cache restauré par hydrate et changement de PDL dans useConsumptionDetailCache ([2d7c503](https://github.com/MyElectricalData/myelectricaldata_new/commit/2d7c5033a6835ee4905ef34e2e14fc6a518012eb))

## [2.33.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.32.0...2.33.0) (2026-12-10)

### Features

* **api:** MED-177 / this_year de l'exporteur VictoriaMetrics suit la période d'analyse ([8128397](https://github.com/MyElectricalData/myelectricaldata_new/commit/8128397328023350a40b7111e3cba1d5622dd7d9))

## [2.32.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.31.2...2.32.0) (2026-12-10)

### Features

* **api:** MED-168 / export MQTT du quotidien et de la courbe de charge par PDL ([#224](https://github.com/MyElectricalData/myelectricaldata_new/issues/224)) ([3b68b26](https://github.com/MyElectricalData/myelectricaldata_new/commit/3b68b264321b3dc28afd08415971e445408c5c0f))
* **web:** MED-168 / cases Quotidien et Courbe de charge de la page MQTT ([#224](https://github.com/MyElectricalData/myelectricaldata_new/issues/224)) ([073b77f](https://github.com/MyElectricalData/myelectricaldata_new/commit/073b77fdfc4d312ec9daf28219152db10b85b7aa))

### Bug Fixes

* **api:** MED-168 / revue Codex : pas par créneau et série MQTT en échec isolée ([a238b80](https://github.com/MyElectricalData/myelectricaldata_new/commit/a238b806ef5e436e5d8aa2d67f4dde5a15efd0d5))

## [2.31.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.31.1...2.31.2) (2026-12-10)

### Bug Fixes

* **web:** MED-183 / exports : sur échec du dernier choix, la ligne montre la valeur remplacée mais enregistrée ([cb31833](https://github.com/MyElectricalData/myelectricaldata_new/commit/cb31833a0ee82676d6c938ab4b93381d992e178d))
* **web:** MED-183 / période d'analyse : PUT vers les exports enchaînés, le dernier choix saisi est le dernier enregistré ([21248d4](https://github.com/MyElectricalData/myelectricaldata_new/commit/21248d46890294f1332b53077bc47f359d68a838))
* **web:** MED-183 / revue Codex : file des PUT au niveau du module, partagée entre démontages du composant ([5ed218e](https://github.com/MyElectricalData/myelectricaldata_new/commit/5ed218e0342fb63201a3730b987b0336d9d4db2e))

## [2.31.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.31.0...2.31.1) (2026-12-09)

### Bug Fixes

* **api:** MED-176 / budget par requête devant la file Enedis (6 s, temps déjà écoulé compris) ([81400a6](https://github.com/MyElectricalData/myelectricaldata_new/commit/81400a64c3a7b333271297a7265a647dc62d12dd))
* **api:** MED-176 / file Enedis bornee, refus immediat ENEDIS_RATE_LIMITED au-dela de 5 s ([df96691](https://github.com/MyElectricalData/myelectricaldata_new/commit/df96691e69c20973b2883aa6de0ef5921a36f1c2))
* **api:** MED-176 / limite par utilisateur du callback OAuth (5/h, INCR Valkey atomique) ([0ac2d51](https://github.com/MyElectricalData/myelectricaldata_new/commit/0ac2d510d4d919f1a3947ea05bb9b39e53c7d188))
* **api:** MED-176 / revue : sondes de type de PDL et callback OAuth face à la file bornée ([f8f0687](https://github.com/MyElectricalData/myelectricaldata_new/commit/f8f06879d620fce6569fa8f60605bf8bd207d5fd))
* **api:** MED-176 / revue Codex : jeton client hors borne au callback OAuth, refus de file au renouvellement du jeton rendu en ENEDIS_RATE_LIMITED ([92896ae](https://github.com/MyElectricalData/myelectricaldata_new/commit/92896ae5f83d641b5e125e5f87e1793113e0cca0))
* **api:** MED-176 / revue Codex : refus de file en ENEDIS_RATE_LIMITED sur customer et contact, limite du callback sur le seul chemin v2 ([b803736](https://github.com/MyElectricalData/myelectricaldata_new/commit/b8037369843b9644a6840c5b4dc593bc47473b13))

## [2.31.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.30.1...2.31.0) (2026-12-09)

### Features

* **web:** heures creuses saisonnières été / hiver ([766f0ad](https://github.com/MyElectricalData/myelectricaldata_new/commit/766f0ad835b5ea9f365f233f013ccc5bd97a6bdd))
* **web:** MED-146 / heures creuses saisonnières au jour de l'API, dans le simulateur et la courbe détaillée ([b3ef119](https://github.com/MyElectricalData/myelectricaldata_new/commit/b3ef119165e1587cea7c0e447deca178ae614921)), closes [#218](https://github.com/MyElectricalData/myelectricaldata_new/issues/218)

### Bug Fixes

* **export:** MED-146 / HC saisonnières, plages qui se chevauchent, relevé à cheval sur minuit, saison vide (revue) ([cd813b1](https://github.com/MyElectricalData/myelectricaldata_new/commit/cd813b179578a9193977a3f00a3bcf674833e3a5))
* **export:** MED-146 / retire le doublon offer = None laissé par le report ([f4d286e](https://github.com/MyElectricalData/myelectricaldata_new/commit/f4d286e7c5f00230a96b0394e740989de0a83334))
* **web:** heures creuses saisonnières sans effet avec une offre Tempo ([2037e16](https://github.com/MyElectricalData/myelectricaldata_new/commit/2037e16533265ef2a219d8582502ed4da4121df7))
* **web:** MED-146 / simulateur, une heure hors des plages saisies est HP (verify) ([b9d2f7f](https://github.com/MyElectricalData/myelectricaldata_new/commit/b9d2f7f2c4d3b0a392d67cfc2a2170b366da1305))

## [2.30.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.30.0...2.30.1) (2026-12-09)

### Bug Fixes

* **export:** MED-169 / export HA sans broker MQTT : construction, test de connexion et lecture ([7e3b164](https://github.com/MyElectricalData/myelectricaldata_new/commit/7e3b1641a65ab35683ac8a0624b0188a067507b1))
* **export:** MED-169 / test de connexion HA : poignée de main WebSocket bornée à 30 s (revue) ([3ca8245](https://github.com/MyElectricalData/myelectricaldata_new/commit/3ca824500fd6f03bf773bbf48b44658568bc46d1))
* **web:** MED-169 / page Home Assistant : MQTT coché sans broker averti, métriques lues seulement avec MQTT effectif ([009aa5f](https://github.com/MyElectricalData/myelectricaldata_new/commit/009aa5f16362eac2b9f21cd02c23c911b43b0ca0))

## [2.30.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.29.0...2.30.0) (2026-12-08)

### Features

* **api:** MED-38 / colonne users.analysis_period et migration idempotente ([7b220a0](https://github.com/MyElectricalData/myelectricaldata_new/commit/7b220a0d4e54c720959264fb5c9709da85eb6f25))
* **api:** MED-38 / exports HA et MQTT sur la période d'analyse enregistrée ([84657db](https://github.com/MyElectricalData/myelectricaldata_new/commit/84657db400af342f0bb9141cf40a16fab5cd02e5))
* **api:** MED-38 / routes GET, PUT et DELETE /accounts/analysis-period du mode client ([4e730a7](https://github.com/MyElectricalData/myelectricaldata_new/commit/4e730a7311c038fcd2e4e8a58f2de121cf111be0))
* **codex:** MED-38 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : Tâche MED-38, phase TEST : écris UNIQUEMENT des tests Python qui doivent ([09e6401](https://github.com/MyElectricalData/myelectricaldata_new/commit/09e64015e36e8bbf4949e132ed1e2d1b43ea71d7))
* **web:** MED-38 / choix de la période enregistré pour les exports en mode client ([86f33d8](https://github.com/MyElectricalData/myelectricaldata_new/commit/86f33d89bf8a597a34b3e71b4a839a1a4c440575))
* **web:** MED-38 / période réellement appliquée aux exports et bouton pour l'appliquer ([de9cb92](https://github.com/MyElectricalData/myelectricaldata_new/commit/de9cb92372274206b98eccf624d4283722a8f796))

### Bug Fixes

* **api:** MED-38 / migration analysis_period re-parentée sur c4e8a1f6d2b9 (tête de main), une seule tête Alembic ([48e975c](https://github.com/MyElectricalData/myelectricaldata_new/commit/48e975cd25f8f2e80e14d76999b6bab0cceb920e))

## [2.29.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.28.3...2.29.0) (2026-12-08)

### Features

* **codex:** MED-38 / job [#2](https://github.com/MyElectricalData/myelectricaldata_new/issues/2) : Tâche MED-38, phase TEST : écris UNIQUEMENT des tests vitest qui doivent ([57f76a2](https://github.com/MyElectricalData/myelectricaldata_new/commit/57f76a23f9a5bb5a8829e7d7afd228a99d31760c))
* **web:** MED-38 / aperçu de la période sur la dernière date disponible ([3fb282e](https://github.com/MyElectricalData/myelectricaldata_new/commit/3fb282e46f0e70a386abc9e594432b05c696402c))
* **web:** MED-38 / Bilan regroupé par période d'analyse ([fb9cf44](https://github.com/MyElectricalData/myelectricaldata_new/commit/fb9cf44cdc1d823d78fc20657a11f2403bf59e1f))
* **web:** MED-38 / Consommation en euros sur la période d'analyse ([9ab9adc](https://github.com/MyElectricalData/myelectricaldata_new/commit/9ab9adcec1c52e511df5eb619c758af030d1f2d0))
* **web:** MED-38 / helper partagé des périodes d'analyse selon le preset ([cbe3470](https://github.com/MyElectricalData/myelectricaldata_new/commit/cbe3470060b8f1c62f912ab7fcaa90c41466f9ea))
* **web:** MED-38 / Production sur la période d'analyse, évolution N-1 à durée égale ([12b78be](https://github.com/MyElectricalData/myelectricaldata_new/commit/12b78beae9038e20296273ca38ff7fc313639fa8))
* **web:** MED-38 / répartition HC/HP annuelle et mensuelle sur la période d'analyse ([4d4d82a](https://github.com/MyElectricalData/myelectricaldata_new/commit/4d4d82ae57812a0165184d884833f2ea81ec4267))

### Bug Fixes

* **web:** MED-38 / aperçu abonné au cache et calculé par le helper des pages ([7854544](https://github.com/MyElectricalData/myelectricaldata_new/commit/78545444c3eb180539169dd254fac8c2c7efb5ee))
* **web:** MED-38 / courbes annuelles : les deux moitiés d'un mois coupé en deux s'additionnent ([c1a7c27](https://github.com/MyElectricalData/myelectricaldata_new/commit/c1a7c27949185ae0d2611e8206240cb270434596))

### Refactoring

* **web:** MED-38 / Consommation (kWh) sur le helper de périodes d'analyse ([8ae4241](https://github.com/MyElectricalData/myelectricaldata_new/commit/8ae4241b87019c2cc12958df5b927c4f216f3d05))

## [2.28.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.28.2...2.28.3) (2026-12-08)

### Bug Fixes

* **export:** MED-173 / garde has_consumption dans les exports MQTT et VictoriaMetrics ([f740a22](https://github.com/MyElectricalData/myelectricaldata_new/commit/f740a22c5e867f2471e98fcc58ce7fef9239d574)), closes [#234](https://github.com/MyElectricalData/myelectricaldata_new/issues/234)
* **export:** MED-173 / liste automatique du planificateur et vidage MQTT isolé (revue) ([85053f6](https://github.com/MyElectricalData/myelectricaldata_new/commit/85053f665253ad178cddb34fa50aba879b8abcd2)), closes [#234](https://github.com/MyElectricalData/myelectricaldata_new/issues/234)

## [2.28.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.28.1...2.28.2) (2026-12-08)

### Bug Fixes

* **docs:** MED-152 / precise le cas 2.16.0 de la doc MQTT, format et typage du test ([f916b46](https://github.com/MyElectricalData/myelectricaldata_new/commit/f916b4635ec2aae7bc1b8d73eeb02b7f8199f248))

## [2.28.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.28.0...2.28.1) (2026-12-08)

### Bug Fixes

* **api:** MED-141 / purge du cache par pages de 1000 cles, un seul SCAN pour plusieurs motifs ([c52b2f9](https://github.com/MyElectricalData/myelectricaldata_new/commit/c52b2f994ba72a55e003d3b80415cc2c9d74992c))
* **api:** MED-141 / regenerate-secret et suppression de compte commitent puis purgent en tache de fond ([25f208d](https://github.com/MyElectricalData/myelectricaldata_new/commit/25f208df5a86d64478fd7062884996ec1c2f59cd)), closes [#241](https://github.com/MyElectricalData/myelectricaldata_new/issues/241)

## [2.28.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.27.0...2.28.0) (2026-12-08)

### Features

* **web:** MED-33 / ConsumptionEuro factures Zen Flex au vrai calendrier, grille HC EDF et compteur de jours inconnus ([d8a4897](https://github.com/MyElectricalData/myelectricaldata_new/commit/d8a48978580b5595e2a82bd7ecd6950c32950996))
* **web:** MED-33 / helper Zen Flex (saisons, prix du jour, grille HC EDF, jour de Paris) et client zen-flex ([b1a7f0f](https://github.com/MyElectricalData/myelectricaldata_new/commit/b1a7f0fff631970518347c1cc32f0129336f38ea))
* **web:** MED-33 / page calendrier /zen-flex (Éco, Sobriété, Bonus, aujourd hui et demain, compteurs de saison) ([636b7a2](https://github.com/MyElectricalData/myelectricaldata_new/commit/636b7a293f539b5c3b96e2f1d2829d18542e0bf4))
* **web:** MED-33 / Simulateur : Zen Flex détecté avant SEASONAL, vrai calendrier EDF, grille HC 13h-18h et 20h-8h ([30aba55](https://github.com/MyElectricalData/myelectricaldata_new/commit/30aba559681047c8a49a0802fc368392a59dbff4))
* **web:** MED-33 / synchro Zen Flex du mode client sur la page calendrier ([c147e64](https://github.com/MyElectricalData/myelectricaldata_new/commit/c147e64fdd165a1dde737ea24e46117afe233aef))

### Bug Fixes

* **api:** MED-33 / scraper EDF Option Flex en SEASONAL, Éco en *_summer et Sobriété en *_winter ([956ecc0](https://github.com/MyElectricalData/myelectricaldata_new/commit/956ecc0e5a63bd2ea04fcc75cfb303df882b1e99))
* **web:** MED-33 / formulaire et admin Zen Flex : Éco en *_summer, Sobriété en *_winter, HC 13h-18h et 20h-8h ([14d894d](https://github.com/MyElectricalData/myelectricaldata_new/commit/14d894d4164dc612d2f316c1df90aff488072463))
* **web:** MED-33 / revue Zen Flex : calendrier entier, heure de Paris, libelles Admin ([c7dc068](https://github.com/MyElectricalData/myelectricaldata_new/commit/c7dc06890972bc31c31e93ba257ce93da6b495ff))
* **web:** MED-33 / verify : PDF du Simulateur et filtre de reference Zen Flex ([5d7e187](https://github.com/MyElectricalData/myelectricaldata_new/commit/5d7e1874e78e5eba77cfe34cd450dfa3a969b596))

## [2.27.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.26.2...2.27.0) (2026-12-07)

### Features

* **api:** MED-171 / délai aléatoire au démarrage et liste des PDL relue au plus une fois par heure ([bd1f96c](https://github.com/MyElectricalData/myelectricaldata_new/commit/bd1f96c96fc783a4d49a5d0e721eb0238aaf85c8))

### Bug Fixes

* **api:** MED-171 / liste des PDL vide jamais mémorisée, doc du planificateur précisée ([0dc8f77](https://github.com/MyElectricalData/myelectricaldata_new/commit/0dc8f773ba39cdf960595551eb844166a4b3801f))

## [2.26.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.26.1...2.26.2) (2026-12-07)

### Bug Fixes

* **api:** MED-163 / la spec filtree voit les routeurs inclus sous FastAPI 0.165 ([eaa47bd](https://github.com/MyElectricalData/myelectricaldata_new/commit/eaa47bd96f07cdd6084bfaadba47f1efb205dc93))

## [2.26.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.26.0...2.26.1) (2026-12-07)

### Bug Fixes

* **api:** MED-155 / message 404 du test VictoriaMetrics, URL au mauvais chemin ([d8d713c](https://github.com/MyElectricalData/myelectricaldata_new/commit/d8d713cfc4496ffd0a2206cf96ee30eb08488c4b))
* **api:** MED-155 / test_connection VictoriaMetrics par écriture vide au lieu de /health ([aeb4f6a](https://github.com/MyElectricalData/myelectricaldata_new/commit/aeb4f6a6ec020e45cc24226e708dd20a77dc1b93))

## [2.26.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.25.0...2.26.0) (2026-12-07)

### Features

* **codex:** MED-164 / job [#3](https://github.com/MyElectricalData/myelectricaldata_new/issues/3) : Contexte : dépôt myelectricaldata_new (passerelle FastAPI, apps/api). Tâ ([0c7b98b](https://github.com/MyElectricalData/myelectricaldata_new/commit/0c7b98b638c53b3d91658f3f153b1d8e3da44a5c))

### Bug Fixes

* **api:** MED-164 / pool Valkey bloquant et borné, échecs Valkey journalisés ([3427fc4](https://github.com/MyElectricalData/myelectricaldata_new/commit/3427fc49d091e72e9f9014eb7049ad92730e435e))
* **api:** MED-164 / revue : get() avale toute exception du client, response_cache partage le limiteur de logs Valkey ([7e03ee0](https://github.com/MyElectricalData/myelectricaldata_new/commit/7e03ee0638db92c70788971f14ecc37df5f1e89e))

### Performance

* **api:** MED-164 / cache partagé de tempo/days et zen-flex/days (gzip en Valkey, un calcul par clé) ([8917680](https://github.com/MyElectricalData/myelectricaldata_new/commit/891768001c14b9c17ef4377d5d74de33d7e84569))
* **api:** MED-164 / gigue des crons client qui appellent la passerelle ([3f2dd34](https://github.com/MyElectricalData/myelectricaldata_new/commit/3f2dd34f6ca698249a0fff9e6a5bf54c4c8836ef))
* **api:** MED-164 / SQLAlchemy ne fabrique plus de LogRecord par requete sans DEBUG_SQL ([1393212](https://github.com/MyElectricalData/myelectricaldata_new/commit/13932128de8f36369d5eaeeb45137f628dae44b0))

## [2.25.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.24.1...2.25.0) (2026-12-07)

### Features

* **codex:** MED-156 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : Contexte : dépôt myelectricaldata_new (backend FastAPI + SQLAlchemy asyn ([9508186](https://github.com/MyElectricalData/myelectricaldata_new/commit/95081865aea10b59c74344377e9b5d45fdec00c9))

### Bug Fixes

* **api:** MED-156 / auth par client_secret indexée, sans balayage des utilisateurs ([82d16bd](https://github.com/MyElectricalData/myelectricaldata_new/commit/82d16bdb07d05e7966e610d65dce3069f8be7389))

## [2.24.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.24.0...2.24.1) (2026-12-05)

### Bug Fixes

* **api:** MED-143 / l'import complet HA épargne les séries de conso d'un PDL production seule ([#234](https://github.com/MyElectricalData/myelectricaldata_new/issues/234)) ([0a117f5](https://github.com/MyElectricalData/myelectricaldata_new/commit/0a117f5bc4e231466f4ab49b2759df4923c409ba))
* **api:** MED-143 / PDL production seule, ni synchro ni export de consommation ([#234](https://github.com/MyElectricalData/myelectricaldata_new/issues/234)) ([7285622](https://github.com/MyElectricalData/myelectricaldata_new/commit/7285622d5afa01f08a7005192ab38a891f191041))

### Refactoring

* **api:** MED-143 / l'effacement de l'import complet HA réutilise le motif _statistic_belongs_to ([#234](https://github.com/MyElectricalData/myelectricaldata_new/issues/234)) ([345dd52](https://github.com/MyElectricalData/myelectricaldata_new/commit/345dd5240c6d00c2c79d3708b61a2a6c3a662b8e))

## [2.24.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.23.0...2.24.0) (2026-12-05)

### Features

* **codex:** MED-153 / job [#2](https://github.com/MyElectricalData/myelectricaldata_new/issues/2) : Tu ecris UNIQUEMENT des tests (aucune modification de code applicatif so ([60c383f](https://github.com/MyElectricalData/myelectricaldata_new/commit/60c383f3c14652710c6f44fc099f9730ea1266d4))

### Bug Fixes

* **api:** MED-153 / passages de synchro rattrapés, trigger sous verrou, bilan exposé ([d858e25](https://github.com/MyElectricalData/myelectricaldata_new/commit/d858e2531b381e7bca853454c168950e08cdc651))
* **api:** MED-153 / repli sur les PDL locaux, arrêt des chunks au 1er 5xx, échéance planifiée ([6eb9008](https://github.com/MyElectricalData/myelectricaldata_new/commit/6eb9008446a9d2d2f5363dbe127af20cfc2b53b9))
* **api:** MED-153 / revue : statut relu après rollback, 5xx JSON gardé, erreur de passerelle au bilan ([55e3ca4](https://github.com/MyElectricalData/myelectricaldata_new/commit/55e3ca4705c9670e58b99e46fb9067c08b5d5c1c))
* **api:** MED-153 / statut HTTP réel sur un 5xx à corps vide, 200 illisible et timeout typés ([4cf64a8](https://github.com/MyElectricalData/myelectricaldata_new/commit/4cf64a81918b02fdb87f6f973cb18269be442fd7)), closes [#235](https://github.com/MyElectricalData/myelectricaldata_new/issues/235)

## [2.23.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.22.2...2.23.0) (2026-12-05)

### Features

* **codex:** MED-144 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : Contexte : dépôt myelectricaldata_new, front React/Vite/vitest dans apps ([55d94d0](https://github.com/MyElectricalData/myelectricaldata_new/commit/55d94d08d2853240012407bf28b72d78339de648))

### Bug Fixes

* **web:** MED-144 / la page MQTT liste les topics réellement publiés ([#224](https://github.com/MyElectricalData/myelectricaldata_new/issues/224)) ([316ee9e](https://github.com/MyElectricalData/myelectricaldata_new/commit/316ee9effc3bef5416e5590e8858e6305e3b6c77))

## [2.22.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.22.1...2.22.2) (2026-12-05)

### Bug Fixes

* **api:** MED-138 / cumuls de la carte Linky avec le même repli courbe, jour complet et créneaux dédoublonnés ([#238](https://github.com/MyElectricalData/myelectricaldata_new/issues/238)) ([4a8f667](https://github.com/MyElectricalData/myelectricaldata_new/commit/4a8f6678b325a1e7c0a284d203a800160272e6af))
* **api:** MED-138 / get_daily_totals_range se replie sur la courbe pour un jour sans relevé quotidien ([#238](https://github.com/MyElectricalData/myelectricaldata_new/issues/238)) ([8cca04c](https://github.com/MyElectricalData/myelectricaldata_new/commit/8cca04cc51e9cbfdaafbb182d4941829d3a95e18))
* **api:** MED-138 / repli courbe : jour complet exact, pas déduit, tri déterministe ([d275ddd](https://github.com/MyElectricalData/myelectricaldata_new/commit/d275ddd47c0b4a6acbcefe97ae9eb3ab1873d57e))

## [2.22.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.22.0...2.22.1) (2026-12-04)

### Bug Fixes

* **web:** MED-142 / l'aperçu de la période d'analyse dit « (hier) » et annonce la fin complète ([#240](https://github.com/MyElectricalData/myelectricaldata_new/issues/240)) ([176746a](https://github.com/MyElectricalData/myelectricaldata_new/commit/176746a2fff6a16e336d332e9de471d936b0f6f4))

## [2.22.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.21.0...2.22.0) (2026-12-04)

### Features

* **api:** MED-164 / script de latence par route et par minute (logs ingress) ([d20bf79](https://github.com/MyElectricalData/myelectricaldata_new/commit/d20bf79f78823d8fda91adef087b51e1919a4b41))
* **codex:** MED-164 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : Contexte : dépôt FastAPI MyElectricalData (apps/api, Python, pytest-asyn ([6cfdbcf](https://github.com/MyElectricalData/myelectricaldata_new/commit/6cfdbcf3d0b20548f7ba68fb1fc349f73c8807b5))
* **codex:** MED-164 / job [#2](https://github.com/MyElectricalData/myelectricaldata_new/issues/2) : Contexte : dépôt MyElectricalData (apps/api, Python 3.12+, pytest). Tâch ([d11b0fa](https://github.com/MyElectricalData/myelectricaldata_new/commit/d11b0fabeef0b8014dd260855cf7ea0b5b2d6e73))

### Bug Fixes

* **api:** MED-164 / revue : session propre au calcul, cle sans collision ALL, epoque anti-refresh, CSP retiree ([3bc8e01](https://github.com/MyElectricalData/myelectricaldata_new/commit/3bc8e01c02234a22fc07e5d730ddb4095432281d))
* **web:** MED-164 / nginx n'ajoute pas de Cache-Control a /api, doc du cache et de la mesure ([6791af7](https://github.com/MyElectricalData/myelectricaldata_new/commit/6791af733e5e77c1e56dddfacccb8f7288c413f9))

### Performance

* **api:** MED-164 / generation-forecast en cache Valkey avec calcul unique ([98890d7](https://github.com/MyElectricalData/myelectricaldata_new/commit/98890d7abb1a1a717129c4a2ec46634017cb5320))
* **web:** MED-164 / assets haches en cache un an, gzip precompile, en-tetes de securite retablis ([d963fd1](https://github.com/MyElectricalData/myelectricaldata_new/commit/d963fd19ab2cd2c1dd896b4ea64706d2f5ede748))

## [2.21.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.20.1...2.21.0) (2026-12-04)

### Features

* **api:** MED-163 / /openapi.json filtre la spec selon l appelant ([91caa81](https://github.com/MyElectricalData/myelectricaldata_new/commit/91caa8115a2cd1da97cd06bc273db9027f307e72))
* **api:** MED-163 / gardes introspectables et decision can_access partagee ([40a85de](https://github.com/MyElectricalData/myelectricaldata_new/commit/40a85dec8f07627646c11c64da6ef5970dbaec27))
* **codex:** MED-163 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : CONTEXTE ([690bfbe](https://github.com/MyElectricalData/myelectricaldata_new/commit/690bfbe151f201bb410eecf7875562d935fa6079))

## [2.20.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.20.0...2.20.1) (2026-12-04)

### Bug Fixes

* **api:** MED-140 / export HA, current_month_last_year et current_week_evolution sur des périodes de même longueur ([#244](https://github.com/MyElectricalData/myelectricaldata_new/issues/244)) ([77cb6dc](https://github.com/MyElectricalData/myelectricaldata_new/commit/77cb6dcb25d282ac0b8691cb3f129e4ce391e61d))

## [2.20.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.19.0...2.20.0) (2026-12-04)

### Features

* **web:** MED-161 / entrée Aide unique et thème dans Mon compte et Préférences ([e6c744f](https://github.com/MyElectricalData/myelectricaldata_new/commit/e6c744f5b827dbf1414bbcfda387e68fae5fc201))

### Bug Fixes

* **api:** MED-160 / épingle opentelemetry-api<1.46 (fastapi 0.165.1 renvoie 500 avec 1.46.0) ([80eb34e](https://github.com/MyElectricalData/myelectricaldata_new/commit/80eb34e30de86b5cfbc4d45119b09d6a74be56fc))

## [2.19.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.18.3...2.19.0) (2026-12-04)

### Features

* **codex:** MED-160 / job [#1](https://github.com/MyElectricalData/myelectricaldata_new/issues/1) : CONTEXTE. Dépôt FastAPI/SQLAlchemy (apps/api, Python 3.11, pytest-asynci ([d47321e](https://github.com/MyElectricalData/myelectricaldata_new/commit/d47321ed5aac69555720f2984402d8ad8c8fb987))

### Bug Fixes

* **api:** MED-160 / grille du même jour reconnue, lot aligné sur l'unitaire ([523f7b3](https://github.com/MyElectricalData/myelectricaldata_new/commit/523f7b32778efc472e82283beb291e1c4a784eb9))
* **api:** MED-160 / grille historique comparee aussi par sa fin ([f8cd322](https://github.com/MyElectricalData/myelectricaldata_new/commit/f8cd32219d1cdd84b6f2230f187ab8c84d21c840))
* **api:** MED-160 / grilles en jour de Paris : prédécesseur et date seule ([efac3a0](https://github.com/MyElectricalData/myelectricaldata_new/commit/efac3a0c5abd77f1c7133193d17a42621f3f40fd))
* **api:** MED-160 / PUT d'une offre : price_updated_at seulement si un prix change ([8a013b8](https://github.com/MyElectricalData/myelectricaldata_new/commit/8a013b805c34f2038328daf8018ed33c75414be5))
* **api:** MED-160 / renommage, prix lus avant écriture, URL de grille http(s) ([e624c2c](https://github.com/MyElectricalData/myelectricaldata_new/commit/e624c2c598909ecda5d8c67f98222b8738f124ee))

## [2.18.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.18.2...2.18.3) (2026-12-04)

### Bug Fixes

* **web:** MED-157 / icone Administration reduite vers une page permise ([e2138eb](https://github.com/MyElectricalData/myelectricaldata_new/commit/e2138ebfa7b59e72316f8461d964c464c415335a))
* **web:** MED-157 / sous-menu Consommation au clic, menu reduit sans flyout ([83cc7fc](https://github.com/MyElectricalData/myelectricaldata_new/commit/83cc7fc4d1a6174c86dbf99cc699af6b4cad6d0b))

## [2.18.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.18.1...2.18.2) (2026-12-03)

### Bug Fixes

* **web:** MED-137 / historique partiel ou refusé par Enedis signalé, plus de faux « mis en cache avec succès » ([#235](https://github.com/MyElectricalData/myelectricaldata_new/issues/235)) ([680f161](https://github.com/MyElectricalData/myelectricaldata_new/commit/680f1618094341ba093d04a10cbfc4056fef728d))
* **web:** MED-137 / la requête de la page ne défait pas la série fusionnée, pas des anciens points figé ([461121f](https://github.com/MyElectricalData/myelectricaldata_new/commit/461121fd9871bd7cb219598b32c4761251ebc080))
* **web:** MED-137 / rien n'est annoncé en cache quand toutes les séries sont refusées ([3fa665b](https://github.com/MyElectricalData/myelectricaldata_new/commit/3fa665baab445b87d1a9a95d492567351fccb6ca))

## [2.18.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.18.0...2.18.1) (2026-12-03)

### Bug Fixes

* **export-ha:** MED-139 / grille Tempo du jour lue à midi de Paris ([7309f2f](https://github.com/MyElectricalData/myelectricaldata_new/commit/7309f2f83407483f9e034085fd8241cf5621bf26))
* **export-ha:** MED-139 / prix Tempo de l'offre EDF en vigueur du catalogue ([#236](https://github.com/MyElectricalData/myelectricaldata_new/issues/236)) ([9bc1875](https://github.com/MyElectricalData/myelectricaldata_new/commit/9bc1875f3d7418874732013b7b6f417a0455314c))
* **export-ha:** MED-139 / revue : grille Tempo du jour calculé et offre choisie incomplète ([62dac68](https://github.com/MyElectricalData/myelectricaldata_new/commit/62dac68a01d8295003e53a7db54bc038c54f73df))

## [2.18.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.17.1...2.18.0) (2026-12-03)

### Features

* **web:** MED-136 / heures creuses sur la courbe détaillée ([#216](https://github.com/MyElectricalData/myelectricaldata_new/issues/216)) ([1b073c2](https://github.com/MyElectricalData/myelectricaldata_new/commit/1b073c21d6b5b1c581e036eecf483c9e1baa3bfc))

### Bug Fixes

* **web:** MED-136 / graphe HC/HP par mois sur la fenêtre glissante ([#216](https://github.com/MyElectricalData/myelectricaldata_new/issues/216)) ([ad99fef](https://github.com/MyElectricalData/myelectricaldata_new/commit/ad99fef321bdbb9321514726e8d2c75c313504fc))
* **web:** MED-136 / revue : zone HC jusqu'à la fin du créneau, mois réel par série ([#216](https://github.com/MyElectricalData/myelectricaldata_new/issues/216)) ([4f64487](https://github.com/MyElectricalData/myelectricaldata_new/commit/4f64487407db91114b8aee41941ee580e91c5f1e))

## [2.17.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.17.0...2.17.1) (2026-12-02)

### Bug Fixes

* **api:** coûts Tempo jour par jour dans le capteur linky-card de l'export Home Assistant ([b9e54aa](https://github.com/MyElectricalData/myelectricaldata_new/commit/b9e54aae4b2fd0b2445abd89e4928a69a20001ee))
* **web:** coût moyen mensuel calculé sur les jours couverts ([aa49b54](https://github.com/MyElectricalData/myelectricaldata_new/commit/aa49b54d7fb0c992614269af75bd1a91bbf5b474))
* **web:** MED-127 / libellé des jours couverts du coût moyen mensuel ([c436fd4](https://github.com/MyElectricalData/myelectricaldata_new/commit/c436fd411fa781a3929609f0da27a77d9ce0a5b3))
* **web:** MED-127 / périodes de coût en jours calendaires entiers ([682f0c6](https://github.com/MyElectricalData/myelectricaldata_new/commit/682f0c60beca1dda77fed0d31fa4e1e4346f612e))

## [2.17.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.16.1...2.17.0) (2026-12-02)

### Features

* **api:** MED-131 / plafond horaire Enedis commun, arret au premier refus et heure de reprise ([784e59c](https://github.com/MyElectricalData/myelectricaldata_new/commit/784e59c0bf15f43074a61b9c9296b4b6453e23db))
* **helm:** MED-131 / reglages du debit vers Enedis dans le chart serveur ([6dd57c9](https://github.com/MyElectricalData/myelectricaldata_new/commit/6dd57c9c746bea5dce56e68d3de4abe06c9b1dd4))

### Bug Fixes

* **api:** MED-131 / client neuf face a une passerelle d avant MED-131 : reprise a l heure pleine ([4f3e9ce](https://github.com/MyElectricalData/myelectricaldata_new/commit/4f3e9ce86f9e02c279a979143c22f885cee16e82))
* **api:** MED-131 / compteur atomique, refus sans cache et comptage_auto ([ad926c8](https://github.com/MyElectricalData/myelectricaldata_new/commit/ad926c80412bef055ab935994fcae54804b639c0))
* **api:** MED-131 / revue croisee : rafale en attente, panne Valkey, plages scindees, budget courbes ([ab409c4](https://github.com/MyElectricalData/myelectricaldata_new/commit/ab409c4581684030856009832629f3b9a7fdd676))

## [2.16.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.16.0...2.16.1) (2026-12-01)

### Bug Fixes

* **api:** MED-125 / plus d'avertissement BASE quand l'offre choisie remplace le code du contrat ([39b7d48](https://github.com/MyElectricalData/myelectricaldata_new/commit/39b7d48e17b90846e0bd0859598c3dab9d5336a3))
* **api:** option tarifaire de l'offre choisie quand la passerelle n'en donne pas ([9d8a650](https://github.com/MyElectricalData/myelectricaldata_new/commit/9d8a65090f329ba77ab276ae0f2d708224d77d7e))

### Refactoring

* **web:** MED-124 / une seule queryOptions pour la clé export-configs ([ad0b530](https://github.com/MyElectricalData/myelectricaldata_new/commit/ad0b5305f5a001212bf9771c1bff370723d1f224)), closes [#213](https://github.com/MyElectricalData/myelectricaldata_new/issues/213)

## [2.16.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.15.7...2.16.0) (2026-11-30)

### Features

* **api:** rendre facultatifs les capteurs Tempo et Zen Flex de l'export Home Assistant ([a453de9](https://github.com/MyElectricalData/myelectricaldata_new/commit/a453de9f9bc3bf2cba5852a8e261f9464027bd51)), closes [#209](https://github.com/MyElectricalData/myelectricaldata_new/issues/209)

### Bug Fixes

* **web:** configurations d'export toujours relues depuis le serveur ([392b1da](https://github.com/MyElectricalData/myelectricaldata_new/commit/392b1da0b94f584eadb75d1148ad4dc122d5e481))

## [2.15.7](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.15.6...2.15.7) (2026-11-29)

### Bug Fixes

* **api:** MED-122 / consommation detail : refus 400 ADAM-ERR0191 rendu en ENEDIS_ERROR et memorise 7 jours ([da7840b](https://github.com/MyElectricalData/myelectricaldata_new/commit/da7840b7cb96b7a437789ac0761f94b9479aa335))

## [2.15.6](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.15.5...2.15.6) (2026-11-29)

### Bug Fixes

* **api:** ne plus redemander la courbe de charge non souscrite chez Enedis ([cf92f53](https://github.com/MyElectricalData/myelectricaldata_new/commit/cf92f533cd4e2599ddb446328ee642fffa783d42))

## [2.15.5](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.15.4...2.15.5) (2026-11-23)

### Bug Fixes

* **api:** HC et HP de l'export Home Assistant selon le pas de la courbe ([959032d](https://github.com/MyElectricalData/myelectricaldata_new/commit/959032d6b7ac611f637a9876eb278de90a47be2f)), closes [Marlboro62/content-card-linky-new#13](https://github.com/Marlboro62/content-card-linky-new/issues/13)
* **api:** MED-126 / HC et HP de la carte Linky selon le pas de chaque relevé ([94050c2](https://github.com/MyElectricalData/myelectricaldata_new/commit/94050c2d88da73e606deb16f025a45154971340d))
* **api:** MED-126 / pas de repli déduit des seuls relevés sans pas déclaré ([39b11a5](https://github.com/MyElectricalData/myelectricaldata_new/commit/39b11a5fb75f7bb7c1853a11775e56d737424e28))

## [2.15.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.15.3...2.15.4) (2026-11-22)

### Bug Fixes

* **api:** 403 attendu sur /admin/shared-pdls journalisé en INFO ([a2eaab7](https://github.com/MyElectricalData/myelectricaldata_new/commit/a2eaab7695081bf8275cd3803df522834eefd2bc))
* **api:** MED-120 / seul le 403 de /admin/shared-pdls reste attendu, un 401 reste en ERROR ([fe5f673](https://github.com/MyElectricalData/myelectricaldata_new/commit/fe5f673d10381c986a5b702f4438111fc05c4817)), closes [#207](https://github.com/MyElectricalData/myelectricaldata_new/issues/207)

## [2.15.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.15.2...2.15.3) (2026-11-20)

### Bug Fixes

* **api:** consentement accepté quand un PDL est déjà lié au même compte ([24e0f3a](https://github.com/MyElectricalData/myelectricaldata_new/commit/24e0f3a5b161df2c4bb107b99fb6c8f88d92b976)), closes [#206](https://github.com/MyElectricalData/myelectricaldata_new/issues/206)

## [2.15.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.15.1...2.15.2) (2026-11-15)

### Bug Fixes

* **api:** MED-115 / arrêt du batch de courbe de charge sur un refus Enedis 401, 403 ou 429 ([6f0b583](https://github.com/MyElectricalData/myelectricaldata_new/commit/6f0b58349f3a6ab64fb6546aa2a5095476b011d6))
* **api:** MED-115 / pas de repli v5 sur un refus d'accès ou de quota Enedis ([351cd5c](https://github.com/MyElectricalData/myelectricaldata_new/commit/351cd5cdecadb9c8232f9fa7d9448254f6d4845d))
* **api:** MED-115 / pool PostgreSQL dimensionné et transaction du jeton libérée ([fd158f1](https://github.com/MyElectricalData/myelectricaldata_new/commit/fd158f139f6ff36fa0e5e75aef852af3ac4dfba9))

## [2.15.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.15.0...2.15.1) (2026-11-03)

### Bug Fixes

* **api:** MED-103 / lecture quotidienne : une ligne par jour, la plus récente ([b11164e](https://github.com/MyElectricalData/myelectricaldata_new/commit/b11164e0b9693f06fc59a6ae5db13b2ba5353fbb))
* **api:** MED-103 / migration : purge des doublons quotidiens et index partiel sous PostgreSQL < 15 ([255d49f](https://github.com/MyElectricalData/myelectricaldata_new/commit/255d49f53ae00bdb89ac08ac556b9c4f82bc2508))
* **api:** MED-103 / revue : import V1 sans cible nommee, tests doublons compatibles PG 14 ([de0ef55](https://github.com/MyElectricalData/myelectricaldata_new/commit/de0ef55d7e82d28bf9378c97e9af192b620f382f))
* **api:** MED-103 / upsert quotidien sans doublon sous PostgreSQL < 15 ([2b2848b](https://github.com/MyElectricalData/myelectricaldata_new/commit/2b2848ba7c2de131b0aaf0a5ed9b7a7d2205a3e8))

## [2.15.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.14.2...2.15.0) (2026-11-03)

### Features

* **client:** MED-112 / adaptateur passerelle en impersonation pour les PDL partagés ([ab07571](https://github.com/MyElectricalData/myelectricaldata_new/commit/ab07571a251a18a3bdec6553f628def4cf06c8fd))
* **client:** MED-112 / choix des PDL partagés PDL par PDL ([04c6977](https://github.com/MyElectricalData/myelectricaldata_new/commit/04c6977c35bfc72e40b66d365912257f8f782d4e))
* **client:** MED-112 / propriétaire distant des PDL partagés (modèle et migration) ([4bbc029](https://github.com/MyElectricalData/myelectricaldata_new/commit/4bbc029ee816959b1910d52bf77def17f1710edd))
* **client:** MED-112 / synchro des PDL partagés choisis et purge au retrait du partage ([d780a31](https://github.com/MyElectricalData/myelectricaldata_new/commit/d780a31a275561c20ceadff6f7e0cc802b21b41b))

### Bug Fixes

* **api:** MED-112 / corrections de revue de la synchro des PDL partagés ([59a50b9](https://github.com/MyElectricalData/myelectricaldata_new/commit/59a50b9d620ce5e02d70fc669d3377b99b92ce92))
* **auth:** MED-112 / l'impersonation accepte les admins d'ADMIN_EMAILS ([c42174a](https://github.com/MyElectricalData/myelectricaldata_new/commit/c42174a86801e7220fea200a01e00b74a0fc3c4d))
* **client:** MED-112 / recopier la liaison conso/production des PDL ([292880f](https://github.com/MyElectricalData/myelectricaldata_new/commit/292880f2f061c8a771ef5cbc7ee1f4005e28c963))

## [2.14.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.14.1...2.14.2) (2026-11-03)

### Bug Fixes

* **web:** MED-112 / bilan et pages conso/prod sur les PDL partagés ([895f01a](https://github.com/MyElectricalData/myelectricaldata_new/commit/895f01a993fd8294459915d6194e4ef902aba145))
* **web:** MED-112 / useAllPdls n'appelle /admin/shared-pdls qu'en mode serveur ([fe9baca](https://github.com/MyElectricalData/myelectricaldata_new/commit/fe9baca37e058919dd25a8f2225010232f3e9680))

## [2.14.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.14.0...2.14.1) (2026-11-01)

### Bug Fixes

* **api:** MED-104 / dates typees dans la detection des jours manquants sous SQLite ([addf3e2](https://github.com/MyElectricalData/myelectricaldata_new/commit/addf3e2fa5456089686c4f346e626448bb1e55ab)), closes [#192](https://github.com/MyElectricalData/myelectricaldata_new/issues/192)

## [2.14.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.13.4...2.14.0) (2026-11-01)

### Features

* **client, ha:** export des couts, puissance max et capteur de depassement ([9d29446](https://github.com/MyElectricalData/myelectricaldata_new/commit/9d29446dca0355457d3fb29fd7715e2c0dd75a0d))

### Bug Fixes

* **api:** MED-100 / aligne les coûts et la Pmax de la PR [#125](https://github.com/MyElectricalData/myelectricaldata_new/issues/125) sur main 2.13 ([cd0ea71](https://github.com/MyElectricalData/myelectricaldata_new/commit/cd0ea716947d3d8842a37f6dd0b782589866a948))
* **api:** MED-100 / coût total importé en statistique externe <prefix>:cost_<pdl> ([98b9653](https://github.com/MyElectricalData/myelectricaldata_new/commit/98b9653b5440f915532fbc56e61ef3b876311136))
* **api:** MED-100 / revue Codex : coût total sur sa propre reprise, complétude PT15M, puissance du contrat, coûts sans state_class ([83f3a8e](https://github.com/MyElectricalData/myelectricaldata_new/commit/83f3a8eed97486ea05ead8dcfd7ba2f320dcf302))
* **api:** MED-100 / revue Codex, prix du jour, couverture detaillee et Pmax sans repli ([46b825f](https://github.com/MyElectricalData/myelectricaldata_new/commit/46b825f4ad204b5bf8fd175d5b0fac8664cb7fab))
* **ha:** use valid MDI icon for max power over subscribed binary sensor ([a451268](https://github.com/MyElectricalData/myelectricaldata_new/commit/a45126800d1416f818dbe264f2ce215246adbc82))
* **web:** MED-100 / entity_id du coût affiché avec le préfixe d'entité configuré ([73b7642](https://github.com/MyElectricalData/myelectricaldata_new/commit/73b7642029e080675e176bf6fdd412e982cf3c64))

## [2.13.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.13.3...2.13.4) (2026-11-01)

### Bug Fixes

* **web:** ajustements responsives sur mobiles et petits écrans ([a3c7810](https://github.com/MyElectricalData/myelectricaldata_new/commit/a3c7810c7318017f83e2c27021fc053bf6e2f5a6))
* **web:** MED-101 / plages HC de PDLCard en ligne a partir de sm, xs n'existe pas ([35060e5](https://github.com/MyElectricalData/myelectricaldata_new/commit/35060e5093469c169195ea4019ca2685c6d3f453))
* **web:** MED-101 / titre de PageHeader a la ligne des sm, truncate imposait nowrap ([a4700e6](https://github.com/MyElectricalData/myelectricaldata_new/commit/a4700e66fb4a7992ee988ee168f357b08e457a59))

## [2.13.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.13.2...2.13.3) (2026-11-01)

### Bug Fixes

* **web:** make mobile menu scrollable and lock background scroll ([84b458f](https://github.com/MyElectricalData/myelectricaldata_new/commit/84b458ff024030b4e16ba0d632111bfdd5ea3c94))

## [2.13.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.13.1...2.13.2) (2026-10-31)

### Bug Fixes

* **web:** répartition HC/HP au prorata des minutes dans les pages Consommation ([8bc9b65](https://github.com/MyElectricalData/myelectricaldata_new/commit/8bc9b65b85774b105152f4cbc71890b202f2db6f)), closes [#193](https://github.com/MyElectricalData/myelectricaldata_new/issues/193)

## [2.13.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.13.0...2.13.1) (2026-10-31)

### Bug Fixes

* **api:** MED-81 / l'option tarifaire suit l'offre aux prix saisis ([df794f2](https://github.com/MyElectricalData/myelectricaldata_new/commit/df794f23536a5eac678350dabc03f845702e9b87)), closes [#179](https://github.com/MyElectricalData/myelectricaldata_new/issues/179)

## [2.13.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.12.5...2.13.0) (2026-10-31)

### Features

* **api:** saisir les prix de son offre en mode client ([fdc8a21](https://github.com/MyElectricalData/myelectricaldata_new/commit/fdc8a218e778d12bba1de22d58edc8107fa0b19d))

### Bug Fixes

* **api:** MED-93 / prorata HC/HP des stats sur le pas de chaque releve, HP + HC = total ([e35a8d9](https://github.com/MyElectricalData/myelectricaldata_new/commit/e35a8d9323fda16bfb882fe939a9159f148cdab6))
* **web:** montants de l'offre saisie affichés au format français ([bce3741](https://github.com/MyElectricalData/myelectricaldata_new/commit/bce37414936224502857c052ae861538ad2a87c4))

## [2.12.5](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.12.4...2.12.5) (2026-10-31)

### Bug Fixes

* **api:** borner aussi les lectures de l'interface à la mise en service du contrat ([b965342](https://github.com/MyElectricalData/myelectricaldata_new/commit/b965342027bc2402ad613a4b27557dfef9e62bf7)), closes [#188](https://github.com/MyElectricalData/myelectricaldata_new/issues/188)
* **api:** ne pas synchroniser avant la mise en service du contrat ([7660691](https://github.com/MyElectricalData/myelectricaldata_new/commit/7660691fc2e91c837ee7aec653202a77c1bbf64b)), closes [#188](https://github.com/MyElectricalData/myelectricaldata_new/issues/188)
* **api:** répartir les créneaux HC/HP au prorata des minutes ([b0192f7](https://github.com/MyElectricalData/myelectricaldata_new/commit/b0192f7a7ba4d6184b8d469aa9c060783f7d2679))

## [2.12.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.12.3...2.12.4) (2026-10-31)

### Bug Fixes

* **api:** retablir le format v1 d'ecowatt et tempo pour content-card-linky ([60720e2](https://github.com/MyElectricalData/myelectricaldata_new/commit/60720e2c9eff2cf202b67fdaa1c5101872a69072)), closes [#190](https://github.com/MyElectricalData/myelectricaldata_new/issues/190)

## [2.12.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.12.2...2.12.3) (2026-10-31)

### Bug Fixes

* **api:** MED-86 / la liste pending renvoie power_variants ([9b2ecf4](https://github.com/MyElectricalData/myelectricaldata_new/commit/9b2ecf45304d76cb10b39c58e662f41b907478e7))

## [2.12.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.12.1...2.12.2) (2026-10-31)

### Bug Fixes

* **api:** MED-89 / logs Valkey en listes plafonnees par niveau ([ccf6c07](https://github.com/MyElectricalData/myelectricaldata_new/commit/ccf6c076f43914597cd8bcc27882d4508a197106))
* **helm:** MED-88 / maxMemory valkey pris en compte et limite 512Mi ([b18aba0](https://github.com/MyElectricalData/myelectricaldata_new/commit/b18aba0b8658ce2c1bfdccdf7f651cc506067554))

## [2.12.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.12.0...2.12.1) (2026-10-28)

### Bug Fixes

* **export:** MED-83 / declarer entity_language dans le schema Home Assistant ([b64c4be](https://github.com/MyElectricalData/myelectricaldata_new/commit/b64c4be7bac17fd775c113d6269ef179643010b9)), closes [#172](https://github.com/MyElectricalData/myelectricaldata_new/issues/172)
* **web:** MED-82 / taux de taxes à la date du prix de l'offre ([23495dd](https://github.com/MyElectricalData/myelectricaldata_new/commit/23495ddf63d2e5a112415c5ef38e8129ef1dbfbd)), closes [#176](https://github.com/MyElectricalData/myelectricaldata_new/issues/176)

## [2.12.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.11.0...2.12.0) (2026-10-28)

### Features

* **export:** attribut last_year de l'export content-card-linky ([621dbd0](https://github.com/MyElectricalData/myelectricaldata_new/commit/621dbd0b465e2d42fb905e3915291d986fa4de5e)), closes [Marlboro62/content-card-linky-new#2](https://github.com/Marlboro62/content-card-linky-new/issues/2)
* **export:** noms des entités Home Assistant en français, option entity_language ([2de1c75](https://github.com/MyElectricalData/myelectricaldata_new/commit/2de1c75a545659b60c8d14ff48edb1a287296480))
* **web:** détail des taxes comprises dans le coût (accise, TVA) ([de6e43a](https://github.com/MyElectricalData/myelectricaldata_new/commit/de6e43a0fc65bad9f322f0d743d8cdf82e46563f))

### Bug Fixes

* **api:** MED-79 / import V1 controle les colonnes lues au lieu de la revision Alembic ([2db43a8](https://github.com/MyElectricalData/myelectricaldata_new/commit/2db43a81ee823c0f007fec32b93eedbc0280faa1)), closes [#164](https://github.com/MyElectricalData/myelectricaldata_new/issues/164) [#164](https://github.com/MyElectricalData/myelectricaldata_new/issues/164)
* **contribute:** MED-80 / bascule en proposition apres un 403 sur la creation directe ([2e70b7e](https://github.com/MyElectricalData/myelectricaldata_new/commit/2e70b7ec10dda06b2a089b6679b8137f0e1b4ab8))
* **contribute:** MED-80 / contribution fournisseur seul et approbations alignees ([328927b](https://github.com/MyElectricalData/myelectricaldata_new/commit/328927bcb124a37a1b750d34a6349b8a605e802a))
* **contribute:** MED-80 / proposer un fournisseur par contribution ([0eb8489](https://github.com/MyElectricalData/myelectricaldata_new/commit/0eb84899340ab7fa12716e0b2811ae5b1633554c))
* **export:** année précédente à date jusqu'au même jour, pas au 28 ([f6c7cd6](https://github.com/MyElectricalData/myelectricaldata_new/commit/f6c7cd636c797c1e14fcae5116ef23b759fad1fa))

## [2.11.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.10.0...2.11.0) (2026-10-28)

### Features

* **docker:** MED-75 / docker-compose.client.yml a un seul service ([614d760](https://github.com/MyElectricalData/myelectricaldata_new/commit/614d760d39892cc2a9cc9f3d17d0ae74ea4319dc))
* **docker:** MED-75 / image client unique, front et API dans un conteneur ([a38bd67](https://github.com/MyElectricalData/myelectricaldata_new/commit/a38bd67e21a0c7ac915e2dfc874a70e67eb362c4))

### Bug Fixes

* **docker:** MED-75 / sonde de l'image client insensible a ALLOWED_HOSTS ([ef054e3](https://github.com/MyElectricalData/myelectricaldata_new/commit/ef054e3649c5d1100bd41e71189ebd4598279a57))

### Refactoring

* **web:** MED-75 / env.js et proxy /api dans un script partage runtime-config.sh ([c6eedfa](https://github.com/MyElectricalData/myelectricaldata_new/commit/c6eedfa0dabede3d1b56869af2003c4a8ebc295c))

## [2.10.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.9.2...2.10.0) (2026-10-27)

### Features

* **web:** lien « Passerelle » dans le menu en mode client ([01cd966](https://github.com/MyElectricalData/myelectricaldata_new/commit/01cd966118b8bbb81b9a5c29ce0bc0fdbef775c5)), closes [#142](https://github.com/MyElectricalData/myelectricaldata_new/issues/142)

### Bug Fixes

* **api:** compter et expliquer l'import Energy Dashboard planifié ([8322f4b](https://github.com/MyElectricalData/myelectricaldata_new/commit/8322f4b37c35d397bfa94dc2c3d63b49409fcf62)), closes [#177](https://github.com/MyElectricalData/myelectricaldata_new/issues/177)
* **api:** synchroniser et accepter les offres obsolètes en mode client ([6433bf7](https://github.com/MyElectricalData/myelectricaldata_new/commit/6433bf7b43368da99a4c256513de10684a024239)), closes [#173](https://github.com/MyElectricalData/myelectricaldata_new/issues/173)
* **web:** texte d'exemple clair pour le jeton Home Assistant ([428de28](https://github.com/MyElectricalData/myelectricaldata_new/commit/428de2857d97d4084663923194cf3772741dedad)), closes [#177](https://github.com/MyElectricalData/myelectricaldata_new/issues/177)

## [2.9.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.9.1...2.9.2) (2026-10-27)

### Bug Fixes

* **api:** MED-53 / approbation d'une nouvelle grille identique en unitaire et en lot ([2e9e319](https://github.com/MyElectricalData/myelectricaldata_new/commit/2e9e3193f7d92d2981778045c970b37fffdfc17c)), closes [#145](https://github.com/MyElectricalData/myelectricaldata_new/issues/145)
* **contribute:** MED-53 / revue Codex, lot sans clôture orpheline et réimport sans clôture périmée ([37f938a](https://github.com/MyElectricalData/myelectricaldata_new/commit/37f938a959a8604aecc0404da4b24e7b9cf66b11))
* **contribute:** MED-53 / veille couverte jusqu'a minuit heure de Paris et grille sans valid_from close ([b89dd0e](https://github.com/MyElectricalData/myelectricaldata_new/commit/b89dd0efedf5efd28d9d20e8af10eb773c4322e3)), closes [#158](https://github.com/MyElectricalData/myelectricaldata_new/issues/158)
* **web:** MED-53 / grilles ouvertes multiples et groupes compares avec leur nom ([d512d40](https://github.com/MyElectricalData/myelectricaldata_new/commit/d512d402e22fb6bd4c4a75fb9714fff2ebd85ff7)), closes [#158](https://github.com/MyElectricalData/myelectricaldata_new/issues/158)
* **web:** MED-53 / import IA, une nouvelle grille clot l'ancienne a la veille ([ac093cd](https://github.com/MyElectricalData/myelectricaldata_new/commit/ac093cd6c618562a6c0b448b11559369f8cf2616)), closes [#145](https://github.com/MyElectricalData/myelectricaldata_new/issues/145)
* **web:** MED-53 / revue, cloture apres validation et debuts compares au jour ([7cab82b](https://github.com/MyElectricalData/myelectricaldata_new/commit/7cab82b3bacd515b0ef72fd3963cb1df774cc218))

## [2.9.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.9.0...2.9.1) (2026-10-26)

### Bug Fixes

* **web:** MED-68 / corrections de revue du rafraichissement automatique ([2dac887](https://github.com/MyElectricalData/myelectricaldata_new/commit/2dac887c05512735a526f7bdd9cda3efee97f9b6))
* **web:** MED-68 / recuperation automatique des donnees en mode client ([4e91fb2](https://github.com/MyElectricalData/myelectricaldata_new/commit/4e91fb22d25f4581f8c8509653512f14353f01d2))

## [2.9.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.8.1...2.9.0) (2026-10-16)

### Features

* **web:** MED-67 / lien « changer d'offre » dans le badge d'offre close ([f3b5b64](https://github.com/MyElectricalData/myelectricaldata_new/commit/f3b5b647b84da3cb50ea0ba4d1a8cb1c953c4070))

### Bug Fixes

* **web:** MED-67 / Consommation € retrouve l'offre du PDL même close ([f2dc283](https://github.com/MyElectricalData/myelectricaldata_new/commit/f2dc28343ee2a11e9e57679266f9137b6573c71e))
* **web:** MED-67 / une seule définition de la requête des fournisseurs ([e75db23](https://github.com/MyElectricalData/myelectricaldata_new/commit/e75db235308c7170e2d05083ad4964dd99020632))
* **web:** MED-67 / une seule définition de la requête des offres avec historique ([c28544b](https://github.com/MyElectricalData/myelectricaldata_new/commit/c28544b479cbfd1172a8185cc63b46affad53849))

## [2.8.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.8.0...2.8.1) (2026-10-16)

### Bug Fixes

* **api:** MED-64 / l import V1 elargit les bornes des statuts de synchro ([b16fd0a](https://github.com/MyElectricalData/myelectricaldata_new/commit/b16fd0a5a3fbf123b5d350569b35f63de3454d10))
* **api:** MED-64 / ne combler via la passerelle que les trous de sa fenetre ([b041085](https://github.com/MyElectricalData/myelectricaldata_new/commit/b041085c9a954854232488b7f119dc28cbc47467))
* **web:** MED-64 / afficher toutes les annees disponibles dans les agregats ([af18400](https://github.com/MyElectricalData/myelectricaldata_new/commit/af18400bfc78ad972098ef64b59a289058b977e0))
* **web:** MED-64 / demander tout l historique local au lieu de 3 ans ([d4df0d2](https://github.com/MyElectricalData/myelectricaldata_new/commit/d4df0d2fc2e02fdf7f5e7137d65afccc7694f2af))
* **web:** MED-64 / libelles de profondeur selon la plage chargee ([7a13b61](https://github.com/MyElectricalData/myelectricaldata_new/commit/7a13b615cd92cf42261bd7cf3ad6d8edecba3d4e))
* **web:** MED-64 / morceaux journaliers a fin incluse, sans chevauchement ([154cd11](https://github.com/MyElectricalData/myelectricaldata_new/commit/154cd112b6ef8342892dc1d1aa990ff3a90b33f5))
* **web:** MED-64 / morceaux journaliers contigus, calendrier de la courbe et periodes en UTC ([183cba4](https://github.com/MyElectricalData/myelectricaldata_new/commit/183cba42e65f6083337225d35481dd7682170761))

## [2.8.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.7.1...2.8.0) (2026-10-16)

### Features

* **api:** MED-65 / client local sur SQLite ([65ca4bc](https://github.com/MyElectricalData/myelectricaldata_new/commit/65ca4bc9aeaaa4e0ada0fd82a96484e81e027e11))
* **docker:** MED-65 / compose client sur SQLite, sans service PostgreSQL ([4594dc2](https://github.com/MyElectricalData/myelectricaldata_new/commit/4594dc2b050472aab5ea336ca537f134bd11b2f2))
* **helm:** MED-65 / client sur SQLite quand aucune base PostgreSQL n'est configurée ([f4a548c](https://github.com/MyElectricalData/myelectricaldata_new/commit/f4a548cb17f1e72b51b3e056d196f8b18e99e3d9))
* **helm:** MED-65 / refuser le mode SQLite sans persistance du backend ([460c920](https://github.com/MyElectricalData/myelectricaldata_new/commit/460c920b2773077b4df291a5404d030ece37b592))

### Bug Fixes

* **api:** MED-65 / amorcage SQLite rejouable apres un premier demarrage interrompu ([c1505fa](https://github.com/MyElectricalData/myelectricaldata_new/commit/c1505fa6d1c9cebbbc03e58435db435d162f3a72))
* **helm:** MED-65 / garder le PVC du backend a la desinstallation en mode SQLite ([6863da0](https://github.com/MyElectricalData/myelectricaldata_new/commit/6863da0a923c2030c880d09b4564a66ed240c90b))

## [2.7.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.7.0...2.7.1) (2026-10-15)

### Bug Fixes

* **web:** MED-63 / appliquer les correctifs Alpine sur l'image nginx (CVE-2026-85091) ([f1ca8b5](https://github.com/MyElectricalData/myelectricaldata_new/commit/f1ca8b590db46d128908a1fca1508fd3491210f2))

## [2.7.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.6.1...2.7.0) (2026-10-15)

### Features

* **api:** MED-60 / import de l'historique du client local V1 ([9dae78c](https://github.com/MyElectricalData/myelectricaldata_new/commit/9dae78cd6d0fc8bcb435ee92428dce30219e7bee))

### Bug Fixes

* **api:** MED-60 / import V1 aligné sur les fenêtres de synchro V2 (revue) ([ba3b328](https://github.com/MyElectricalData/myelectricaldata_new/commit/ba3b3280bc833454c7fea00d3617f59200698ab6))
* **api:** MED-60 / indiquer la synchro des PDL quand l'import V1 en ignore ([d1a2db4](https://github.com/MyElectricalData/myelectricaldata_new/commit/d1a2db47953a6ea37e48d6224adebbaa0bcf0c70))
* **api:** MED-60 / refuser l'import V1 vers un PostgreSQL < 15 ([8b20c66](https://github.com/MyElectricalData/myelectricaldata_new/commit/8b20c6681a9d94872c58beca52695c47856ba0d0))

## [2.6.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.6.0...2.6.1) (2026-10-15)

### Bug Fixes

* **sync:** gracefully handle gateway 404 on Zen Flex calendar ([b7949dc](https://github.com/MyElectricalData/myelectricaldata_new/commit/b7949dcf8bc3e40ae998dc92e65bbbf762e77041))
* **sync:** MED-50 / quota passerelle en HTTP 200 et arret du PDL entier ([9dd665c](https://github.com/MyElectricalData/myelectricaldata_new/commit/9dd665cbf4989f56fe8cfb20570d12c0013036cf)), closes [#137](https://github.com/MyElectricalData/myelectricaldata_new/issues/137)
* **sync:** MED-50 / suspendre la synchro du compte jusqu'a minuit UTC apres un quota ([c973fc0](https://github.com/MyElectricalData/myelectricaldata_new/commit/c973fc02b1ab3114d1fca7e8fb302fd65770323f))

## [2.6.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.5.6...2.6.0) (2026-10-15)

### Features

* **api:** MED-43 / cache négatif des refus 400 par jour ([c5e0576](https://github.com/MyElectricalData/myelectricaldata_new/commit/c5e0576a41d539d301042845cd511e5d52f37945))
* **web:** MED-52 / proxy /api optionnel du conteneur frontend (API_PROXY_URL) ([d3e6f3e](https://github.com/MyElectricalData/myelectricaldata_new/commit/d3e6f3e1c34fd933fc68d58fdfe12b9f67142152))

### Bug Fixes

* **api:** MED-43 / marques par jour réservées aux refus de période ([8b9945e](https://github.com/MyElectricalData/myelectricaldata_new/commit/8b9945e1eef0b4b9c1dbb618a036d0ef8e3332f8))
* **docker:** MED-52 / compose client avec PostgreSQL et images publiques myelectricaldata_new ([f8876ac](https://github.com/MyElectricalData/myelectricaldata_new/commit/f8876acd87c8a9318e94d094a5305468ad46a63b)), closes [#108](https://github.com/MyElectricalData/myelectricaldata_new/issues/108)
* **docker:** MED-52 / SECRET_KEY vide par défaut au lieu d'une clé publique connue ([ca498f6](https://github.com/MyElectricalData/myelectricaldata_new/commit/ca498f6e57f4674f1044c9ef9e1b65a82832846f))
* MED-52 / corrections de la revue (DNS du proxy, mot de passe PostgreSQL, docs Helm et serveur) ([b4d78ad](https://github.com/MyElectricalData/myelectricaldata_new/commit/b4d78ad33533a8103abd3c4ab64060628915ea8d))

## [2.5.6](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.5.5...2.5.6) (2026-10-15)

### Bug Fixes

* **api:** MED-43 / servir le jour récent partiel quand Enedis renvoie vide ([8ff0e7c](https://github.com/MyElectricalData/myelectricaldata_new/commit/8ff0e7c1b1232b06458a886a73205520413c4760))

## [2.5.5](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.5.4...2.5.5) (2026-10-15)

### Bug Fixes

* **api:** resolve static dir and pyproject.toml relative to the package ([5b56f3c](https://github.com/MyElectricalData/myelectricaldata_new/commit/5b56f3c40d5e623d36b1b7005fa66e689812f679))
* **web:** resolve SSE export URLs from runtime API base URL ([e5699ae](https://github.com/MyElectricalData/myelectricaldata_new/commit/e5699aed5fcd992d3ff2bffabe4cbfd0705d3460))

## [2.5.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.5.3...2.5.4) (2026-10-15)

### Bug Fixes

* **sync:** prise en compte du HTTP 429 et résilience de l'adresse ([28ece03](https://github.com/MyElectricalData/myelectricaldata_new/commit/28ece03b1abfe430a03dc15d45b962ea05c1cd8a))
* **web:** MED-24 / chaque relevé compte pour son propre pas (kWh, production, bilan) ([58c76d5](https://github.com/MyElectricalData/myelectricaldata_new/commit/58c76d58305b2109b855c273586951ea37bdad8f))
* **web:** MED-24 / comparaisons ramenées sur les créneaux du jour affiché ([1239f01](https://github.com/MyElectricalData/myelectricaldata_new/commit/1239f014dbd976ee39b1a92d33ccecbe94ca9df5))
* **web:** MED-24 / pas par relevé dans l'Euro, le Simulateur, les exports et les comparaisons ([22cc191](https://github.com/MyElectricalData/myelectricaldata_new/commit/22cc191fe7f57c0526a123199b1cbc51d1bee875))
* **web:** MED-24 / suites de la revue (fuseau, pas nul, replis, libellé du pas) ([d76a691](https://github.com/MyElectricalData/myelectricaldata_new/commit/d76a691af5ef9e6914a9514caaa0ae0af62c0107))

## [2.5.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.5.2...2.5.3) (2026-10-14)

### Refactoring

* **export:** MED-48 / déclarer _ha_version sur HomeAssistantExporter ([cafa022](https://github.com/MyElectricalData/myelectricaldata_new/commit/cafa022faee5e848b88ad2874992b61142082454))

## [2.5.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.5.1...2.5.2) (2026-10-14)

### Bug Fixes

* **export:** mean_type et unit_class dans les métadonnées de recorder/import_statistics (HA 2025.11+) ([7c57021](https://github.com/MyElectricalData/myelectricaldata_new/commit/7c57021cb8265748dd34194942346445c580f6c3))
* **scheduler:** MED-32 / zen_flex compté dans l'export MQTT planifié ([069a991](https://github.com/MyElectricalData/myelectricaldata_new/commit/069a991dbf5a047d8d3cf92269398a31455a9029))

## [2.5.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.5.0...2.5.1) (2026-10-14)

### Bug Fixes

* **export:** support MQTT in scheduler and correct models imports in mqtt exporter ([93273cd](https://github.com/MyElectricalData/myelectricaldata_new/commit/93273cd0ebf0e17315d3a386139d60f36c12ba65))
* **web:** prise en compte du pas par point (PT15M/PT30M) dans les calculs de consommation ([bd813ff](https://github.com/MyElectricalData/myelectricaldata_new/commit/bd813ffc991fde25b1b3c00e785f421c1db6861e))

## [2.5.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.4.4...2.5.0) (2026-10-14)

### Features

* **api:** MED-43 / use_cache par défaut et cache négatif des refus 400 Enedis ([d0084df](https://github.com/MyElectricalData/myelectricaldata_new/commit/d0084df5c8e4744f6a93b66ed886aaa4324b45f6))

### Bug Fixes

* **api:** MED-43 / corrections de revue du cache par défaut ([51a6547](https://github.com/MyElectricalData/myelectricaldata_new/commit/51a6547f92409dbb767c8b2018216d175616b590))

## [2.4.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.4.3...2.4.4) (2026-10-06)

### Bug Fixes

* **api:** MED-30 / plage rejetée par ADAM-ERR0123 mémorisée 24 h ([a9fae8a](https://github.com/MyElectricalData/myelectricaldata_new/commit/a9fae8acbc83aaf52317f09cc2fe19a4794a5d91))

## [2.4.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.4.2...2.4.3) (2026-10-06)

### Bug Fixes

* **api:** MED-30 / cache jour par jour de /production/daily et /production/detail ([3ad2c63](https://github.com/MyElectricalData/myelectricaldata_new/commit/3ad2c635d18cb60884b3733a31001cc930e3f1b2))
* **api:** MED-30 / corrections de la revue du cache jour par jour de la production ([a15599b](https://github.com/MyElectricalData/myelectricaldata_new/commit/a15599bd8d1126b519fd9ac4af02bd644b59b290))

## [2.4.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.4.1...2.4.2) (2026-10-05)

### Bug Fixes

* **export:** MED-18 / dernière somme des séries absentes de la fenêtre de 30 jours ([6a20e8c](https://github.com/MyElectricalData/myelectricaldata_new/commit/6a20e8c50477e8486033369b48e39c04acc7f506)), closes [#111](https://github.com/MyElectricalData/myelectricaldata_new/issues/111)
* **export:** MED-18 / import incrémental sans rejeu, repli sans suppression ([fa36b79](https://github.com/MyElectricalData/myelectricaldata_new/commit/fa36b79f3b1f2f5f2e6f99ba2f133eebe402a36f))
* **export:** MED-18 / point de reprise par série en import incrémental home assistant ([dc0aae6](https://github.com/MyElectricalData/myelectricaldata_new/commit/dc0aae66ca9718f1ab362b60d1840318e83866a3))
* **export:** MED-18 / sommes cumulées continues en import incrémental home assistant ([b7b5f6e](https://github.com/MyElectricalData/myelectricaldata_new/commit/b7b5f6eebe03dfe54cb8ea963ad04fa3e3d08093)), closes [#111](https://github.com/MyElectricalData/myelectricaldata_new/issues/111)

## [2.4.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.4.0...2.4.1) (2026-10-05)

### Bug Fixes

* **web:** MED-29 / revue de la période d'analyse en mode client ([c5da979](https://github.com/MyElectricalData/myelectricaldata_new/commit/c5da9796bd6f5b750e2d64e24cc411f644410dfb))

## [2.4.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.3.0...2.4.0) (2026-10-05)

### Features

* **web:** période d'analyse accessible en mode client ([793dae1](https://github.com/MyElectricalData/myelectricaldata_new/commit/793dae1824e02893ff0481961833684a0995b3fd))

## [2.3.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.2.0...2.3.0) (2026-10-05)

### Features

* **api:** MED-27 / calendrier EDF Zen Flex (source, cache, route, synchro client) ([4c8c287](https://github.com/MyElectricalData/myelectricaldata_new/commit/4c8c2870b0b7fe33d5a524a32d77d6edce88241a))
* **export:** MED-27 / capteurs zen flex et coût énergie au calendrier ([420114b](https://github.com/MyElectricalData/myelectricaldata_new/commit/420114b6d7ac3f2b663936dbca7c0ebcb4c77184))
* **export:** MED-27 / heures creuses zen flex de la grille fournisseur edf ([db5424d](https://github.com/MyElectricalData/myelectricaldata_new/commit/db5424d47a46073ff08338b90eec7096a76af2ce))
* **web:** MED-27 / entités zen flex dans la page home assistant ([2ad5fe7](https://github.com/MyElectricalData/myelectricaldata_new/commit/2ad5fe73ceeca393f6aaadf905e21af65cb5a1a5))

### Bug Fixes

* **api:** MED-22 / migration clean_offer_names_v2 portable PostgreSQL et SQLite ([3e0bc05](https://github.com/MyElectricalData/myelectricaldata_new/commit/3e0bc05a41e750f49f8f9aeb96194d6957d2f2bb)), closes [#127](https://github.com/MyElectricalData/myelectricaldata_new/issues/127)
* **api:** MED-22 / nettoyage complet des noms dans une nouvelle migration ([35005d9](https://github.com/MyElectricalData/myelectricaldata_new/commit/35005d957480f5e8c14ed97583fec06fecb71f73))
* **api:** MED-22 / normaliser le nom des offres a l'application d'une contribution ([3a5db09](https://github.com/MyElectricalData/myelectricaldata_new/commit/3a5db09d8811ecfb42cef0b23155866d230e3659))
* **api:** MED-22 / recopier la puissance dans power_kva avant de la retirer du nom ([4330793](https://github.com/MyElectricalData/myelectricaldata_new/commit/433079379da027d6691cff3709d3383c192344b5))
* **api:** MED-22 / scraper EDF, offres Zen Week-End sous leur nom commercial ([f0c5983](https://github.com/MyElectricalData/myelectricaldata_new/commit/f0c5983300502de9e2e890ae3e2c2fae27c42a65))
* **api:** MED-27 / scraper zen flex aligné sur la convention des offres de la passerelle ([0f0c7ac](https://github.com/MyElectricalData/myelectricaldata_new/commit/0f0c7ac26ad5028939e00c678619328565d29129))
* **export:** MED-27 / cast sqlalchemy masqué par typing.cast ([7dfe475](https://github.com/MyElectricalData/myelectricaldata_new/commit/7dfe47590e086d8b445ad8365e7f6099c3ec689f))
* **export:** MED-27 / corrections de la revue zen flex ([fcc7da2](https://github.com/MyElectricalData/myelectricaldata_new/commit/fcc7da2bfe8bb233e33fd968b9a2ef8ac82c1a75))
* **export:** MED-27 / zen flex sur le préfixe d'entités de MED-17 et migration chaînée ([517770c](https://github.com/MyElectricalData/myelectricaldata_new/commit/517770c15cdb5816705aa5ce058d2325b0934bb5))
* MED-22 / garder "Option Flex" dans le nom des offres Zen Flex ([7d30b5c](https://github.com/MyElectricalData/myelectricaldata_new/commit/7d30b5c24bcdfec55307f14d28e2020764d52716))
* MED-22 / migration plus sure (offres courantes, references, noms jamais vides) ([ce65bda](https://github.com/MyElectricalData/myelectricaldata_new/commit/ce65bda322af04af8c5d466d90a3725fe4e0f3fd))
* MED-22 / ne plus envoyer la cle de groupe du front comme nom d'offre ([1f12b86](https://github.com/MyElectricalData/myelectricaldata_new/commit/1f12b8684dc46acf257ad80973b815ae8ccd06ff))
* **offers:** MED-10 / wip fevrier 2026, nettoyage des noms d'offres et scraper edf ([ebb9027](https://github.com/MyElectricalData/myelectricaldata_new/commit/ebb9027037ee795f4e9610e553716b8d54403a3c))
* **web:** MED-22 / corrections de la revue du decoupage de la page Contribute ([b4ae364](https://github.com/MyElectricalData/myelectricaldata_new/commit/b4ae3648ffd5e1d7923a7225099800ee927712fb))
* **web:** MED-22 / dates de groupe en champs controles, avec bordure, effacement et badges ([bb55403](https://github.com/MyElectricalData/myelectricaldata_new/commit/bb55403456178d327645bf5361c0324c7b714699))
* **web:** MED-22 / getCleanOfferName sur les memes regles que le backend ([ad709d2](https://github.com/MyElectricalData/myelectricaldata_new/commit/ad709d27243106bee9d243ae44810a7c7f957dba))
* **web:** MED-22 / import IA, recharger les offres du serveur avant comparaison ([48c893b](https://github.com/MyElectricalData/myelectricaldata_new/commit/48c893b9dfea84efb6dd6ca95479446e66537f39))
* **web:** MED-22 / import IA, repli sur l'offre expiree la plus recente ([0213312](https://github.com/MyElectricalData/myelectricaldata_new/commit/0213312ea54421c0ceffe67dbe0dd23b17e7f673))
* **web:** MED-22 / libelles, couleurs et periodes comme avant le decoupage ([36742a8](https://github.com/MyElectricalData/myelectricaldata_new/commit/36742a801bc5dc1a187ad4215bfc998ca3860e09))
* **web:** MED-22 / offres expirees sans suppression ni duplication en mode edition ([0968919](https://github.com/MyElectricalData/myelectricaldata_new/commit/09689191fb4c904cc3c6d4ca50492dd25091c79e))
* **web:** MED-22 / periodsOverlap, une offre sans date face a une grille datee ne chevauche pas ([2275623](https://github.com/MyElectricalData/myelectricaldata_new/commit/22756237f7b22f741c275a920fae39d5a462840a))
* **web:** MED-22 / sans fournisseur ou type "all", inviter a selectionner au lieu d'afficher les groupes ([b4243a3](https://github.com/MyElectricalData/myelectricaldata_new/commit/b4243a344bf4a75c530e859c3e42174bb6023f00))

### Refactoring

* **contribute:** MED-10 / wip fevrier 2026, decoupage de la page contribute ([f0c1a89](https://github.com/MyElectricalData/myelectricaldata_new/commit/f0c1a892c883fa9ca3f9076c1f8e5a6f53ca167c))
* **web:** MED-22 / retirer l'etat du formulaire d'ajout mort et formatValue ([b20c036](https://github.com/MyElectricalData/myelectricaldata_new/commit/b20c036bbbd9c0405e76bc8babb3e3c94e78637b))

## [2.2.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.1.2...2.2.0) (2026-10-05)

### Features

* **api:** MED-17 / get_day_total se replie sur les mesures détaillées ([8680779](https://github.com/MyElectricalData/myelectricaldata_new/commit/8680779683b186105741167161a51f7bf55d937a)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110) [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)
* **api:** MED-17 / l'adapter du mode client demande le cache serveur ([bb51d4d](https://github.com/MyElectricalData/myelectricaldata_new/commit/bb51d4da969c434c9c07a1c239639557258e0548)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)
* **api:** MED-17 / puissance max servie depuis la base locale, lots détaillés vides en attente ([4352ba5](https://github.com/MyElectricalData/myelectricaldata_new/commit/4352ba55474f7c600b1d29f6c0f1f9cc42ee7640)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110) [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)
* **api:** MED-17 / scheduler sobre, hôtes acceptés paramétrables, exports après sync ([68eb763](https://github.com/MyElectricalData/myelectricaldata_new/commit/68eb76383282b7c9e9dfce6662caa3b6708bbaa7)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)
* **api:** MED-17 / sync du mode client : J-1, rafraîchissement et puissance max ([a1a73f5](https://github.com/MyElectricalData/myelectricaldata_new/commit/a1a73f569dd7893e234564279e6c359a8b96cda9)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110) [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)
* **api:** MED-17 / table max_power_data et contraintes NULLS NOT DISTINCT ([17211ea](https://github.com/MyElectricalData/myelectricaldata_new/commit/17211eaa56a990bbef3fb3b1c97854b68c1f0033)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110) [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)
* **export:** MED-17 / préfixe des entités home assistant configurable ([843b006](https://github.com/MyElectricalData/myelectricaldata_new/commit/843b0065c4d2866d8d84e08b8038ac402612995d)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)
* **web:** MED-17 / aperçu des entités home assistant selon le préfixe ([1870f63](https://github.com/MyElectricalData/myelectricaldata_new/commit/1870f63f8ea71294e4a53e32338930d5ceb743a8)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)
* **web:** MED-17 / valeurs par défaut des formulaires d'export au démarrage du conteneur ([5e34dc3](https://github.com/MyElectricalData/myelectricaldata_new/commit/5e34dc3b5ef86d63d609d99fcbe1d66f2194db27)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)

### Bug Fixes

* **api:** MED-17 / corrections de la revue : sync unique, rafraîchissement sûr, use_cache transmis ([ffdfad5](https://github.com/MyElectricalData/myelectricaldata_new/commit/ffdfad5085247da4c06719cb1034149f74eed3a9))
* **api:** MED-17 / puissance max : plage de dates inversée refusée ([ae4dce0](https://github.com/MyElectricalData/myelectricaldata_new/commit/ae4dce042e286263058c2fcc5c66014f2a12bc12)), closes [#128](https://github.com/MyElectricalData/myelectricaldata_new/issues/128)
* **export:** MED-17 / tempo : jours restants par quota et prix de l'offre sélectionnée ([4338986](https://github.com/MyElectricalData/myelectricaldata_new/commit/4338986d16284bcb588195897f95575ca05f4051)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)
* MED-17 / corrections de la revue du lot 4 (préfixe, sondes de santé, tempo, env.js) ([1ec1218](https://github.com/MyElectricalData/myelectricaldata_new/commit/1ec12180e7160a48ea4af96e7261c5cde93bccf0))
* **web:** MED-17 / corrections de la revue : découpage annuel en fin exclue, dédup des années ([fd0b4a9](https://github.com/MyElectricalData/myelectricaldata_new/commit/fd0b4a9550d867cb29f256f490f9aee87b4d665a))
* **web:** MED-17 / échapper le HTML des réponses de test de PDLDetails (XSS) ([1f12692](https://github.com/MyElectricalData/myelectricaldata_new/commit/1f12692489ae16301a89126c9b45e762eaf0de59)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)
* **web:** MED-17 / fin de période alignée sur MED-19 (fin incluse côté interface) ([dea32c9](https://github.com/MyElectricalData/myelectricaldata_new/commit/dea32c97eacd6fa4a2bc703c7d4543fa9713f239))
* **web:** MED-17 / J-1 enfin affiché, invalidation des requêtes et calendrier détaillé ([7e06098](https://github.com/MyElectricalData/myelectricaldata_new/commit/7e0609834e752742a9b83ffe930b87ccf3436bd2)), closes [#110](https://github.com/MyElectricalData/myelectricaldata_new/issues/110)

## [2.1.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.1.1...2.1.2) (2026-10-05)

### Bug Fixes

* **export:** MED-21 / corrections de la revue du coût et des tests ([84a9e7c](https://github.com/MyElectricalData/myelectricaldata_new/commit/84a9e7c66da91605db68114a870b17cdd3d66d8c))
* **export:** MED-21 / coût du panneau énergie au prix du jour ([134bcca](https://github.com/MyElectricalData/myelectricaldata_new/commit/134bccacc775f298070f0dd01e02a388ad132a4a))
* **export:** MED-21 / entity_id suggéré et préfixe de discovery personnalisé ([0ee8be8](https://github.com/MyElectricalData/myelectricaldata_new/commit/0ee8be833d7a21ddc883aded39572f162395574e))
* **export:** MED-21 / pas de coût pour zen flex servie en seasonal ([07b03fd](https://github.com/MyElectricalData/myelectricaldata_new/commit/07b03fd88f5669785715602f4c9f607177c92e88))
* **export:** MED-21 / tempo et ecowatt de l'exporteur mqtt générique ([1203ccc](https://github.com/MyElectricalData/myelectricaldata_new/commit/1203ccc522f36d735c9405d05fee7a6896ad9871))

## [2.1.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.1.0...2.1.1) (2026-10-05)

### Bug Fixes

* **api:** MED-19 / corrections de la revue (production plafonnée, cache des jours sans mesure) ([91617f6](https://github.com/MyElectricalData/myelectricaldata_new/commit/91617f62de493f5e69320c30ddd84abc93b11b8c))
* **api:** MED-19 / fin de période exclue et cache jour par jour de la puissance max ([4cd0b4d](https://github.com/MyElectricalData/myelectricaldata_new/commit/4cd0b4d7436317b63c510c21c07cf19da2f723b5))
* **web:** MED-19 / fin de période exclue envoyée à l'API ([e2ef631](https://github.com/MyElectricalData/myelectricaldata_new/commit/e2ef6313d689b9f5eccc85df6fb25ba705f048d9))

## [2.1.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.0.2...2.1.0) (2026-10-05)

### Features

* **export:** MED-10 / export home assistant compatible content-card-linky ([1eb9017](https://github.com/MyElectricalData/myelectricaldata_new/commit/1eb90173a14952c2225f8395feb8269a47739ef9))
* **export:** MED-10 / module tariff partagé pour la ventilation hp/hc ([cd20d27](https://github.com/MyElectricalData/myelectricaldata_new/commit/cd20d2714600d842c113daeabdfa34fa9dbadd18)), closes [#113](https://github.com/MyElectricalData/myelectricaldata_new/issues/113)

### Bug Fixes

* **export:** MED-10 / correctifs de revue de l'export hp/hc ([e86212f](https://github.com/MyElectricalData/myelectricaldata_new/commit/e86212f5fa549e9c5181e823467742424d99328d)), closes [#113](https://github.com/MyElectricalData/myelectricaldata_new/issues/113)
* **export:** MED-10 / export hp/hc vers home assistant et mqtt ([24beece](https://github.com/MyElectricalData/myelectricaldata_new/commit/24beecefa2b81dc0a699e5bc74118247c22954c6)), closes [#113](https://github.com/MyElectricalData/myelectricaldata_new/issues/113)
* **export:** MED-10 / pas des relevés au format Data Connect 2026 dans la ventilation hp/hc ([2ec9ba6](https://github.com/MyElectricalData/myelectricaldata_new/commit/2ec9ba6373a4be4fd40ab8f8087ffc594400c65b)), closes [#113](https://github.com/MyElectricalData/myelectricaldata_new/issues/113)
* **helm:** MED-14 / ENEDIS_API_MODE et ENEDIS_AUTHORIZE_VERSION transmis au backend ([f91cab6](https://github.com/MyElectricalData/myelectricaldata_new/commit/f91cab696cca787f39b7ab5d1253e53bc6426647))
* **scheduler:** MED-10 / typage du résultat de l'export home assistant ([f3ce8ad](https://github.com/MyElectricalData/myelectricaldata_new/commit/f3ce8ad3e4473f540215ff28a291bab26498c0dc))

## [2.0.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.0.1...2.0.2) (2026-10-04)

### Bug Fixes

* **api:** MED-12 / corrections de la revue de la compatibilité v5 ([842fd0d](https://github.com/MyElectricalData/myelectricaldata_new/commit/842fd0d43387da74ca1855c37d22612cfa396ce0))

## [2.0.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/2.0.0...2.0.1) (2026-10-04)

### Bug Fixes

* **api:** MED-12 / format v5 servi aux conteneurs locaux <= 1.22.0 ([5867fe6](https://github.com/MyElectricalData/myelectricaldata_new/commit/5867fe6e6a78af55bb3b3af49ab34771cd92484d))
* MED-14 / consentement Data Connect v2 sans code ([441880f](https://github.com/MyElectricalData/myelectricaldata_new/commit/441880f2d3fc82eb1376bc74d071276af6c2ca42))

## [2.0.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.22.0...2.0.0) (2026-10-04)

### ⚠ BREAKING CHANGES

* **web:** le front attend une passerelle au format Data Connect 2026 ; le cache persiste des navigateurs est vide au premier chargement.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
* **api:** le client local attend une passerelle au format Data Connect 2026 et rend ce format a son front ; il lit encore une passerelle v5 pendant la transition.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
* **api:** les routes /enedis/* de la passerelle rendent le format Data Connect 2026 ; les clients locaux en version anterieure ne savent plus les lire.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
* **api:** les methodes de mesure, contrat, adresse et client de EnedisAdapter rendent le format Data Connect 2026 au lieu du JSON v5 (meter_reading, customer.usage_points).

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>

### Features

* **api:** MED-14 / adapter Enedis sur les API Data Connect 2026 ([2eebb6f](https://github.com/MyElectricalData/myelectricaldata_new/commit/2eebb6f752a75111ba5f9d0cf80f04a9530d2757))
* **api:** MED-14 / compte de demo au format Data Connect 2026 ([1fdf227](https://github.com/MyElectricalData/myelectricaldata_new/commit/1fdf2277cb440a1b1827dc14a2691ce30c491a15))
* **api:** MED-14 / configuration Data Connect 2026 (ENEDIS_API_MODE, URL authorize) ([3170dee](https://github.com/MyElectricalData/myelectricaldata_new/commit/3170dee693cd5d45caf4753c3dfd92359a721f5e))
* **api:** MED-14 / mode client au format Data Connect 2026 ([c455cdb](https://github.com/MyElectricalData/myelectricaldata_new/commit/c455cdba3efcf7c163a7b3de25b2e777523f237a))
* **api:** MED-14 / parseur de contrat unique et callback autorisation_id ([b6d0c56](https://github.com/MyElectricalData/myelectricaldata_new/commit/b6d0c5654a0aabad17f1d30a84e588d1099d27ed))
* **api:** MED-14 / routers serveur au format Data Connect 2026 ([6416495](https://github.com/MyElectricalData/myelectricaldata_new/commit/6416495cf9269d89c2b3927093caa7e67a2811f6))
* **web:** MED-14 / couche d acces aux reponses Enedis Data Connect 2026 ([38d8fcf](https://github.com/MyElectricalData/myelectricaldata_new/commit/38d8fcfda1e77af0f682595ea117626e531278c1))
* **web:** MED-14 / front au format Enedis Data Connect 2026 ([b8ecd37](https://github.com/MyElectricalData/myelectricaldata_new/commit/b8ecd3751d36b6043199877976dde517f1acf919))

### Bug Fixes

* **api:** MED-14 / corrections de la revue Data Connect 2026 ([065d89d](https://github.com/MyElectricalData/myelectricaldata_new/commit/065d89db914940fadca9049b8330867a4707eb6d))
* **web:** MED-14 / corrections de la revue Data Connect 2026 ([18c4d71](https://github.com/MyElectricalData/myelectricaldata_new/commit/18c4d7168b812644f20024b19f3003adfef8bd41))

## [1.22.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.21.0...1.22.0) (2026-02-12)

### Features

* améliorer la gestion des offres en ajoutant la période de validité et en construisant un JSON détaillé des offres existantes ([db73162](https://github.com/MyElectricalData/myelectricaldata_new/commit/db73162170323992a6b681f768f02955e10e02b2))

## [1.21.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.20.0...1.21.0) (2026-02-11)

### Features

* add ValidityPeriodManager component with tests and utility functions ([f61dc23](https://github.com/MyElectricalData/myelectricaldata_new/commit/f61dc23c809e7e99885ee321cd02e27d490d5a46))
* ajouter la gestion des offres périmées dans le sélecteur d'offres et le composant PDLCard ([2b93057](https://github.com/MyElectricalData/myelectricaldata_new/commit/2b93057acaf79dd1a115dbeae4a87f0de89d1988))
* mettre à jour la version de l'API et améliorer la gestion des offres dans le client API ([35a67dc](https://github.com/MyElectricalData/myelectricaldata_new/commit/35a67dcaa2ef90c6218bb296f70cf8f956ff1cfe))

## [1.20.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.19.0...1.20.0) (2026-02-07)

### Features

* inclure le support des offres périmées dans le simulateur et l'affichage des sélecteurs ([ed0f2d3](https://github.com/MyElectricalData/myelectricaldata_new/commit/ed0f2d3b6d4ab34b1d19c6170318625166ec3dd6))

## [1.19.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.18.4...1.19.0) (2026-02-06)

### Features

* ajouter le support pour le tarif EJP dans le simulateur et améliorer l'affichage des offres ([802fb16](https://github.com/MyElectricalData/myelectricaldata_new/commit/802fb16389d58f1850de68d8cfccd1b788abce8c))

## [1.18.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.18.3...1.18.4) (2026-02-06)

### Bug Fixes

* supprimer la gestion des anciennes offres dans le simulateur ([b179546](https://github.com/MyElectricalData/myelectricaldata_new/commit/b179546921f6d25dcdf82cb471839deed839523b))

## [1.18.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.18.2...1.18.3) (2026-02-06)

### Refactoring

* améliorer la gestion des offres expirées dans le simulateur et réinitialiser les modifications dans AllOffers ([f4fcefc](https://github.com/MyElectricalData/myelectricaldata_new/commit/f4fcefccdc48dc0ad29b79e9f909871136a1eb46))

## [1.18.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.18.1...1.18.2) (2026-02-05)

### Refactoring

* supprimer l'offre UFC de la configuration des sidebars ([48c677e](https://github.com/MyElectricalData/myelectricaldata_new/commit/48c677e54106e10104ba13c150550859fe5bb44f))

## [1.18.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.18.0...1.18.1) (2026-02-05)

### Refactoring

* Simulator component: rename showOnlyRecent to showOldOffers and update related logic; enhance container runtime detection in scripts; remove UFC Que Choisir documentation; update README for offers; improve frontend and backend watch scripts for container compatibility. ([ebd8f7e](https://github.com/MyElectricalData/myelectricaldata_new/commit/ebd8f7e47128555fc961a6dea0a5f9de9b62adfd))

## [1.18.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.17.0...1.18.0) (2026-02-02)

### Features

* ajouter des champs pour la source de données et la date d'extraction dans le JSON des offres ([02aa60f](https://github.com/MyElectricalData/myelectricaldata_new/commit/02aa60fb0a97441dadba8d05a1cc54a20a7f2f85))

## [1.17.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.16.0...1.17.0) (2026-02-02)

### Features

* améliorer la gestion des plages de dates pour les profils dans le simulateur ([1922ec6](https://github.com/MyElectricalData/myelectricaldata_new/commit/1922ec62eb117e1f22cfb9bde427847bd182b370))

## [1.16.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.15.0...1.16.0) (2026-02-02)

### Features

* add valid_from date handling in contributions and offers ([473c812](https://github.com/MyElectricalData/myelectricaldata_new/commit/473c812adcc4cad47c941309c34c0533f8bded4f))

## [1.15.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.14.0...1.15.0) (2026-02-02)

### Features

* améliorer la logique de suppression des offres avec plusieurs méthodes de recherche ([4405e22](https://github.com/MyElectricalData/myelectricaldata_new/commit/4405e222147d65a447b04e7846a0d06e85c57c6b))

## [1.14.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.13.0...1.14.0) (2026-02-02)

### Features

* add AI mode for JSON import of offers ([5d1875c](https://github.com/MyElectricalData/myelectricaldata_new/commit/5d1875c63aae93e9298ab70e42080b86fe1ce358))

### Bug Fixes

* **contribute:** corriger les erreurs de build CI du mode IA ([0763519](https://github.com/MyElectricalData/myelectricaldata_new/commit/0763519dea06ff31cc9b973cfa429815c7aa909f))

## [1.13.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.12.0...1.13.0) (2026-02-01)

### Features

* ajouter une modale de confirmation pour éviter la perte de modifications non soumises ([1531d93](https://github.com/MyElectricalData/myelectricaldata_new/commit/1531d9390cd3c45153ee9c6074a2f7864df2fbc4))

## [1.12.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.11.0...1.12.0) (2026-02-01)

### Features

* ajouter un sélecteur de période avec intégration des préférences utilisateur dans le simulateur ([ffd725d](https://github.com/MyElectricalData/myelectricaldata_new/commit/ffd725d6fef89ea8d125cc3f19e9fc1bec0d10ba))

## [1.11.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.10.0...1.11.0) (2026-02-01)

### Features

* add SingleDatePicker component and integrate date management in contribution forms ([fd287f9](https://github.com/MyElectricalData/myelectricaldata_new/commit/fd287f977da294513ba285511c440462383b19a2))
* **web:** ameliorer le simulateur avec selecteur de periode et UX ([ebbd1f1](https://github.com/MyElectricalData/myelectricaldata_new/commit/ebbd1f14e3299c55637b88ed970d5b6297e9cc91))

### Bug Fixes

* correct typo in comments for existing secrets configuration ([57341bd](https://github.com/MyElectricalData/myelectricaldata_new/commit/57341bdfff1b3df97e8236ac55d4f1e98f78a363))
* **web:** retirer les imports Calendar inutilises qui cassent le build ([7176945](https://github.com/MyElectricalData/myelectricaldata_new/commit/71769459f402a882bfdf76b1fc222cb09fce8cd4))

## [1.10.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.9.1...1.10.0) (2026-01-29)

### Features

* Update various pages and components for improved functionality and user experience ([ea84072](https://github.com/MyElectricalData/myelectricaldata_new/commit/ea840720d0d0a7effd6f1c5de668a7167e5088f9))

## [1.9.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.9.0...1.9.1) (2026-01-28)

### Refactoring

* update button styles from gradient to primary and adjust export button widths across multiple components ([3756638](https://github.com/MyElectricalData/myelectricaldata_new/commit/375663880e2faad88a6687645cc4a8eb0217af90))

## [1.9.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.8.0...1.9.0) (2026-01-26)

### Features

* Add backend and frontend Helm chart templates with configuration ([b6d263a](https://github.com/MyElectricalData/myelectricaldata_new/commit/b6d263a9c544d41434e2653bb1ab03198e998ce0))
* add consumption euro page with detailed features and implementation ([2902470](https://github.com/MyElectricalData/myelectricaldata_new/commit/290247055268633bbfdf438c4c7399dad8be0ad8))
* Add new pricing calculators for various offers ([72e47ad](https://github.com/MyElectricalData/myelectricaldata_new/commit/72e47ad284218550f18c29c37ed997d2dc12831a))
* mettre à jour le package valkey à la version 0.13.0 ([2bcfe80](https://github.com/MyElectricalData/myelectricaldata_new/commit/2bcfe80e4a641680a9665857c361028360bdcb65))
* mise à jour de la version du chart et ajout de la variable d'environnement SERVER_MODE pour le déploiement ([829025e](https://github.com/MyElectricalData/myelectricaldata_new/commit/829025e4ea32fbc3544e8e852747672d199b8abb))
* mise à jour des configurations mypy et ESLint, amélioration de la gestion des erreurs de token et refactorisation des appels d'API ([431145e](https://github.com/MyElectricalData/myelectricaldata_new/commit/431145e5e05362228ce747df8f214a1bcfc0262c))
* mise à jour des fichiers de configuration et des instructions Docker pour le mode client ([9dd2bc7](https://github.com/MyElectricalData/myelectricaldata_new/commit/9dd2bc7f39846affc20e6b8895d08403a90d4c16))
* refactor global environment declaration for runtime configuration in vite-env.d.ts ([2cb1870](https://github.com/MyElectricalData/myelectricaldata_new/commit/2cb1870b39d40078ef347aa49645d69c5fe00657))
* **web:** support runtime VITE_SERVER_MODE via env.js ([811ec6b](https://github.com/MyElectricalData/myelectricaldata_new/commit/811ec6b6537a5bc33a354b6bb076ca87797d52d1))

## [1.9.0-dev.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.8.0...1.9.0-dev.1) (2026-01-26)

### Features

* Add backend and frontend Helm chart templates with configuration ([b6d263a](https://github.com/MyElectricalData/myelectricaldata_new/commit/b6d263a9c544d41434e2653bb1ab03198e998ce0))
* add consumption euro page with detailed features and implementation ([2902470](https://github.com/MyElectricalData/myelectricaldata_new/commit/290247055268633bbfdf438c4c7399dad8be0ad8))
* Add new pricing calculators for various offers ([72e47ad](https://github.com/MyElectricalData/myelectricaldata_new/commit/72e47ad284218550f18c29c37ed997d2dc12831a))
* mettre à jour le package valkey à la version 0.13.0 ([2bcfe80](https://github.com/MyElectricalData/myelectricaldata_new/commit/2bcfe80e4a641680a9665857c361028360bdcb65))
* mise à jour des configurations mypy et ESLint, amélioration de la gestion des erreurs de token et refactorisation des appels d'API ([431145e](https://github.com/MyElectricalData/myelectricaldata_new/commit/431145e5e05362228ce747df8f214a1bcfc0262c))
* mise à jour des fichiers de configuration et des instructions Docker pour le mode client ([9dd2bc7](https://github.com/MyElectricalData/myelectricaldata_new/commit/9dd2bc7f39846affc20e6b8895d08403a90d4c16))

## [1.8.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.7.0...1.8.0) (2026-01-11)

### Features

* **simulator:** amelioration export PDF et offre de reference ([b872ed0](https://github.com/MyElectricalData/myelectricaldata_new/commit/b872ed02ce0dce0997ad7694110b430b411b02a0))

### Bug Fixes

* add missing useAllPdls hook ([85e31d6](https://github.com/MyElectricalData/myelectricaldata_new/commit/85e31d6f62b045224776c0a9cc928817ecd88c33))

## [1.8.0-dev.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.7.0...1.8.0-dev.1) (2026-01-10)

### Features

* **simulator:** amelioration export PDF et offre de reference ([b872ed0](https://github.com/MyElectricalData/myelectricaldata_new/commit/b872ed02ce0dce0997ad7694110b430b411b02a0))

### Bug Fixes

* add missing useAllPdls hook ([85e31d6](https://github.com/MyElectricalData/myelectricaldata_new/commit/85e31d6f62b045224776c0a9cc928817ecd88c33))

## [1.7.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.6.0...1.7.0) (2026-01-02)

### Features

* **simulator:** highlight current offer and calculate gap relative to it ([4fc8569](https://github.com/MyElectricalData/myelectricaldata_new/commit/4fc856913e0a7fb470bdea47291b305e36fea617))

## [1.7.0-dev.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.6.0...1.7.0-dev.1) (2026-01-02)

### Features

* **simulator:** highlight current offer and calculate gap relative to it ([4fc8569](https://github.com/MyElectricalData/myelectricaldata_new/commit/4fc856913e0a7fb470bdea47291b305e36fea617))

## [1.6.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.5.0...1.6.0) (2025-12-22)

### Features

* **roles:** add persistent default roles and CRUD operations ([9c56c38](https://github.com/MyElectricalData/myelectricaldata_new/commit/9c56c386701450451e4af7a353ffc7477511ac9e))
* **ui:** display frontend and backend versions in admin menu ([350971d](https://github.com/MyElectricalData/myelectricaldata_new/commit/350971d06ecff945a281ad1c53078ae25357ff6b))
* **web:** unify notification system with custom Zustand toast ([71825f0](https://github.com/MyElectricalData/myelectricaldata_new/commit/71825f044400304767046d41382a73895e8e2ac3))

### Bug Fixes

* **api:** add type annotation to fix mypy error in version.py ([c09d769](https://github.com/MyElectricalData/myelectricaldata_new/commit/c09d7699e34d8a391d09e6ae222d5f1dbb15b01e))

## [1.6.0-dev.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.6.0-dev.1...1.6.0-dev.2) (2025-12-22)

### Features

* **ui:** display frontend and backend versions in admin menu ([350971d](https://github.com/MyElectricalData/myelectricaldata_new/commit/350971d06ecff945a281ad1c53078ae25357ff6b))

### Bug Fixes

* **api:** add type annotation to fix mypy error in version.py ([c09d769](https://github.com/MyElectricalData/myelectricaldata_new/commit/c09d7699e34d8a391d09e6ae222d5f1dbb15b01e))

## [1.6.0-dev.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.5.0...1.6.0-dev.1) (2025-12-21)

### Features

* **roles:** add persistent default roles and CRUD operations ([9c56c38](https://github.com/MyElectricalData/myelectricaldata_new/commit/9c56c386701450451e4af7a353ffc7477511ac9e))
* **web:** unify notification system with custom Zustand toast ([71825f0](https://github.com/MyElectricalData/myelectricaldata_new/commit/71825f044400304767046d41382a73895e8e2ac3))

## [1.5.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.4.1...1.5.0) (2025-12-21)

### Features

* **helm:** add Slack notification configuration ([e1570ad](https://github.com/MyElectricalData/myelectricaldata_new/commit/e1570ad296c8472a492fa1fc389948ddb306bde7))

### Bug Fixes

* **api:** disable redirect_slashes to fix Vite proxy routing ([7fbb6e0](https://github.com/MyElectricalData/myelectricaldata_new/commit/7fbb6e07812af81d3874385c0b03f60b69431df3))
* **auth:** preserve query params in OAuth callback redirect ([c0b51c0](https://github.com/MyElectricalData/myelectricaldata_new/commit/c0b51c02a6e083c141afde7fad00e3f72d899fb5))

## [1.5.0-dev.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.4.1...1.5.0-dev.1) (2025-12-21)

### Features

* **helm:** add Slack notification configuration ([e1570ad](https://github.com/MyElectricalData/myelectricaldata_new/commit/e1570ad296c8472a492fa1fc389948ddb306bde7))

### Bug Fixes

* **api:** disable redirect_slashes to fix Vite proxy routing ([7fbb6e0](https://github.com/MyElectricalData/myelectricaldata_new/commit/7fbb6e07812af81d3874385c0b03f60b69431df3))
* **auth:** preserve query params in OAuth callback redirect ([c0b51c0](https://github.com/MyElectricalData/myelectricaldata_new/commit/c0b51c02a6e083c141afde7fad00e3f72d899fb5))

## [1.4.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.4.0...1.4.1) (2025-12-21)

### Bug Fixes

* address Copilot code review feedback ([57f4da5](https://github.com/MyElectricalData/myelectricaldata_new/commit/57f4da598a23030b236fe9b0e18fcfd57031c183))
* **auth:** resolve login bootloop after httpOnly cookie migration ([eb6eff7](https://github.com/MyElectricalData/myelectricaldata_new/commit/eb6eff72c431bea97fcca0fa6a443023b1de44b5))
* normalize API base URL to prevent double slashes ([1edeb1d](https://github.com/MyElectricalData/myelectricaldata_new/commit/1edeb1d0ddac287242348d542c16dc7c50f7e954))

## [1.4.1-dev.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.4.1-dev.2...1.4.1-dev.3) (2025-12-21)

### Bug Fixes

* normalize API base URL to prevent double slashes ([1edeb1d](https://github.com/MyElectricalData/myelectricaldata_new/commit/1edeb1d0ddac287242348d542c16dc7c50f7e954))

## [1.4.1-dev.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.4.1-dev.1...1.4.1-dev.2) (2025-12-21)

### Bug Fixes

* address Copilot code review feedback ([57f4da5](https://github.com/MyElectricalData/myelectricaldata_new/commit/57f4da598a23030b236fe9b0e18fcfd57031c183))

## [1.4.1-dev.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.4.0...1.4.1-dev.1) (2025-12-21)

### Bug Fixes

* **auth:** resolve login bootloop after httpOnly cookie migration ([eb6eff7](https://github.com/MyElectricalData/myelectricaldata_new/commit/eb6eff72c431bea97fcca0fa6a443023b1de44b5))

## [1.4.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.3.0...1.4.0) (2025-12-20)

### Features

* add admin data sharing for PDL debugging ([cfb32b8](https://github.com/MyElectricalData/myelectricaldata_new/commit/cfb32b83ddb435c9c792aec031ead2ad2ae054ab))

### Bug Fixes

* address Copilot review suggestions ([f78115a](https://github.com/MyElectricalData/myelectricaldata_new/commit/f78115a8dbed44f5a03fd410f8be5da01b2554db))
* **api:** correct type annotation for cached_data in admin router ([9b383f1](https://github.com/MyElectricalData/myelectricaldata_new/commit/9b383f13dade4ea6332254165e075837c17fd26b))

## [1.4.0-dev.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.4.0-dev.1...1.4.0-dev.2) (2025-12-20)

### Bug Fixes

* address Copilot review suggestions ([f78115a](https://github.com/MyElectricalData/myelectricaldata_new/commit/f78115a8dbed44f5a03fd410f8be5da01b2554db))

## [1.4.0-dev.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.3.0...1.4.0-dev.1) (2025-12-20)

### Features

* add admin data sharing for PDL debugging ([cfb32b8](https://github.com/MyElectricalData/myelectricaldata_new/commit/cfb32b83ddb435c9c792aec031ead2ad2ae054ab))

### Bug Fixes

* **api:** correct type annotation for cached_data in admin router ([9b383f1](https://github.com/MyElectricalData/myelectricaldata_new/commit/9b383f13dade4ea6332254165e075837c17fd26b))

## [1.3.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.2.0...1.3.0) (2025-12-20)

### Features

* **api:** add Slack notifications for new contributions ([4a87243](https://github.com/MyElectricalData/myelectricaldata_new/commit/4a872435d5c019122ed32d9df031583af17d7300))
* **simulator:** add PDF export per offer and calculation explanations ([bdfa4aa](https://github.com/MyElectricalData/myelectricaldata_new/commit/bdfa4aa5ba3a2400af4fc083b4cc38b74c0032dc))
* **workflow:** update sync process to trigger on successful Release workflow ([a2d039b](https://github.com/MyElectricalData/myelectricaldata_new/commit/a2d039b3d552655959c0b7a0ff68a4ad92779b26))

### Bug Fixes

* **api:** fix type annotations in SlackService ([bb055e9](https://github.com/MyElectricalData/myelectricaldata_new/commit/bb055e9296a3426c68a0bbd2dbff0e4383209141))
* **ci:** move sync-develop into Release workflow ([74e3240](https://github.com/MyElectricalData/myelectricaldata_new/commit/74e3240fdd84e4cb5b4bc10894396784408c1800))
* **web:** resolve race condition in OfferSelector initial load ([d1fe1db](https://github.com/MyElectricalData/myelectricaldata_new/commit/d1fe1db96fcd460589f4459706bee0c28c042370))

### Refactoring

* **web:** consolidate info blocks in Simulator page ([1c4d5d5](https://github.com/MyElectricalData/myelectricaldata_new/commit/1c4d5d59e5750ce1279300274811c5f664e93ac0))

## [1.3.0-dev.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.3.0-dev.1...1.3.0-dev.2) (2025-12-20)

### Bug Fixes

* **ci:** move sync-develop into Release workflow ([74e3240](https://github.com/MyElectricalData/myelectricaldata_new/commit/74e3240fdd84e4cb5b4bc10894396784408c1800))
* **web:** resolve race condition in OfferSelector initial load ([d1fe1db](https://github.com/MyElectricalData/myelectricaldata_new/commit/d1fe1db96fcd460589f4459706bee0c28c042370))

## [1.3.0-dev.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.2.0...1.3.0-dev.1) (2025-12-20)

### Features

* **api:** add Slack notifications for new contributions ([4a87243](https://github.com/MyElectricalData/myelectricaldata_new/commit/4a872435d5c019122ed32d9df031583af17d7300))
* **simulator:** add PDF export per offer and calculation explanations ([bdfa4aa](https://github.com/MyElectricalData/myelectricaldata_new/commit/bdfa4aa5ba3a2400af4fc083b4cc38b74c0032dc))
* **workflow:** update sync process to trigger on successful Release workflow ([a2d039b](https://github.com/MyElectricalData/myelectricaldata_new/commit/a2d039b3d552655959c0b7a0ff68a4ad92779b26))

### Bug Fixes

* **api:** fix type annotations in SlackService ([bb055e9](https://github.com/MyElectricalData/myelectricaldata_new/commit/bb055e9296a3426c68a0bbd2dbff0e4383209141))

### Refactoring

* **web:** consolidate info blocks in Simulator page ([1c4d5d5](https://github.com/MyElectricalData/myelectricaldata_new/commit/1c4d5d59e5750ce1279300274811c5f664e93ac0))

## [1.2.1-dev.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.2.0...1.2.1-dev.1) (2025-12-20)

### Features

* **api:** add Slack notifications for new contributions ([4a87243](https://github.com/MyElectricalData/myelectricaldata_new/commit/4a872435d5c019122ed32d9df031583af17d7300))
* **simulator:** add PDF export per offer and calculation explanations ([bdfa4aa](https://github.com/MyElectricalData/myelectricaldata_new/commit/bdfa4aa5ba3a2400af4fc083b4cc38b74c0032dc))
* **workflow:** update sync process to trigger on successful Release workflow ([a2d039b](https://github.com/MyElectricalData/myelectricaldata_new/commit/a2d039b3d552655959c0b7a0ff68a4ad92779b26))

### Bug Fixes

* **api:** fix type annotations in SlackService ([bb055e9](https://github.com/MyElectricalData/myelectricaldata_new/commit/bb055e9296a3426c68a0bbd2dbff0e4383209141))

### Refactoring

* **web:** consolidate info blocks in Simulator page ([1c4d5d5](https://github.com/MyElectricalData/myelectricaldata_new/commit/1c4d5d59e5750ce1279300274811c5f664e93ac0))

## [1.2.0](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.1.0...1.2.0) (2025-12-20)

### Features

* **ci:** add pre-commit hooks for linting ([c1614a9](https://github.com/MyElectricalData/myelectricaldata_new/commit/c1614a9e813a62328ed20eea777ea47b62843f45))
* **ci:** separate CI/CD pipelines for apps and Helm chart ([6480760](https://github.com/MyElectricalData/myelectricaldata_new/commit/64807609ad5f7dc2c8c14701e569d67e6fe6573d))
* **helm:** migrate from Redis to Valkey ([5dd2ada](https://github.com/MyElectricalData/myelectricaldata_new/commit/5dd2adae748dd4a7e5fa6d2185162c7734823704))
* **web:** add JSON download button for API credentials ([ed5bc85](https://github.com/MyElectricalData/myelectricaldata_new/commit/ed5bc85d70b080793dd3c9ea0a09f8eed9765a3d))
* **web:** mask client_secret and update warning message ([8824238](https://github.com/MyElectricalData/myelectricaldata_new/commit/8824238120167c9fd5ec17cc9a423e70f3e8f652))

### Bug Fixes

* **api:** remove unused imports ([6da4bf0](https://github.com/MyElectricalData/myelectricaldata_new/commit/6da4bf0955de2b360fea0cb3f660b74cf25c0df0))
* **api:** resolve all 204 mypy type errors ([3e45d5b](https://github.com/MyElectricalData/myelectricaldata_new/commit/3e45d5b8e38c663216ddcc69dacad6035a7f1d20))
* **api:** resolve all ruff linting errors ([d3366b3](https://github.com/MyElectricalData/myelectricaldata_new/commit/d3366b38bf1ece18179c9ad1c8ccdfa9899abde6))
* **ci:** add extra_plugins for semantic-release action ([5a1561f](https://github.com/MyElectricalData/myelectricaldata_new/commit/5a1561f2e7fc4e2b1e576fd3163a44cccb716ba4))
* **ci:** add mypy to dependency-groups for CI type checking ([717f99d](https://github.com/MyElectricalData/myelectricaldata_new/commit/717f99d1aaf1634780d5c8d80b1c8cbefcec9984))
* **ci:** disable ARM64 build by default to speed up CI ([3b3e6cb](https://github.com/MyElectricalData/myelectricaldata_new/commit/3b3e6cbc327074f432614651ea1220c0655a54b1))
* **ci:** remove 'v' prefix from helm tags ([8f2557e](https://github.com/MyElectricalData/myelectricaldata_new/commit/8f2557e4d2816f668e4c24211d61e2d9ca73e73c))
* **ci:** trigger release only on apps changes ([dfd98af](https://github.com/MyElectricalData/myelectricaldata_new/commit/dfd98afaba9f3602e7827b84a52b392003852f7b))
* **ci:** use config swap instead of extends for helm release ([9eee893](https://github.com/MyElectricalData/myelectricaldata_new/commit/9eee893fce951e853915f204810f045796a46467))
* **ci:** use helm/vX.X.X tags without GitHub releases ([9ab83ed](https://github.com/MyElectricalData/myelectricaldata_new/commit/9ab83eda8a0da3dcfd0d12a6af94b51f9ddab510))
* **ci:** use semantic-release action for proper GitHub outputs ([4c5ead6](https://github.com/MyElectricalData/myelectricaldata_new/commit/4c5ead6f34f38f9ade6530a6e6d05e420c31b70d))
* **helm:** correct postgres/valkey condition and configmap references ([61087da](https://github.com/MyElectricalData/myelectricaldata_new/commit/61087daf59425a7fe0d7ef7f928c6dc98cadc5b7))
* **valkey:** update existingSecretKey to existingSecretPasswordKey in values.yaml and helpers.tpl ([9597eb4](https://github.com/MyElectricalData/myelectricaldata_new/commit/9597eb4e65947f6a18e6bdeb95f85b78126204cd))
* **web:** add defensive type checks for offpeak_hours parsing ([a82441f](https://github.com/MyElectricalData/myelectricaldata_new/commit/a82441f5b5374bef197302cf16df4bbd3485f74d))
* **web:** handle nested arrays in offpeak_hours parsing ([609661b](https://github.com/MyElectricalData/myelectricaldata_new/commit/609661bdcd45913e37224b238264181a68594caf))
* **web:** make login button full width on signup success ([07786f8](https://github.com/MyElectricalData/myelectricaldata_new/commit/07786f87493d7a508558fe529621f37cf45cdb5b))
* **web:** sync OfferSelector state on page navigation ([2ec0cf1](https://github.com/MyElectricalData/myelectricaldata_new/commit/2ec0cf13ec462efa2e57a75d9f871a87f9d13ff0))

## [1.2.0-dev.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.2.0-dev.2...1.2.0-dev.3) (2025-12-20)

### Bug Fixes

* **ci:** disable ARM64 build by default to speed up CI ([3b3e6cb](https://github.com/MyElectricalData/myelectricaldata_new/commit/3b3e6cbc327074f432614651ea1220c0655a54b1))
* **web:** add defensive type checks for offpeak_hours parsing ([a82441f](https://github.com/MyElectricalData/myelectricaldata_new/commit/a82441f5b5374bef197302cf16df4bbd3485f74d))

## [1.2.0-dev.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.2.0-dev.1...1.2.0-dev.2) (2025-12-19)

### Features

* **web:** mask client_secret and update warning message ([8824238](https://github.com/MyElectricalData/myelectricaldata_new/commit/8824238120167c9fd5ec17cc9a423e70f3e8f652))

## [1.2.0-dev.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.1.0...1.2.0-dev.1) (2025-12-19)

### Features

* **ci:** add pre-commit hooks for linting ([c1614a9](https://github.com/MyElectricalData/myelectricaldata_new/commit/c1614a9e813a62328ed20eea777ea47b62843f45))
* **ci:** separate CI/CD pipelines for apps and Helm chart ([6480760](https://github.com/MyElectricalData/myelectricaldata_new/commit/64807609ad5f7dc2c8c14701e569d67e6fe6573d))
* **helm:** migrate from Redis to Valkey ([5dd2ada](https://github.com/MyElectricalData/myelectricaldata_new/commit/5dd2adae748dd4a7e5fa6d2185162c7734823704))
* **web:** add JSON download button for API credentials ([ed5bc85](https://github.com/MyElectricalData/myelectricaldata_new/commit/ed5bc85d70b080793dd3c9ea0a09f8eed9765a3d))

### Bug Fixes

* **api:** remove unused imports ([6da4bf0](https://github.com/MyElectricalData/myelectricaldata_new/commit/6da4bf0955de2b360fea0cb3f660b74cf25c0df0))
* **api:** resolve all 204 mypy type errors ([3e45d5b](https://github.com/MyElectricalData/myelectricaldata_new/commit/3e45d5b8e38c663216ddcc69dacad6035a7f1d20))
* **api:** resolve all ruff linting errors ([d3366b3](https://github.com/MyElectricalData/myelectricaldata_new/commit/d3366b38bf1ece18179c9ad1c8ccdfa9899abde6))
* **ci:** add extra_plugins for semantic-release action ([5a1561f](https://github.com/MyElectricalData/myelectricaldata_new/commit/5a1561f2e7fc4e2b1e576fd3163a44cccb716ba4))
* **ci:** add mypy to dependency-groups for CI type checking ([717f99d](https://github.com/MyElectricalData/myelectricaldata_new/commit/717f99d1aaf1634780d5c8d80b1c8cbefcec9984))
* **ci:** remove 'v' prefix from helm tags ([8f2557e](https://github.com/MyElectricalData/myelectricaldata_new/commit/8f2557e4d2816f668e4c24211d61e2d9ca73e73c))
* **ci:** trigger release only on apps changes ([dfd98af](https://github.com/MyElectricalData/myelectricaldata_new/commit/dfd98afaba9f3602e7827b84a52b392003852f7b))
* **ci:** use config swap instead of extends for helm release ([9eee893](https://github.com/MyElectricalData/myelectricaldata_new/commit/9eee893fce951e853915f204810f045796a46467))
* **ci:** use helm/vX.X.X tags without GitHub releases ([9ab83ed](https://github.com/MyElectricalData/myelectricaldata_new/commit/9ab83eda8a0da3dcfd0d12a6af94b51f9ddab510))
* **ci:** use semantic-release action for proper GitHub outputs ([4c5ead6](https://github.com/MyElectricalData/myelectricaldata_new/commit/4c5ead6f34f38f9ade6530a6e6d05e420c31b70d))
* **helm:** correct postgres/valkey condition and configmap references ([61087da](https://github.com/MyElectricalData/myelectricaldata_new/commit/61087daf59425a7fe0d7ef7f928c6dc98cadc5b7))
* **valkey:** update existingSecretKey to existingSecretPasswordKey in values.yaml and helpers.tpl ([9597eb4](https://github.com/MyElectricalData/myelectricaldata_new/commit/9597eb4e65947f6a18e6bdeb95f85b78126204cd))
* **web:** handle nested arrays in offpeak_hours parsing ([609661b](https://github.com/MyElectricalData/myelectricaldata_new/commit/609661bdcd45913e37224b238264181a68594caf))
* **web:** make login button full width on signup success ([07786f8](https://github.com/MyElectricalData/myelectricaldata_new/commit/07786f87493d7a508558fe529621f37cf45cdb5b))
* **web:** sync OfferSelector state on page navigation ([2ec0cf1](https://github.com/MyElectricalData/myelectricaldata_new/commit/2ec0cf13ec462efa2e57a75d9f871a87f9d13ff0))

## [1.1.0-dev.7](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.1.0-dev.6...1.1.0-dev.7) (2025-12-19)

### Bug Fixes

* **web:** sync OfferSelector state on page navigation ([2ec0cf1](https://github.com/MyElectricalData/myelectricaldata_new/commit/2ec0cf13ec462efa2e57a75d9f871a87f9d13ff0))

## [1.1.0-dev.6](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.1.0-dev.5...1.1.0-dev.6) (2025-12-18)

### Bug Fixes

* **ci:** remove 'v' prefix from helm tags ([8f2557e](https://github.com/MyElectricalData/myelectricaldata_new/commit/8f2557e4d2816f668e4c24211d61e2d9ca73e73c))
* **ci:** trigger release only on apps changes ([dfd98af](https://github.com/MyElectricalData/myelectricaldata_new/commit/dfd98afaba9f3602e7827b84a52b392003852f7b))
* **ci:** use config swap instead of extends for helm release ([9eee893](https://github.com/MyElectricalData/myelectricaldata_new/commit/9eee893fce951e853915f204810f045796a46467))
* **ci:** use helm/vX.X.X tags without GitHub releases ([9ab83ed](https://github.com/MyElectricalData/myelectricaldata_new/commit/9ab83eda8a0da3dcfd0d12a6af94b51f9ddab510))
* **valkey:** update existingSecretKey to existingSecretPasswordKey in values.yaml and helpers.tpl ([9597eb4](https://github.com/MyElectricalData/myelectricaldata_new/commit/9597eb4e65947f6a18e6bdeb95f85b78126204cd))
* **web:** handle nested arrays in offpeak_hours parsing ([609661b](https://github.com/MyElectricalData/myelectricaldata_new/commit/609661bdcd45913e37224b238264181a68594caf))

## [1.1.0-dev.5](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.1.0-dev.4...1.1.0-dev.5) (2025-12-18)

### Features

* **ci:** separate CI/CD pipelines for apps and Helm chart ([6480760](https://github.com/MyElectricalData/myelectricaldata_new/commit/64807609ad5f7dc2c8c14701e569d67e6fe6573d))

## [1.1.0-dev.4](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.1.0-dev.3...1.1.0-dev.4) (2025-12-18)

### Features

* **helm:** migrate from Redis to Valkey ([5dd2ada](https://github.com/MyElectricalData/myelectricaldata_new/commit/5dd2adae748dd4a7e5fa6d2185162c7734823704))

## [1.1.0-dev.3](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.1.0-dev.2...1.1.0-dev.3) (2025-12-18)

### Bug Fixes

* **helm:** correct postgres/valkey condition and configmap references ([61087da](https://github.com/MyElectricalData/myelectricaldata_new/commit/61087daf59425a7fe0d7ef7f928c6dc98cadc5b7))

## [1.1.0-dev.2](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.1.0-dev.1...1.1.0-dev.2) (2025-12-14)

### Bug Fixes

* **ci:** add extra_plugins for semantic-release action ([5a1561f](https://github.com/MyElectricalData/myelectricaldata_new/commit/5a1561f2e7fc4e2b1e576fd3163a44cccb716ba4))
* **ci:** use semantic-release action for proper GitHub outputs ([4c5ead6](https://github.com/MyElectricalData/myelectricaldata_new/commit/4c5ead6f34f38f9ade6530a6e6d05e420c31b70d))

## [1.1.0-dev.1](https://github.com/MyElectricalData/myelectricaldata_new/compare/1.0.0...1.1.0-dev.1) (2025-12-14)

### Features

* **ci:** add build validation before semantic-release ([f261fe7](https://github.com/MyElectricalData/myelectricaldata_new/commit/f261fe7faee82629eeb519ea6314fdab8fe322df))
* **ci:** add pre-commit hooks for linting ([c1614a9](https://github.com/MyElectricalData/myelectricaldata_new/commit/c1614a9e813a62328ed20eea777ea47b62843f45))

### Bug Fixes

* **api:** remove unused imports ([6da4bf0](https://github.com/MyElectricalData/myelectricaldata_new/commit/6da4bf0955de2b360fea0cb3f660b74cf25c0df0))
* **api:** resolve all 204 mypy type errors ([3e45d5b](https://github.com/MyElectricalData/myelectricaldata_new/commit/3e45d5b8e38c663216ddcc69dacad6035a7f1d20))
* **api:** resolve all ruff linting errors ([d3366b3](https://github.com/MyElectricalData/myelectricaldata_new/commit/d3366b38bf1ece18179c9ad1c8ccdfa9899abde6))
* **ci:** add mypy to dependency-groups for CI type checking ([717f99d](https://github.com/MyElectricalData/myelectricaldata_new/commit/717f99d1aaf1634780d5c8d80b1c8cbefcec9984))

## 1.0.0 (2025-12-13)

### Features

* add /copilot slash command for automatic Copilot review fixes ([#70](https://github.com/MyElectricalData/myelectricaldata_new/issues/70)) ([26446cd](https://github.com/MyElectricalData/myelectricaldata_new/commit/26446cde5ee649d3cc3b049242d6a81f8a45ba44))
* Add API documentation page with Swagger UI integration and custom theming ([42c57b3](https://github.com/MyElectricalData/myelectricaldata_new/commit/42c57b33fbe9e3ba5387c68d62b051ada4ec52d5))
* Add comprehensive design guidelines for Dark Mode and Responsive Design ([65e733d](https://github.com/MyElectricalData/myelectricaldata_new/commit/65e733d6911f4db499e498098e49000212a34425))
* Add comprehensive documentation for landing page, admin panel, authentication, database setup, development mode, Docker configuration, and data comparison script ([d971f43](https://github.com/MyElectricalData/myelectricaldata_new/commit/d971f43421d44dddcbf5c2c9a10d56cb7da18552))
* Add comprehensive documentation for various application pages including admin, API, consumption, contribute, dashboard, ecoWatt, FAQ, production, settings, signup, simulator, and tempo ([0e0eed4](https://github.com/MyElectricalData/myelectricaldata_new/commit/0e0eed4042f2198c9498654d4e4a4b97deb8c468))
* Add custom logger utility with debug mode support ([94e43f4](https://github.com/MyElectricalData/myelectricaldata_new/commit/94e43f4d3c2ec924d78fa101a10c63b57ecc0182))
* add date utilities and demo data generation ([446cfc0](https://github.com/MyElectricalData/myelectricaldata_new/commit/446cfc020e3af2bcf758a1ecf041768f6681ad0f))
* add demo mode restrictions and UI improvements for settings and simulator ([fcc1ecf](https://github.com/MyElectricalData/myelectricaldata_new/commit/fcc1ecfacde9a19611a7870874b8cdf70c7a0a26))
* add Docusaurus documentation site and UX improvements ([587baf3](https://github.com/MyElectricalData/myelectricaldata_new/commit/587baf3b24fe44b67703fa1797a9da64b9f075c5))
* Add EcoWatt page for real-time electricity network monitoring and statistics ([eb641a4](https://github.com/MyElectricalData/myelectricaldata_new/commit/eb641a493f3d37db6c82c2b9e3aa64b3901c57fb))
* Add integration documentation for Home Assistant, Jeedom, MQTT, and VictoriaMetrics ([84c6844](https://github.com/MyElectricalData/myelectricaldata_new/commit/84c6844658e9c6a41d8f90c367f09170bacbf8d1))
* add new animated landing page (v2) with enhanced visuals and interactivity ([b7d66fd](https://github.com/MyElectricalData/myelectricaldata_new/commit/b7d66fd7101868ea8f4ceb7314b50f8651d526ad))
* Add offer_url to energy offers and update scrapers ([049472c](https://github.com/MyElectricalData/myelectricaldata_new/commit/049472ca7cbbe23ec17d5345041d2b38ab6f3bcf))
* Add Onboarding Tour component for guided user experience ([a29c1f0](https://github.com/MyElectricalData/myelectricaldata_new/commit/a29c1f02b54bb4c7907339fbc1f7a1f9deb85035))
* Add padding to various pages and enhance headers with icons for better UI consistency ([133bbd5](https://github.com/MyElectricalData/myelectricaldata_new/commit/133bbd5cd577f5a2b9082dfbbfb210dda0c57116))
* Add RTE Tempo API integration with caching and frontend components ([974f801](https://github.com/MyElectricalData/myelectricaldata_new/commit/974f801461a679e132bfe3b3bd3ea39f8aa762a1))
* Add testing rules documentation and coverage objectives ([d43ea7e](https://github.com/MyElectricalData/myelectricaldata_new/commit/d43ea7e6837818586d156c3bb9bfc2cba280ba01))
* add unified PDL selector header to Dashboard, Tempo, Ecowatt, and Contribute pages ([39041db](https://github.com/MyElectricalData/myelectricaldata_new/commit/39041dbd98d510f9ad97692753000f70f965bea4))
* **admin-offers:** détection dynamique des scrapers disponibles ([d561b40](https://github.com/MyElectricalData/myelectricaldata_new/commit/d561b409185f1a9a7eeaff0eee995e7ebbedefd1))
* **Admin:** ajouter des fonctionnalités de gestion des utilisateurs, y compris la création, la suppression, la réinitialisation de mot de passe et l'affichage des statistiques des utilisateurs ([be5f4c6](https://github.com/MyElectricalData/myelectricaldata_new/commit/be5f4c62073e4a5570ffab0adee20029df0bdd1f))
* **AdminOffers:** mettre à jour les offres d'ALPIQ avec de nouvelles descriptions ([199d90f](https://github.com/MyElectricalData/myelectricaldata_new/commit/199d90fe1df11c533e2248932f835ae4e1234cf0))
* Ajouter API endpoints et migrations pour le système de fournisseurs d'énergie ([423b956](https://github.com/MyElectricalData/myelectricaldata_new/commit/423b9564dc8a634ab08d32a1b5e7ec7b64d305e2))
* Ajouter des sections sur les filtres et le tri dans le guide de design pour améliorer l'expérience utilisateur ([04ee4e0](https://github.com/MyElectricalData/myelectricaldata_new/commit/04ee4e0d97c6f094b6ace5698fd8d78694dc71b5))
* ajouter init containers pour gérer l'ordre de démarrage ([84c2a37](https://github.com/MyElectricalData/myelectricaldata_new/commit/84c2a3731e49884dc0bbc2355b67d5a48ae35e78))
* ajouter injection runtime des variables d'env frontend et config Enedis ([56818e0](https://github.com/MyElectricalData/myelectricaldata_new/commit/56818e03cd5f78fd723939933836e250dfeeea9e))
* Ajouter la fonctionnalité de liaison entre PDL de consommation et PDL de production pour des graphiques combinés ([b2e5794](https://github.com/MyElectricalData/myelectricaldata_new/commit/b2e5794a6becbade46284077ab76041fcce168ab))
* Ajouter la gestion des plages horaires creuses avec options d'incrémentation et de décrémentation ([c6c7ae0](https://github.com/MyElectricalData/myelectricaldata_new/commit/c6c7ae0c78e285bd5343eae06f3e765f3df8e270))
* ajouter la gestion des secrets et des configurations d'application dans Helm ([11ac8f4](https://github.com/MyElectricalData/myelectricaldata_new/commit/11ac8f4513e44e4833df502b2885c8d8e64a1ab1))
* Ajouter un guide de design complet pour MyElectricalData ([be360a0](https://github.com/MyElectricalData/myelectricaldata_new/commit/be360a03eb09a55aa5e313d72668df79197a09e4))
* ajouter workflow GitHub Actions pour builds Docker multi-arch ([c096b8d](https://github.com/MyElectricalData/myelectricaldata_new/commit/c096b8de6987c228969d109165154ac27747fb0d))
* Améliorer l'interface AdminLogs et optimiser le stockage des logs dans Redis ([4b8420c](https://github.com/MyElectricalData/myelectricaldata_new/commit/4b8420cce6da61171f7675b41c089187a2979b29))
* Améliorer l'interface utilisateur des composants de consommation avec des styles réactifs et des boutons d'exportation ([2d8dfec](https://github.com/MyElectricalData/myelectricaldata_new/commit/2d8dfec1ea969bd2ef4afcacbaa179790b1fbad6))
* Améliorer l'UI du panneau de filtres des logs avec header réduit interactif ([b7fa74d](https://github.com/MyElectricalData/myelectricaldata_new/commit/b7fa74d73bea0890554efac0a4e0740bcc620f0c))
* Améliorer la gestion des PDL avec réorganisation par glisser-déposer et mise à jour de la documentation ([f50bf67](https://github.com/MyElectricalData/myelectricaldata_new/commit/f50bf67658bf4bb81a4a1778fd75218263789034))
* améliorer la mise en page réactive des composants de consommation ([b7e6f3d](https://github.com/MyElectricalData/myelectricaldata_new/commit/b7e6f3d3bdbd0dd197049d1a5da44a140d4dedf0))
* améliorer le flux OAuth et l'UX du Dashboard après consentement ([46a4269](https://github.com/MyElectricalData/myelectricaldata_new/commit/46a426909fb90da5252664aca0dcf9a6b4c3470c))
* Améliorer le style des composants PDLCard et Dashboard avec des ajustements de couleurs et de tailles ([3414421](https://github.com/MyElectricalData/myelectricaldata_new/commit/341442141f6ce105255a153ea2df3fd3a32f7a36))
* Améliorer le style et l'interactivité des composants PDLCard avec des ombres et des couleurs mises à jour ([a9c46cc](https://github.com/MyElectricalData/myelectricaldata_new/commit/a9c46ccf418fcdce3336ae25341153df52b68c7b))
* **api:** add automatic seeding of default roles and permissions ([#31](https://github.com/MyElectricalData/myelectricaldata_new/issues/31)) ([1049553](https://github.com/MyElectricalData/myelectricaldata_new/commit/104955319a7344e9920f75fdbb5e55e273c131cf))
* **api:** sync ADMIN_EMAILS users with admin role at startup ([#32](https://github.com/MyElectricalData/myelectricaldata_new/issues/32)) ([67cbb4e](https://github.com/MyElectricalData/myelectricaldata_new/commit/67cbb4e905d066e319dcaf74652cee159837243a))
* avertissement fallback + correction URLs manquantes ([a035577](https://github.com/MyElectricalData/myelectricaldata_new/commit/a035577159de610889be9883844caff0d10b0e5a))
* cache scraped offers + auto-create providers with defaults ([4a6d334](https://github.com/MyElectricalData/myelectricaldata_new/commit/4a6d334567fee4b97a9070ec554510e4be245a72))
* **chat:** améliorer la gestion de la saisie avec un textarea redimensionnable et prise en charge des nouvelles lignes ([51f4d1e](https://github.com/MyElectricalData/myelectricaldata_new/commit/51f4d1e34ed7bbf2b76b45954aa8fc0768cb9950))
* **ci:** configure semantic-release with develop/main workflow ([a78a3ec](https://github.com/MyElectricalData/myelectricaldata_new/commit/a78a3ecd796ecb7298c21e57b2e23a49da5345ab))
* **commands:** add /sync command for worktree synchronization ([#56](https://github.com/MyElectricalData/myelectricaldata_new/issues/56)) ([200201b](https://github.com/MyElectricalData/myelectricaldata_new/commit/200201bec24762a927efebb8249b79b5cb1b9f44))
* **conductor:** add Docker Compose dev environment with dynamic ports ([#78](https://github.com/MyElectricalData/myelectricaldata_new/issues/78)) ([cdf5e99](https://github.com/MyElectricalData/myelectricaldata_new/commit/cdf5e99f5ae06707f21fb08927bdc4f51f1b2312))
* **contribute:** ajouter des onglets pour la gestion des contributions et améliorer la navigation ([d761afa](https://github.com/MyElectricalData/myelectricaldata_new/commit/d761afad496341890834a191bfbe47df8a2fb71b))
* **contributions:** add rejection modal with message storage and email notifications ([#77](https://github.com/MyElectricalData/myelectricaldata_new/issues/77)) ([e15ba72](https://github.com/MyElectricalData/myelectricaldata_new/commit/e15ba72ac24dbbdb02d7940d83dd37112fc15070))
* **contributions:** add rejection shortcuts and email notification ([a3ebcf3](https://github.com/MyElectricalData/myelectricaldata_new/commit/a3ebcf3a6c090e047ab7fecba83ee800187581db))
* **contributions:** ajouter la gestion des messages non lus et le comptage des contributions non lues ([6ce2230](https://github.com/MyElectricalData/myelectricaldata_new/commit/6ce2230dfcc579c36d4127d8e241b710c7ba9d20))
* **dashboard:** ajouter un bouton de consentement avec tooltip et image pour Enedis ([60df747](https://github.com/MyElectricalData/myelectricaldata_new/commit/60df7478bee9baf6de2a13d84c3890a024972d85))
* **dashboard:** mettre à jour le style du bouton de consentement avec des marges et une couleur de fond ([83d5fa1](https://github.com/MyElectricalData/myelectricaldata_new/commit/83d5fa18aea4026d8a60d19f71a903ec0616ebad))
* **db:** modifier la contrainte de clé étrangère pour linked_production_pdl_id afin d'utiliser ON DELETE SET NULL ([6da2a77](https://github.com/MyElectricalData/myelectricaldata_new/commit/6da2a775b7de3626d904809bb234c514b204d3a2))
* **demo:** Implement demo account creation and data generation ([c039742](https://github.com/MyElectricalData/myelectricaldata_new/commit/c03974289e6bbed0b9ee178034813fec6c95f67a))
* **docs:** ajouter une sidebar pour le Client Local avec des sections d'introduction, d'installation et de configuration ([517b8e9](https://github.com/MyElectricalData/myelectricaldata_new/commit/517b8e995ee43405828653f65d28ea8dd2f63190))
* **engie-scraper:** switch from PDF to HelloWatt web scraping ([#67](https://github.com/MyElectricalData/myelectricaldata_new/issues/67)) ([d5a6d71](https://github.com/MyElectricalData/myelectricaldata_new/commit/d5a6d713fdc84e1f93edf5acca66303856db8087))
* Enhance Admin and API documentation pages, improve layout and transitions ([3b50f73](https://github.com/MyElectricalData/myelectricaldata_new/commit/3b50f7368a8d85b2c003fd4265e397c59ea35e3c))
* Enhance admin contributions page with detailed features and statistics ([261aeb4](https://github.com/MyElectricalData/myelectricaldata_new/commit/261aeb40f61c9e2b750a3983f9ec98d3c142530c))
* Enhance Admin PDL Management Interface ([e22acb7](https://github.com/MyElectricalData/myelectricaldata_new/commit/e22acb7b2d9cdbd58461c320ea0b36c0c59be135))
* Enhance PowerPeaks component with multi-year selection and zoom functionality ([dc12655](https://github.com/MyElectricalData/myelectricaldata_new/commit/dc12655d7f8f9b02cf5e4b19b2329119796b98a3))
* Implement cache synchronization using BroadcastChannel API ([66c98e7](https://github.com/MyElectricalData/myelectricaldata_new/commit/66c98e7d2481ff385b96b443e2f42380976faf60))
* Implement TEMPO calendar page with data fetching and visualization ([e1226ca](https://github.com/MyElectricalData/myelectricaldata_new/commit/e1226ca86945ef95713545bac9969e64799b8ed3))
* Intégrer Ekwateur et compléter l'écosystème de 8 fournisseurs d'énergie ([5f80927](https://github.com/MyElectricalData/myelectricaldata_new/commit/5f809272bca1651e31b31981c80a995e0a42c306))
* **layout:** ajouter des sous-menus déroulants pour les sections Consommation et Administration ([386ba20](https://github.com/MyElectricalData/myelectricaldata_new/commit/386ba2004ae3dc96970391bd4302a566d1a7c8d3))
* **LoadingProgress:** ajouter une fonctionnalité d'auto-développement et d'auto-repli pour améliorer l'expérience utilisateur ([f8a6bb7](https://github.com/MyElectricalData/myelectricaldata_new/commit/f8a6bb7208cac2098e948a090d87b12237162f45))
* make demo account read-only ([#83](https://github.com/MyElectricalData/myelectricaldata_new/issues/83)) ([4e97130](https://github.com/MyElectricalData/myelectricaldata_new/commit/4e97130f3ef3588d3210b311b3b19f13cf561858))
* mise à jour des pages avec de nouveaux titres et icônes, ajout de la page "Contribuer" et amélioration de la gestion des données ([2737191](https://github.com/MyElectricalData/myelectricaldata_new/commit/2737191788c225b481bc120eaa23a27a6ac0729c))
* **OAuth:** améliorer la gestion des erreurs de format PDL et mise à jour des messages d'erreur dans le tableau de bord ([99f3131](https://github.com/MyElectricalData/myelectricaldata_new/commit/99f3131f81ed001ce1e4febf418994b8db61c924))
* **OfferSelector:** enhance pricing display and add detailed price breakdown for energy offers ([5f3e33f](https://github.com/MyElectricalData/myelectricaldata_new/commit/5f3e33f0d0b92f23a63df145601ae2e1ec2e802b))
* **price_scrapers:** ajouter le scraper Mint Énergie et mettre à jour les références dans les services ([6c69c54](https://github.com/MyElectricalData/myelectricaldata_new/commit/6c69c543babdf433bf2d72f69b0724343c5bea12))
* **production:** Afficher les PDLs de consommation avec production liée ([a61b229](https://github.com/MyElectricalData/myelectricaldata_new/commit/a61b2291004f0acedfb8026bd592d2b3c6702364))
* Refactor consumption and production data fetching with Zustand store integration ([7df10d2](https://github.com/MyElectricalData/myelectricaldata_new/commit/7df10d2d09380089f6186abae3fddd63c7936541))
* Refactor logging and debug mode handling across components for improved clarity and performance ([a731835](https://github.com/MyElectricalData/myelectricaldata_new/commit/a7318351bba7db77018b5c5b07f46128294383d4))
* refactor Production page to use new DetailedCurve component and implement responsive day count hook ([f2ede8d](https://github.com/MyElectricalData/myelectricaldata_new/commit/f2ede8d2602c33e95561621c7e197773f665adf4))
* rendre les servers Swagger dynamiques selon FRONTEND_URL ([0efad83](https://github.com/MyElectricalData/myelectricaldata_new/commit/0efad83fbd76a8e9ba4a1ff4c2e2ee102cf13b03))
* Réorganiser et améliorer le composant InfoBlock pour une meilleure présentation des informations ([cfcb01b](https://github.com/MyElectricalData/myelectricaldata_new/commit/cfcb01b3ac0af1c60a4f4f9d4944ee6f07af389f))
* **scraper:** add Octopus Energy price scraper with HelloWatt integration ([#69](https://github.com/MyElectricalData/myelectricaldata_new/issues/69)) ([77b307a](https://github.com/MyElectricalData/myelectricaldata_new/commit/77b307aca468847a2f794df876ee942ab0b17cb9))
* **scraper:** add Vattenfall energy provider with price extraction ([#68](https://github.com/MyElectricalData/myelectricaldata_new/issues/68)) ([f06de22](https://github.com/MyElectricalData/myelectricaldata_new/commit/f06de22f52c15fb793b1a7641a09f9702d93dd0d))
* **scrapers:** add UFC Que Choisir energy price scraper ([38d8fee](https://github.com/MyElectricalData/myelectricaldata_new/commit/38d8fee65e7e4b7bded35bf48046acf811bd2d00))
* **scrapers:** add UFC Que Choisir energy price scraper ([#76](https://github.com/MyElectricalData/myelectricaldata_new/issues/76)) ([6610dc5](https://github.com/MyElectricalData/myelectricaldata_new/commit/6610dc5627d8f023ea124d609d2d05159e206fed))
* **scrapers:** améliorer UX sync + thread pool + mutex ([e421cf2](https://github.com/MyElectricalData/myelectricaldata_new/commit/e421cf2303e97d3683f99ce9f5477e6ad8a21f73))
* **seo:** implement comprehensive SEO improvements ([#23](https://github.com/MyElectricalData/myelectricaldata_new/issues/23)) ([2826a9c](https://github.com/MyElectricalData/myelectricaldata_new/commit/2826a9ce3d71559ce18e16c8849adb19e8d41834))
* **Simulator:** Add period selection functionality with custom date range support ([bfad935](https://github.com/MyElectricalData/myelectricaldata_new/commit/bfad935de0b7c59c4287c5dae18f58fa7dd556a0))
* **simulator:** ajouter la prise en charge de l'offre ZEN_FLEX et améliorer les informations de simulation ([3ef1216](https://github.com/MyElectricalData/myelectricaldata_new/commit/3ef12164d8e98c7c5ffdf7d37e2c81e85bd384cf))
* **Simulator:** enhance simulation functionality with auto-launch and improved loading progress ([10dd001](https://github.com/MyElectricalData/myelectricaldata_new/commit/10dd001c7063cfc3a81485e035e9080eb7accc41))
* **simulator:** étendre la logique de prix pour inclure les offres HC_NUIT_WEEKEND et WEEKEND ([8e87273](https://github.com/MyElectricalData/myelectricaldata_new/commit/8e87273ef3ad5fa25d79dc8bf9b956507719627d))
* **UFCQueChoisirScraper:** ajouter l'URL de l'offre pour chaque offre récupérée ([44d6352](https://github.com/MyElectricalData/myelectricaldata_new/commit/44d6352b2f28abd462201877b06b1f975c52fce5))
* **web:** add password visibility toggle on login ([#46](https://github.com/MyElectricalData/myelectricaldata_new/issues/46)) ([3641ab3](https://github.com/MyElectricalData/myelectricaldata_new/commit/3641ab346e56c55da279803a8081241095111228)), closes [#41](https://github.com/MyElectricalData/myelectricaldata_new/issues/41) [#43](https://github.com/MyElectricalData/myelectricaldata_new/issues/43) [#45](https://github.com/MyElectricalData/myelectricaldata_new/issues/45)
* **web:** add theme-aware logo switching ([186ff83](https://github.com/MyElectricalData/myelectricaldata_new/commit/186ff83f66af8b77f670703c0b1425d0c21f459e))

### Bug Fixes

* Add location state handling for navigation in ProtectedRoute, Login, and Settings components ([e6c65a4](https://github.com/MyElectricalData/myelectricaldata_new/commit/e6c65a4dc1de47bcb24ca8a95b02be6716148e39))
* **api:** add migration for selected_offer_id column in pdls table ([#38](https://github.com/MyElectricalData/myelectricaldata_new/issues/38)) ([f734ee9](https://github.com/MyElectricalData/myelectricaldata_new/commit/f734ee966b0b0159b59686dcdc7805054520024e))
* **conductor:** simplify config format for app detection ([#80](https://github.com/MyElectricalData/myelectricaldata_new/issues/80)) ([a39425a](https://github.com/MyElectricalData/myelectricaldata_new/commit/a39425a8a6ca23ff11d49823be923b0589d64b36))
* **conductor:** support multi-instance deployment with external services ([#79](https://github.com/MyElectricalData/myelectricaldata_new/issues/79)) ([d93523b](https://github.com/MyElectricalData/myelectricaldata_new/commit/d93523b89c827b6d89ef9f02bd981fd586e1a98f))
* **consumption:** display correct year labels for annual curve ([#50](https://github.com/MyElectricalData/myelectricaldata_new/issues/50)) ([4fa3510](https://github.com/MyElectricalData/myelectricaldata_new/commit/4fa3510656216ab2255e160133003b4ebd58bc49))
* corriger canAccessAdmin pour vérifier is_admin en plus du rôle ([cb21a08](https://github.com/MyElectricalData/myelectricaldata_new/commit/cb21a08e2a8052502cfb173d270e0f5670185fb9))
* Corriger l'alignement des jours du calendrier pour le format français ([09af206](https://github.com/MyElectricalData/myelectricaldata_new/commit/09af206090e4c691818f024e838c610364290fd2))
* corriger la détection admin (combiner DB + ADMIN_EMAILS) ([a1a187d](https://github.com/MyElectricalData/myelectricaldata_new/commit/a1a187d0728ffb759eae768ac3911c0b3b023c2f))
* corriger la gestion du propriétaire dans le workflow de publication Helm ([9289f76](https://github.com/MyElectricalData/myelectricaldata_new/commit/9289f765105379ed5f418edc4155dab5d97c687c))
* corriger le cache PDL apres consentement ([7c80d2f](https://github.com/MyElectricalData/myelectricaldata_new/commit/7c80d2f25f4f6269549a09ed33daab350d288d9d))
* corriger le positionnement des modals d'onboarding ([2e841c7](https://github.com/MyElectricalData/myelectricaldata_new/commit/2e841c76edfc03b0f3789f8b14ef8794e86837e3))
* Corriger les issues Copilot critiques et importantes sur AdminLogs ([034ff09](https://github.com/MyElectricalData/myelectricaldata_new/commit/034ff09962725be9d1ed8c4676e04415d7a2726c))
* Corriger les issues GitHub Copilot (imports et variables inutilisés) ([43e6954](https://github.com/MyElectricalData/myelectricaldata_new/commit/43e69545cafae5412023a1ba5eb8c4217c60c9ef)), closes [#3](https://github.com/MyElectricalData/myelectricaldata_new/issues/3)
* corriger position fixed du HelpButton et cache IndexedDB ([2b03e48](https://github.com/MyElectricalData/myelectricaldata_new/commit/2b03e4865fd80e6d0f24a3a3430fec8161a5b505))
* **dev:** enable recursive file watching for backend hot reload ([#75](https://github.com/MyElectricalData/myelectricaldata_new/issues/75)) ([e7ea921](https://github.com/MyElectricalData/myelectricaldata_new/commit/e7ea92152b5bf1a049080f7bd123aa523dcf2eec))
* **helm:** disable backend PVC when using PostgreSQL ([4d7fec2](https://github.com/MyElectricalData/myelectricaldata_new/commit/4d7fec2e1d191907bf557fce6a40cbccf36bc143))
* hide linked production PDLs from selector ([#73](https://github.com/MyElectricalData/myelectricaldata_new/issues/73)) ([10559d7](https://github.com/MyElectricalData/myelectricaldata_new/commit/10559d705ae9dd44cc924d6f826fc11655d86619))
* implement Ekwateur HTML parsing and update Dec 2025 prices ([#57](https://github.com/MyElectricalData/myelectricaldata_new/issues/57)) ([87c9c1d](https://github.com/MyElectricalData/myelectricaldata_new/commit/87c9c1df22b3cf5a51825ece5ea787233055bac8))
* Migrer React Query Persist vers IndexedDB pour supporter les grandes données ([9d75b38](https://github.com/MyElectricalData/myelectricaldata_new/commit/9d75b382b3723922ede2121b3b602b861f7bb55b))
* ne pas afficher localhost dans Swagger en production ([3ac244f](https://github.com/MyElectricalData/myelectricaldata_new/commit/3ac244fc804dd350a3300055eca04e1262db4579))
* remove unused applyProgress state (build error) ([a77347a](https://github.com/MyElectricalData/myelectricaldata_new/commit/a77347a91abbce4df519b466f5c37e982a98d546))
* **scraper:** fix Enercoop PDF parser to extract real prices ([#63](https://github.com/MyElectricalData/myelectricaldata_new/issues/63)) ([1c0fa86](https://github.com/MyElectricalData/myelectricaldata_new/commit/1c0fa865ba162b6e9a73dbb68c41267aec3f117d))
* **scraper:** implement Engie PDF parsing instead of fallback ([#62](https://github.com/MyElectricalData/myelectricaldata_new/issues/62)) ([3d5809f](https://github.com/MyElectricalData/myelectricaldata_new/commit/3d5809f962eb020d2ed773be5a3197efc54fa896))
* **scraper:** implement PDF parsing for TotalEnergies instead of always falling back ([#60](https://github.com/MyElectricalData/myelectricaldata_new/issues/60)) ([ca5df43](https://github.com/MyElectricalData/myelectricaldata_new/commit/ca5df4370c490fa3a0f8425640b4cf1fdffa718d))
* **scraper:** implement Priméo Énergie PDF parsing instead of fallback ([#59](https://github.com/MyElectricalData/myelectricaldata_new/issues/59)) ([a931a24](https://github.com/MyElectricalData/myelectricaldata_new/commit/a931a249ecf31b6ef324df663bcbabddb81bba07))
* **scraper:** rewrite Alpiq scraper to use HelloWatt instead of PDF ([#81](https://github.com/MyElectricalData/myelectricaldata_new/issues/81)) ([219b10f](https://github.com/MyElectricalData/myelectricaldata_new/commit/219b10fdeff4367840ec003788e9c45e481579c9))
* **scraper:** use TTC prices instead of HT for Priméo Énergie ([#64](https://github.com/MyElectricalData/myelectricaldata_new/issues/64)) ([f9e2707](https://github.com/MyElectricalData/myelectricaldata_new/commit/f9e2707c9796c6af313ebb9a9dceb21e33c299b9))
* **seo:** use v2 subdomain for beta OG images ([#29](https://github.com/MyElectricalData/myelectricaldata_new/issues/29)) ([bb28d93](https://github.com/MyElectricalData/myelectricaldata_new/commit/bb28d93a4e8a6b08d9a3cd34cb676e35424a471d))
* simplification de la configuration des sidebars en supprimant des éléments inutiles ([1fc7434](https://github.com/MyElectricalData/myelectricaldata_new/commit/1fc743457221378a0d5d727ab787154864a3157e))
* simplifier le workflow Docker pour éviter l'erreur push-by-digest ([659166e](https://github.com/MyElectricalData/myelectricaldata_new/commit/659166e13a88145d67200915bd987887684a03a2))
* **simulator:** fix cache hydration race condition with IndexedDB ([4631798](https://github.com/MyElectricalData/myelectricaldata_new/commit/463179839e8b6d3e2ad387d6d8d685b9b23704d8))
* **simulator:** resolve race condition in auto-launch with cached data ([#72](https://github.com/MyElectricalData/myelectricaldata_new/issues/72)) ([0526630](https://github.com/MyElectricalData/myelectricaldata_new/commit/052663089685ff00162f5430e351248fc2ebce7b))
* **simulator:** resolve React hooks violations ([#61](https://github.com/MyElectricalData/myelectricaldata_new/issues/61)) ([21d3993](https://github.com/MyElectricalData/myelectricaldata_new/commit/21d3993d1262dcf05cbd705bafab5d442662026e)), closes [#310](https://github.com/MyElectricalData/myelectricaldata_new/issues/310) [#310](https://github.com/MyElectricalData/myelectricaldata_new/issues/310)
* **simulator:** use subscription pattern for cache hydration ([#74](https://github.com/MyElectricalData/myelectricaldata_new/issues/74)) ([f902c18](https://github.com/MyElectricalData/myelectricaldata_new/commit/f902c18c77c23e191fbccb528d5bc735d4cf4420))
* Supprimer les variables inutilisées (LoadingStatusBadge et AdminOffers) ([98d7c09](https://github.com/MyElectricalData/myelectricaldata_new/commit/98d7c0974aaae07cbc7d741e9a476b3c42f92871)), closes [#3](https://github.com/MyElectricalData/myelectricaldata_new/issues/3)
* UI improvements - cache, tooltip, help button ([f989c02](https://github.com/MyElectricalData/myelectricaldata_new/commit/f989c02c34dc3001a59a049eefd722f0d4be5a8f))
* Update cache persistence logic for energy providers and enhance admin offers page with token checks and real-time messaging features ([14db3a2](https://github.com/MyElectricalData/myelectricaldata_new/commit/14db3a2cd407ae92907760a04c6a7eb7aa2c1945))
* use spawn context for ProcessPoolExecutor to avoid asyncio deadlocks ([f72cbd4](https://github.com/MyElectricalData/myelectricaldata_new/commit/f72cbd436fd9932149cda84bd48e681b3ec3e051))
* Utiliser UTC pour le calcul des dates dans DetailedProductionCurve ([a88f7f2](https://github.com/MyElectricalData/myelectricaldata_new/commit/a88f7f2658fde802bccd1c377557753b066947e1))
* utiliser window.__ENV__ pour l'URL API dans ApiDocs ([8a78208](https://github.com/MyElectricalData/myelectricaldata_new/commit/8a78208fd4c7bc807499c51c254147daa4a8b1a4))
* **web:** display selected provider on initial page load ([#71](https://github.com/MyElectricalData/myelectricaldata_new/issues/71)) ([fc910ed](https://github.com/MyElectricalData/myelectricaldata_new/commit/fc910edf58e28b04ff12a9db79a99a888a1094f4))
* **web:** hide selected offer and expand info when no consumption data ([#39](https://github.com/MyElectricalData/myelectricaldata_new/issues/39)) ([823f338](https://github.com/MyElectricalData/myelectricaldata_new/commit/823f33890ac74abf9147e20f1bf5a588a006ab52))
* **web:** move @headlessui/react to react-vendor chunk ([#65](https://github.com/MyElectricalData/myelectricaldata_new/issues/65)) ([2a75fbf](https://github.com/MyElectricalData/myelectricaldata_new/commit/2a75fbf38d54b82dc1552bdf2ba58c9735109c9e))
* **web:** regenerate package-lock.json for Docker build ([#51](https://github.com/MyElectricalData/myelectricaldata_new/issues/51)) ([3cc8293](https://github.com/MyElectricalData/myelectricaldata_new/commit/3cc82938df1abf3efcef5b17684b071aa1214156))
* **web:** regenerate package-lock.json for npm ci compatibility ([#42](https://github.com/MyElectricalData/myelectricaldata_new/issues/42)) ([ebd9046](https://github.com/MyElectricalData/myelectricaldata_new/commit/ebd904657e12b43c5a4bc8f28fe6eecc427f6c03))
* **web:** resolve TypeScript build errors ([dbd6386](https://github.com/MyElectricalData/myelectricaldata_new/commit/dbd6386faf286a7432718e3aab02718e0dfcb3ad))
* **web:** resolve TypeScript build errors ([#37](https://github.com/MyElectricalData/myelectricaldata_new/issues/37)) ([92023f5](https://github.com/MyElectricalData/myelectricaldata_new/commit/92023f528e044433774a4712408d9a7d192733dc)), closes [#33](https://github.com/MyElectricalData/myelectricaldata_new/issues/33)
* **web:** uniformize page top spacing across all pages ([edd4627](https://github.com/MyElectricalData/myelectricaldata_new/commit/edd46271362e10f200c6685a41f7b21c52e0d19a))
* **web:** use object-based manualChunks to prevent circular deps ([#66](https://github.com/MyElectricalData/myelectricaldata_new/issues/66)) ([61de93a](https://github.com/MyElectricalData/myelectricaldata_new/commit/61de93a39e8f135453872b051a06dca1e126de82))

### Performance

* paralléliser les builds Docker backend et frontend ([5c90b92](https://github.com/MyElectricalData/myelectricaldata_new/commit/5c90b92f4c9a764cade00e4cddc4f02863c991b4))
* use ProcessPoolExecutor for PDF parsing to bypass GIL ([b3fd338](https://github.com/MyElectricalData/myelectricaldata_new/commit/b3fd338a53e43db2cf2cbc44bf73efaa52eb317a))
* **web:** optimize frontend build with SWC and code splitting ([#55](https://github.com/MyElectricalData/myelectricaldata_new/issues/55)) ([1e73759](https://github.com/MyElectricalData/myelectricaldata_new/commit/1e73759380676c1b0ddfa43b7490f892426ec992))

### Refactoring

* Corriger les nitpicks Copilot sur AdminLogs et Layout ([bb767b3](https://github.com/MyElectricalData/myelectricaldata_new/commit/bb767b3fea7876dfae791995f0393b9497f73b03))
* remplacer Landing v1 par v2 + ajout blague disponibilité ([a8298fe](https://github.com/MyElectricalData/myelectricaldata_new/commit/a8298fed78dea6cec2155ba708e82a1fb0d63877))
* **simulator:** supprimer les calculs de différence de coût pour les offres ([fc2f447](https://github.com/MyElectricalData/myelectricaldata_new/commit/fc2f4472705288eda9ad937bfdb4a2a6c5e0d87c))

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed
- **[Frontend]** Calendrier de navigation - Correction de l'alignement des jours pour le calendrier français
  - Les jours sont maintenant correctement alignés avec lundi en première colonne (L, M, M, J, V, S, D)
  - Fix: `getDay()` retourne 0 pour dimanche, ajout de transformation modulo `(getDay() + 6) % 7`
  - Exemple: 4 septembre 2025 (jeudi) s'affiche maintenant dans la colonne jeudi et non vendredi
  - Fichier: `apps/web/src/pages/Consumption/components/DetailedLoadCurve.tsx`

### Improved
- **[Frontend]** Navigation par jour dans la courbe de charge détaillée
  - Boutons de jour affichés sur 2 lignes : date complète (ex: "lun. 17 nov") + puissance (ex: "12.45 kWh")
  - Nombre de jours visibles calculé dynamiquement avec hook `useResponsiveDayCount`
  - Ajustement automatique selon la largeur du conteneur (min 3 jours, max 14 jours)
  - Fichier: `apps/web/src/pages/Consumption/hooks/useResponsiveDayCount.ts`

- **[Frontend]** Sélection de date intelligente dans le calendrier
  - Lorsqu'une date nécessite le chargement d'une nouvelle semaine, l'utilisateur arrive maintenant sur la date sélectionnée (et non la première date)
  - Implémentation d'un état `pendingDateSelection` pour mémoriser la date cliquée pendant le chargement
  - Navigation automatique vers le bon jour une fois les données chargées

- **[Frontend]** Comparaisons semaine -1 et année -1
  - Extraction automatique des données de comparaison depuis le cache React Query
  - Parcours intelligent des queries en cache pour trouver les données par filtrage de date
  - Support du format batch avec filtrage sur `interval_reading` array
  - Boutons de comparaison toujours actifs (suppression des checks de disponibilité restrictifs)
