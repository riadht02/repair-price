# Catalogues de secours et audit de recherche

Chaque capture complète comporte un fichier `<fournisseur>.csv` et un reçu `<fournisseur>.snapshot.json` avec sa date, son nombre de lignes, son encodage, ses colonnes et son empreinte SHA-256. Les tarifs et stocks sont ceux du compte professionnel à la date de capture.

Les six comptes de cet atelier sont `lcd_phone`, `deshgsm`, `utopya`, `mobilax`, `tout_pour_phone` et `axesspop`. Connecter les comptes dans l’onglet **Fournisseurs** de STATION M. Les sessions restent dans le stockage local de l’application.

## Capturer une fois

Déposer un CSV complet dans ce dossier sous le nom du fournisseur puis lancer `python -m tools.catalog_snapshots`. Pour importer un bordereau depuis un autre emplacement, indiquer son chemin ou son URL HTTPS dans un fichier local `test_snapshots/sources.json`. Le champ facultatif `expected_rows` permet de vérifier le total annoncé par le fournisseur. Les valeurs ci-dessous illustrent le format.

```json
{
  "mobilax": {
    "source": "C:/exports/mobilax.csv",
    "expected_rows": 1234,
    "encoding": "utf-8-sig",
    "columns": {"title": "Désignation", "price": "Prix net HT", "stock": "Disponibilité"}
  }
}
```

Le fichier source doit identifier les prix en euros HT. Les noms de colonnes usuels sont reconnus automatiquement. Les correspondances facultatives sont `title`, `price`, `stock`, `sku`, `url`, `brand` et `model`. Toutes les colonnes du fichier source sont conservées sur disque. Un flux HTTPS reçoit la session enregistrée uniquement sur le domaine exact du fournisseur.

```powershell
python -m tools.catalog_snapshots test_snapshots/sources.json
```

Quand le fournisseur autorise la lecture de ses pages catalogue et affiche les tarifs du compte sur ces pages, les lecteurs LCD‑Phone, DeshGSM et AxessPOP acceptent aussi `listing_urls` (liste d’URL de départ couvrant le catalogue), `expected_rows` et `delay_seconds`. Ils suivent les liens « suivant », en série, avec cinq secondes par défaut entre les pages. Un point de reprise SQLite enregistre chaque page terminée. Une capture incomplète reste hors de l’application. Une capture déjà validée est vérifiée localement à la relance. Utiliser un nouveau dossier avec `--directory` pour une nouvelle édition.

Pour Mobilax, Tout‑Pour‑Phone et Utopya, utiliser un flux ou un fichier de tarifs professionnels fourni pour le compte. Tout‑Pour‑Phone affiche aussi des tarifs publics dans son index de recherche. Utopya précise que les exports catalogue ne font pas partie de son offre standard. DeshGSM demande une autorisation écrite pour extraire le contenu du site. [FAQ Utopya](https://www.utopya.fr/faq/commande-et-paiement/) · [Conditions DeshGSM, article 4](https://deshgsm.com/pages/conditions-d-utilisation)

## Chercher et chiffrer

STATION M consulte la capture vérifiée si la session est déconnectée, refusée ou en pause. L’application construit à la demande une base SQLite dans `.index/`, puis la rouvre en lecture seule pour les recherches suivantes. L’écran comptoir indique la date du prix et du stock et propose « Se connecter » si la session est déconnectée. La recherche et les devis en ligne gardent leurs connecteurs habituels. La variable `REPAIR_PRICE_SNAPSHOT_DIR` permet au service Windows de lire une autre édition des catalogues.

## Rejouer le benchmark

```powershell
python -m tools.audit_supplier_search --iteration 1
python -m tools.audit_supplier_search --iteration 2 --fixes "Correction des suffixes de variante"
```

L’audit exige une capture complète pour chaque fournisseur du périmètre. Une campagne ciblée peut préciser `--suppliers lcd_phone axesspop`. Le moteur de recherche s’exécute sur les index SQLite locaux. La référence indépendante parcourt les lignes brutes, détermine la pièce et le modèle par expressions régulières et conserve le numéro de chaque ligne de données, à partir de 1. Les requêtes couvrent aussi les accessoires, les variantes inexistantes et les graphies concurrentes. Le fichier `tests/fixtures/phone_families.tsv` décrit les modèles du panel. [Modèles iPhone](https://support.apple.com/fr-fr/108044) · [Dates de sortie Pixel](https://support.google.com/pixelphone/answer/15738422) · [Gamme Galaxy](https://www.samsung.com/sg/smartphones/compare/) · [Redmi Note 13 Pro+ 5G](https://www.mi.com/in/product/redmi-note-13-pro-plus-5g/specs/)

Chaque exécution conserve `summary.json` et `queries.jsonl` dans `reports/`. Chaque résultat indique la ligne, le SKU, le titre, le prix, le rang et la décision binaire du moteur. Celui-ci trie les correspondances exactes par prix HT, puis par ordre du CSV. Le taux de faux négatifs vaut `FN / nombre de lignes attendues, cumulé sur les requêtes`. Le seuil exige moins de 2 % de faux négatifs et zéro faux positif. Une campagne sans correspondances de référence pour un fournisseur échoue.

Les listes de compatibilité abrégées, les références matérielles seules et les intitulés ambigus demandent une vérification métier. Pour corriger une étiquette de référence, créer `labels.csv` avec les colonnes `sha256,row,part,models`. Utiliser l’empreinte du catalogue, le numéro de ligne, la pièce (`screen`, `battery`, `back`, `port`, `camera` ou `accessory`) et les noms exacts du panel séparés par `|`. Après révision, relancer les versions à comparer sur les mêmes étiquettes.
