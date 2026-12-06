# Station M — Devis Rapide · Audit UI (/gsd-ui-review)

**Date :** 2026-12-06  
**Périmètre :** Interface comptoir Station M (`frontend/index.html`, `frontend/styles.css`, `frontend/counter.css`, `frontend/app.js`) inspectée en direct à `1440×900` (desktop atelier).

---

## Résumé exécutif

| Pilier | Note (/4) | Constat principal |
| --- | :---: | --- |
| 1. Hiérarchie visuelle & lisibilité instantanée | **2 / 4** | Cartes étirées à 1280 px sur les recherches mono-gamme, marge nette dupliquée, détails fournisseurs masqués sous deux clics |
| 2. Occupation de l'espace écran | **1 / 4** | 46 % de vide sous le pied de page à l'accueil, bannière d'en-tête haute (~160 px), graphique 1-point occupant 560 px (62 % de l'écran) |
| 3. Typographie & densité d'information | **2 / 4** | Chiffres tabulaires solides, mais offres fournisseurs tassées en liste étroite ou dispersées sur 1280 px |
| 4. Ergonomie comptoir & vitesse d'accès | **2 / 4** | Double tiroir imbriqué (`Détails technicien` → `Détails ▼`) pour voir les fournisseurs ; bouton `Relancer` ne resynchronise pas le sélecteur de pièce |
| 5. Cohérence graphique & charte | **3 / 4** | Identité Navy / Gold / Sand forte, mais chevauchements entre `styles.css`, surcharges v3.12 et `counter.css` |
| 6. Réactivité & états secondaires | **2 / 4** | 0 erreur console/HTTP et bonne feuille d'impression A4, mais barre supérieure qui passe sur 2 lignes sous ~1000 px et tiroirs qui repoussent les prix |

**Score global : 12 / 24 — Refonte comptoir requise (v4.0 Master-Detail Workbench).**

---

## Détail des 6 piliers

### 1. Hiérarchie visuelle & lisibilité instantanée — **2 / 4**
- Sur une recherche à 1 seule gamme (ex. `Vitre arrière / Châssis — iPhone 14 Pro`), la carte `.tier-card` s'étire sur toute la largeur du conteneur (`~1280 px`), isolant `50 €` à l'extrême gauche et `+33,67 € · 67 %` à `~1150 px` à droite.
- Les informations clés du technicien (`Médian HT`, `Achat TTC`, `Marge brute`, marques détectées, liste des offres fournisseurs) sont masquées par défaut dans `<details class="tech-details">`.
- `Marge nette` est affichée une première fois sous le bloc prix puis répétée immédiatement en `Marge nette réelle` à l'intérieur de `Détails technicien`.

### 2. Occupation de l'espace écran — **1 / 4**
- **Accueil (`1440×900`) :** la hauteur totale du `<body>` est de `484,3 px`, laissant le pied de page flotter au milieu de l'écran avec **`415,7 px` (46,2 % de la fenêtre)** de vide inexploité en dessous.
- **Largeur plafonnée :** `.container` et `.topbar-inner` restent limités à `1360 px` avec marges internes, gaspillant `~153 px` en largeur à `1440 px` (et `>560 px` sur écran `1920 px`).
- **En-tête de recherche surdimensionné (`counter.css`) :** le bandeau sombre `STATION M / COMPTOIR / Devis réparation`, les titres `01 Appareil` / `02 Pièce à remplacer` et les tuiles de `55 px` consomment `~320 px` avant même le premier résultat.
- **Graphique historique surdimensionné :** `#priceHistoryPanel` occupe **`560,6 px`** de hauteur (62 % d'un écran `900 px`) même pour un seul point (`1er relevé`), portant la hauteur totale de la page entre `1267,6 px` et `2169,5 px`.

### 3. Typographie & densité d'information — **2 / 4**
- Les polices `Hanken Grotesk` et `Space Mono` avec `tabular-nums` offrent une bonne base.
- En revanche, les lignes d'offres fournisseurs (`.offer-row`) empilent fournisseur, statut stock, marque, specs, référence et titre sur 2–3 niveaux dans une colonne étroite quand il y a 3–4 gammes, ou s'étirent sur `1280 px` quand il n'y en a qu'une.

### 4. Ergonomie comptoir & vitesse d'accès — **2 / 4**
- **Accès en 2 clics + scroll :** pour lire les offres d'une recherche (ex. `Premier prix`), le technicien doit cliquer `Détails technicien`, faire défiler, puis cliquer `Détails ▼`. De plus, ouvrir un `<details>` ouvre simultanément tous les autres tiers et allonge la page à `1822,9 px+`.
- **Désynchronisation `Relancer` :** relancer une recherche depuis `Historique & Cache` ne met pas à jour le groupe radio `#partRadios` ni le champ `#searchInput`.

### 5. Cohérence graphique & charte — **3 / 4**
- Charte Enamel Navy (`#0e2c63`), Metro Gold (`#f0b43c`) et Warm Sand (`#faf8f2`) bien identifiée, avec feuille d'impression A4 dédiée et `Affichage client` (`C`).
- Empilement de surcharges CSS (`styles.css` + bloc v3.12 + `counter.css`) créant des écarts de teintes (`#0E2C63` vs `#214f79`, `#faf8f2` vs `#f3f5f8`) et de rayons de bordure.

### 6. Réactivité & états secondaires — **2 / 4**
- 0 erreur console et 0 requête HTTP en échec observées lors de l'audit.
- La barre supérieure passe sur 2 rangées (`57,3 px` → `106 px`) sous `~1000 px` de largeur.
- L'ouverture de `Sources`, `Filtres` ou `Validation visuelle HD` empile des blocs supplémentaires qui repoussent les tarifs hors de l'écran.

---

## Plan de remédiation (v4.0 Counter Workbench)

1. **Shell pleine hauteur & pleine largeur (`frontend/counter.css`, `frontend/index.html`) :**
   - `body` en flex colonne (`min-height: 100vh`) pour ancrer le pied de page en bas, largeur utile portée jusqu'à `1840 px`.
   - Barre supérieure compacte sur une seule ligne (`48 px`) et barre de commande recherche + sélecteur de pièce sur `~90 px` (suppression du bandeau titre redondant, raccourci `/` intégré dans le champ).
2. **Architecture Master-Detail pour lecture flash (`frontend/app.js`, `frontend/counter.css`) :**
   - **Bandeau supérieur des gammes (`.tiers-grid`) :** cartes compactes côte à côte (bornées à `440 px` max quand il n'y a qu'1 ou 2 gammes) affichant d'un coup d'œil : **Prix Client TTC**, **Marge nette € / %**, **Médian HT / Achat TTC**, nombre d'offres et raccourcis clavier `1–4`.
   - **Inspecteur fournisseurs pleine largeur (`#tierInspector`) :** affiché immédiatement en dessous sans clic ni scroll de page, avec onglets par gamme (`Premier prix`, `OLED Compatible`, …, `Toutes`), KPI financiers en une ligne sans doublon, filtres `En stock` + marques cliquables, tri (`Prix HT ↑`, `Stock`, `Fournisseur`) et tableau 5 colonnes haute lisibilité (`Fournisseur & Stock`, `Marque & Specs`, `Désignation produit`, `Prix achat HT` + badge `Meilleur prix` + écart au médian, `Ouvrir ↗`) dans un conteneur borné à la hauteur d'écran.
3. **Panneaux secondaires à la demande & corrections (`frontend/app.js`, `frontend/index.html`) :**
   - Graphique `#priceHistoryPanel` masqué par défaut et activable via le bouton `Courbe prix` dans `#streamBar`.
   - Synchronisation de `#partRadios` et `#searchInput` lors du clic sur `Relancer` dans `Historique & Cache`.
   - `Affichage client` (`C`) conservé strictement sans données fournisseurs ni marges.
