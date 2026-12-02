"""Configuración del servidor, leída de variables de entorno.

Si existe un archivo `.env` en la raíz del repositorio se carga
automáticamente (ver `.env.example`). Las variables ya definidas en el
entorno tienen prioridad sobre las del `.env`.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Raíz del repositorio (carpeta que contiene geoagent_mcp/).
PROJECT_ROOT = Path(__file__).resolve().parent.parent

load_dotenv(PROJECT_ROOT / ".env")

# --- Datos locales (parquet H3) -------------------------------------------
DATA_DIR = Path(os.environ.get("DATA_DIR") or PROJECT_ROOT / "data").resolve()
TILES_DIR = Path(os.environ.get("TILES_DIR") or PROJECT_ROOT / "tiles").resolve()

# --- Red ------------------------------------------------------------------
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8001"))
# URL con la que el NAVEGADOR alcanza este servidor. Se usa para construir
# las URLs de /tiles/<hash>.geojson que devuelve register_hex_tiles.
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or f"http://127.0.0.1:{PORT}").rstrip("/")

# --- Postgres (opcional) --------------------------------------------------
# Si PG_DSN no está definido, las tools *_pg no se registran.
PG_DSN = os.environ.get("PG_DSN") or None
PG_TIMEOUT_MS = int(os.environ.get("PG_TIMEOUT_MS", "60000"))
PG_GUIDE = Path(os.environ.get("PG_GUIDE") or PROJECT_ROOT / "pg-guide.md")
