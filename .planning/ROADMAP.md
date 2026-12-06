# Roadmap — STATION M Devis Rapide

## Phase 1 : Noyau données, classification & moteur de prix
- [x] Base SQLite (`backend/db.py`) : tables `suppliers`, `pricing_rules`, `settings`, `price_cache`, `search_history` + seed initial des 6 fournisseurs et règles calibrées.
- [x] Parseur de requête & classifieur de qualité (`backend/classifier.py`) : extraction modèle/pièce, filtrage strict des variantes, exclusion des accessoires, classification multi-niveaux (LCD/Incell, OLED, ReLife/Pulled, Original/Service Pack, Batteries).
- [x] Moteur de calcul tarifaire (`backend/pricing.py`) : médiane HT, min/max, TVA HT→TTC, tranches par catégorie/qualité, arrondi intelligent, calcul de marge.

## Phase 2 : Connecteurs fournisseurs B2B & Streaming SSE
- [x] Architecture d'adaptateurs asynchrones (`backend/suppliers/`) avec gestion des sessions/cookies locaux et timeouts courts.
- [x] Adaptateurs dédiés pour DeshGSM, Utopya, Tout-Pour-Phone, Mobilax, LCD-Phone, World-Mobile + import CSV catalogue.
- [x] Orchestrateur streaming (`backend/search_engine.py`) : émission immédiate du cache SQLite puis stream SSE progressif fournisseur par fournisseur dès réception (`asyncio.as_completed`).
- [x] Mode Démo réaliste (latences échelonnées) pour tester le flux streaming sans comptes B2B connectés.
- [x] API FastAPI (`backend/main.py`) : SSE `/api/search/stream`, gestion fournisseurs/cookies/login navigateur, CRUD règles de prix + simulateur, cache & historique.

## Phase 3 : Interface comptoir 100 % française
- [x] Design system haute lisibilité atelier (`frontend/styles.css`) + layout réactif (`frontend/index.html`).
- [x] Logique streaming temps réel (`frontend/app.js`) : recherche instantanée, barre d'état fournisseurs live, cartes qualité avec recalcul animé, mode Affichage Client, copie devis WhatsApp/SMS, gestion fournisseurs & règles de prix.

## Phase 4 : Vérification & Documentation
- [x] Tests unitaires & d'intégration (`tests/test_core.py`) : classifieur, moteur de prix (validation exacte 15€→40€, 25€→70€, 100€→140€), cache SQLite, endpoint SSE streaming.
- [x] Vérification visuelle & fonctionnelle de l'application en direct.
- [x] Script de lancement simple (`start.sh` + `README.md` en français) pour exécution locale en boutique.
