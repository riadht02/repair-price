# STATION M — Devis Rapide (Atelier Réparation)

Application web locale ultra-rapide en français pour établir un devis client en quelques secondes au comptoir, en interrogeant vos fournisseurs B2B en parallèle sans jamais bloquer l'affichage.

## Mode Service Windows (recommandé pour le PC comptoir — démarrage auto)
Pour que STATION M démarre automatiquement dès l'allumage du PC (sans fenêtre noire, avec redémarrage automatique en cas de crash et surveillance `/api/health`) :

1. **Décompressez** `station-m-repair-price.zip` dans un dossier fixe (ex. `C:\StationM\repair-price\`).
2. Double-cliquez sur **`Installer-Service-Windows.bat`** (acceptez la demande Administrateur) :
   - Installe le service Windows natif **`StationMDevisRapide`** en démarrage automatique (`auto`) avec reprise sur panne Windows (`5s / 10s / 30s`) + bascule automatique Tâche Système `ONSTART` si besoin.
   - Ouvre le Pare-feu Windows (port `8765`, réseau privé atelier) pour les tablettes/téléphones sur le Wi-Fi.
   - Crée le raccourci Bureau **`STATION M - Devis Rapide`**.
3. Utilitaires inclus :
   - **`Ouvrir-STATION-M.bat`** : ouvre instantanément l'interface dans le navigateur.
   - **`Statut-Service-Windows.bat`** : vérifie l'état du service, teste `/api/health`, affiche les logs (`data\logs\station-m-service.log`) et permet de redémarrer en 1 touche.
   - **`Desinstaller-Service-Windows.bat`** : supprime proprement le service sans toucher à vos données (`data\`).

## Lancement ponctuel (sans installer de service — Windows / macOS / Linux)
Prérequis : **Python 3.10+** installé ([python.org/downloads](https://www.python.org/downloads/) — sur Windows, cochez *"Add Python to PATH"*).

1. **Décompressez** l'archive `station-m-repair-price.zip`.
2. Lancez le script correspondant à votre ordinateur (le 1er lancement crée automatiquement `.venv` et installe les dépendances, puis ouvre le navigateur) :
   - **Windows** : double-cliquez sur **`Lancer-STATION-M.bat`**
   - **macOS** : double-cliquez sur **`Lancer-STATION-M.command`** *(si macOS demande confirmation au premier lancement : clic droit → Ouvrir)*
   - **Linux / Terminal** : `./start.sh`
3. L'application choisit automatiquement un port libre (par défaut **`8765`**, jamais en conflit avec le port `8080`), attend que le serveur soit prêt, puis s'ouvre automatiquement dans votre navigateur. Elle reste aussi accessible sur le Wi-Fi de la boutique (tablette/téléphone) à l'adresse affichée dans la fenêtre.

*(Optionnel, uniquement pour le bouton « Ouvrir Chromium » en lancement ponctuel : exécutez une fois `.venv/bin/playwright install chromium` sur Mac/Linux ou `.venv\Scripts\playwright.exe install chromium` sur Windows. En mode Service Windows, lancez `Connecter-Chrome-B2B.bat` sur le poste de la boutique.)*

## Reconnexion automatique des comptes B2B

STATION M lit le fichier local `mdp.xlsx` à la racine de l’application. Gardez les en-têtes **Fournisseur**, **Login** et **MDP**, avec une seule ligne par fournisseur et les mots de passe au format texte. Une modification enregistrée dans Excel est prise en compte pendant le fonctionnement de l’application.

En mode réel, STATION M surveille les comptes activés du classeur. Après un délai dépassé, il vérifie les tarifs avec la session existante. Si la connexion a expiré ou manque, il ouvre le formulaire officiel en arrière-plan avec Chrome, Edge ou Chromium et vérifie les prix avant d’enregistrer la nouvelle session. Un site indisponible est réessayé plus tard. Un formulaire refusé ou une double authentification nécessite une intervention dans Chrome. Le bouton **Déconnecter** suspend la reconnexion de ce compte jusqu’à la prochaine connexion manuelle.

### Connexion manuelle

1. Ouvrez l'onglet **Fournisseurs** (9 grossistes actifs par défaut : DeshGSM, Utopya, Tout-Pour-Phone, Mobilax, LCD-Phone, Pieces2Mobile, Jen's Mobiles, AxessPOP, France Access — plus 8 grossistes complémentaires préconfigurés en désactivé prêts à activer après création de compte : World iTech, SOSav, Brico-Phone, M-Électronique, Foneday, cPix, Horepa, MyPart).
2. Cliquez sur **Ouvrir Chrome et me connecter** et saisissez vos identifiants sur le site du fournisseur. Terminez la double authentification, affichez vos prix professionnels puis fermez la fenêtre. Station M vérifie la session avant de remplacer une connexion existante. Pour importer une connexion déjà ouverte, choisissez **Session Chrome existante**.
3. Le voyant vert indique que Station M a pu lire les tarifs. Pour un fournisseur public, il indique la disponibilité des prix publics. Une vérification indisponible laisse la session enregistrée. En cas de refus temporaire du fournisseur, Station M affiche la date de reprise possible. Vous pouvez continuer à utiliser les catalogues CSV pendant la pause.
4. **Vérifier maintenant** contrôle un seul fournisseur. **Vérifier toutes les sessions** lance une vérification manuelle des fournisseurs activés.

## Fonctionnalités
- **Saisie assistée en 3 étapes** : 1. Pièce (boutons radio + champ *Autre*) → 2. Marque → 3. Modèle avec auto-complétion instantanée (`↑` `↓` `Entrée`), filtrage strict des variantes et exclusion des accessoires.
- **Recherche et cache** — Pour une même pièce, un même modèle et un même mode, chaque fournisseur conserve ses offres une heure par défaut, réglable de 1 à 168 heures. Les réponses vides expirent après 15 minutes et les erreurs techniques après 2 minutes. Une lecture ne prolonge aucun délai. La recherche suivante interroge uniquement les sources expirées ou manquantes, dans le respect des pauses demandées par les fournisseurs.
- **Recherche progressive** — Si le libellé complet ne donne aucune offre, STATION M tente un libellé plus court selon le fournisseur. Le contrôle final reste strict sur le modèle. Pour les sources compatibles encore sans résultat, une seule requête complémentaire utilise une référence fabricant reconnue sur une offre d’origine, en privilégiant la plus fréquente et, à égalité, le noir. Les résultats trouvés par référence sont signalés dans le tableau.
- **Actualiser** lance une nouvelle recherche en ignorant le cache. Pendant la recherche, le bouton est désactivé. Après une actualisation manuelle, il affiche un décompte de cinq secondes. Les contrôles de session restent indépendants des recherches.
- **Qualité des écrans** — Les offres LCD / Incell, OLED compatibles, d’origine reconditionnées et d’origine neuves sont séparées. La mention OEM seule ne suffit pas. Les écrans sans confirmation figurent dans *Qualité à vérifier*, hors devis et hors historique des prix.
- **Pourquoi ce classement ?** Dans le détail des offres, ce bouton présente au technicien la source, les caractéristiques disponibles, le niveau de confiance et le motif du classement. La validation ou son annulation recalcule les gammes à partir des prix locaux. Les articles déjà au panier restent inchangés.
- **Lecture sélective des fiches** — STATION M exploite le titre et les badges de la liste, réutilise les fiches disponibles et consulte au plus deux fiches supplémentaires par fournisseur et par recherche en direct pour les offres ambiguës. Les caractéristiques explicites priment. Une référence contradictoire exige une vérification. La description peut préciser la technologie, le reconditionnement ou le montage sur châssis compatible. Une comparaison publicitaire avec un original ne certifie pas l’origine. Ces règles fonctionnent localement sans API d’IA.
- **Mémoire des produits** — Les caractéristiques et le texte utile de la description restent réutilisables 30 jours, les références fabricant 90 jours. Vider le cache des prix conserve ces données. La décision du technicien reste prioritaire jusqu’à son annulation ou à la détection d’un changement du titre, des badges ou du contenu extrait. Les changements sur le site sont détectés uniquement quand la liste ou la fiche est relue. Les prix et le stock peuvent évoluer sans annuler une validation.
- **Prix d’achat TTC** — STATION M conserve les tarifs TTC des fournisseurs et convertit une seule fois les prix HT avec la TVA configurée. Les relevés historiques antérieurs au passage au TTC utilisent ce taux pour leur affichage.
- **Tarif posé** — Pour chaque gamme, la médiane TTC retient le prix disponible le plus bas de chaque fournisseur. Les ruptures restent visibles et sont exclues de la médiane, du devis et des ajustements entre gammes. Le coefficient, le forfait et la marge minimale de la règle s’appliquent à l’achat TTC. Chaque réparation coûte au moins 40 € TTC. Le simulateur calcule une seule gamme.
- **Comparaison des gammes** — Le devis conserve au moins 5 € entre deux gammes chiffrées successives. En cas de conflit, il réduit d’abord le prix de la gamme inférieure dans la limite de sa marge minimale et de son arrondi, puis relève la gamme supérieure si nécessaire. Les prix fournisseurs restent inchangés. Le panier plafonne les remises pour respecter la somme des minimums des réparations. Les lignes libres restent indépendantes.
- **Conseil qualité-prix** — Parmi les gammes en stock à marge nette positive ou nulle, la meilleure valeur correspond au plus petit prix TTC divisé par le coefficient de qualité (1, 1,2, 1,4 puis 1,6). À égalité, la qualité supérieure l’emporte. Le conseil se recalcule après une modification manuelle. Il faut au moins deux gammes éligibles. Les offres à vérifier et les tarifs historiques ne sont jamais recommandés.
- **Mode Affichage Client** (touche `C`) : masque les coûts d'achat et marges pour tourner l'écran vers le client.
- **Copie devis SMS / WhatsApp** en 1 clic.
