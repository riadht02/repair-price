#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

echo "=================================================="
echo "  STATION M — Devis Rapide (Atelier Réparation)"
echo "=================================================="
echo ""

if ! command -v python3 >/dev/null 2>&1; then
  echo "[ERREUR] Python 3 est introuvable. Installez Python 3 depuis https://www.python.org/downloads/"
  read -r -p "Appuyez sur Entrée pour fermer..."
  exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "[1/2] Création de l'environnement virtuel local (.venv)..."
  python3 -m venv .venv
  echo "[2/2] Installation des dépendances (premier lancement uniquement)..."
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/pip install -r requirements.txt
fi

exec .venv/bin/python run_local.py
