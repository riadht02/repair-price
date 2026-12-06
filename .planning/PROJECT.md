# STATION M — Devis Rapide (`repair-price`)

## Vision
Outil comptoir ultra-rapide en français pour l'atelier de réparation **STATION M**.
Permet de saisir un modèle de smartphone + une pièce à remplacer (ex. `écran iphone 14 plus`, `batterie samsung s22 ultra`), d'interroger simultanément les grossistes B2B configurés, et d'afficher immédiatement des tarifs clients clairs classés par qualité de pièce — sans attendre la fin du crawl de tous les fournisseurs.

## Exigences clés
1. **Recherche rapide modèle + pièce** : saisie naturelle en français (ex. `écran iphone 14 plus`, `batterie samsung s22 ultra`) avec filtrage strict des variantes de modèle (ex. ne pas mélanger `14 Plus`, `14`, `14 Pro`, `14 Pro Max`) et exclusion des accessoires (adhésifs, verres trempés, outils seuls).
2. **Résultats progressifs (Streaming SSE)** : affichage immédiat depuis le cache SQLite (< 10 ms si connu), puis mise à jour en temps réel dès le premier fournisseur qui répond, avec recalcul progressif de la médiane et du prix client.
3. **Différenciation par qualité de pièce** :
   - Écrans : `LCD / Incell (Premier prix)`, `OLED Compatible (Soft / Hard OLED)`, `Original Reconditionné (ReLife / Pulled)`, `Original / Service Pack`.
   - Batteries : `Compatible Standard`, `Compatible Sans Message / Haute Capacité`, `Origine / Service Pack`.
   - Autres pièces : `Compatible`, `Origine / Service Pack`.
4. **Moteur de tarification configurable (HT → TTC)** :
   - Prix fournisseurs saisis en **HT**, conversion **TTC** configurable (TVA 20 % par défaut).
   - Tranches de prix & catégories de pièces éditables, calibrées initialement sur :
     - `15 € HT` (LCD premier prix) → `40 € TTC` client
     - `25 € HT` (OLED) → `70 € TTC` client
     - `100 € HT` (Original / Service Pack) → `140 € TTC` client
   - Arrondi intelligent configurable (`5 €`, `9 €`, `5 € supérieur`, `exact`).
5. **Interface 100 % en français**, conçue pour la vitesse au comptoir (raccourcis clavier, mode affichage client masquant les coûts d'achat, copie devis SMS/WhatsApp).
6. **Application web locale** : exécutée sur le PC/Mac du comptoir, accessible sur le réseau local (tablettes, téléphones), avec sessions B2B stockées uniquement en local.

## Fournisseurs B2B configurés (v1)
1. **DeshGSM** — `https://deshgsm.com/` (Shopify)
2. **Utopya** — `https://www.utopya.fr/` (Magento 2)
3. **Tout-Pour-Phone** — `https://www.tout-pour-phone.com/` (PrestaShop)
4. **Mobilax** — `https://www.mobilax.fr/` (B2B)
5. **LCD-Phone** — `https://lcd-phone.com/` (Magento 2)
6. **World-Mobile** — `https://world-mobile.fr/` (B2B)

## Architecture technique
- **Backend** : Python 3.12 + FastAPI + Uvicorn + SQLite + Server-Sent Events (SSE) + `urllib3` (requêtes HTTP parallèles rapides) + Playwright (connexion B2B interactive locale optionnelle).
- **Frontend** : HTML5 + Vanilla CSS + JavaScript ES6 (zéro étape de build, chargement instantané, typographie tabulaire).
- **Stockage local** : SQLite (`data/repair_price.db`) + sessions cookies locales (`data/sessions/`, hors git, permissions restreintes `0600`).
