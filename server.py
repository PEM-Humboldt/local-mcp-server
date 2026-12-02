"""Servidor MCP local de geo-agent: SQL DuckDB sobre datos indexados en H3
(+ base PostgreSQL/PostGIS opcional).

Uso (desde la raíz del repositorio, con el ambiente activado):

    python server.py            # → http://127.0.0.1:8001/mcp

Este archivo tiene la infraestructura: configuración, instancia MCP,
conexiones a DuckDB y Postgres, prompt y arranque HTTP. Las tools (lo que el
agente puede hacer) están en `tools.py`.

Configuración: variables de entorno o archivo `.env` (ver `.env.example`).
Los datos se preparan aparte con los scripts de `etl/`.
"""
import os
import re
from pathlib import Path

import duckdb
import pandas as pd
import psycopg
import uvicorn
from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP
from starlette.middleware.cors import CORSMiddleware
from starlette.routing import Route

# ============================================================================
# CONFIGURACIÓN (variables de entorno / .env)
# ============================================================================
# Configuración del servidor, leída de variables de entorno.
#
# Si existe un archivo `.env` en la raíz del repositorio se carga
# automáticamente (ver `.env.example`). Las variables ya definidas en el
# entorno tienen prioridad sobre las del `.env`.

# Raíz del repositorio (carpeta que contiene este archivo).
PROJECT_ROOT = Path(__file__).resolve().parent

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


# ============================================================================
# INSTANCIA MCP
# ============================================================================
mcp = FastMCP("local-duckdb-geo", stateless_http=True)


# ============================================================================
# POSTGRES (opcional): conexión y utilidades
# ============================================================================
# Acceso a la base PostgreSQL/PostGIS opcional (PG_DSN).
#
# Utilidades compartidas por las tools de Postgres (tools.py) y por
# la conexión DuckDB cuando una consulta cruza Postgres con los parquet H3.

_PG_KINDS = {"r": "tabla", "p": "tabla", "v": "vista", "m": "vista materializada"}
# Tablas/vistas internas de PostGIS, sin valor para el análisis.
_PG_HIDDEN = {"spatial_ref_sys", "geometry_columns", "geography_columns"}
PG_CELL_MAX = 300

# Una consulta DuckDB "toca" Postgres solo si referencia el catálogo adjunto
# `pg` (pg.public.tabla) o la función postgres_query('pg', ...).
_PG_REF_RE = re.compile(r"\bpg\s*\.|\bpostgres_query\s*\(", re.IGNORECASE)


def mentions_pg(sql: str) -> bool:
    return bool(_PG_REF_RE.search(sql or ""))


def redact(msg) -> str:
    """Quita la contraseña de PG_DSN de cualquier texto que vuelva al LLM."""
    text = str(msg)
    if PG_DSN:
        try:
            pwd = psycopg.conninfo.conninfo_to_dict(PG_DSN).get("password")
        except Exception:
            pwd = None
        text = text.replace(PG_DSN, "<PG_DSN>")
        if pwd:
            text = text.replace(str(pwd), "***")
    return text


def get_pg_connection() -> psycopg.Connection:
    """Conexión nueva por request, en solo lectura y con timeout. El rol de
    PG_DSN debe tener solo SELECT."""
    if not PG_DSN:
        raise RuntimeError("Este servidor no tiene base Postgres configurada (PG_DSN).")
    return psycopg.connect(
        PG_DSN,
        connect_timeout=5,
        options=f"-c statement_timeout={PG_TIMEOUT_MS} -c default_transaction_read_only=on",
    )


def pg_relations(con: psycopg.Connection) -> dict[str, dict]:
    """Tablas/vistas del esquema public que el rol puede leer. Usa solo el
    catálogo (reltuples = conteo estimado): nada de COUNT(*) sobre tablas
    de millones de filas, y ningún lock sobre las tablas."""
    rows = con.execute("""
        SELECT c.oid, c.relname, format('%I.%I', n.nspname, c.relname),
               c.relkind, c.reltuples::bigint, c.relispopulated,
               obj_description(c.oid, 'pg_class'),
               (SELECT string_agg(format('%s %s(SRID %s)', g.f_geometry_column, g.type, g.srid), ', ')
                  FROM geometry_columns g
                 WHERE g.f_table_schema = 'public' AND g.f_table_name = c.relname)
        FROM pg_class c
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm')
          AND has_table_privilege(c.oid, 'SELECT')
        ORDER BY c.relname
    """).fetchall()
    return {
        name: {"oid": oid, "ref": ref, "kind": _PG_KINDS[kind], "rows": n,
               "populated": populated, "comment": comment, "geom": geom}
        for oid, name, ref, kind, n, populated, comment, geom in rows
        if name not in _PG_HIDDEN
    }


def pg_markdown(cur, rows) -> str:
    """Filas de un cursor psycopg → markdown, recortando textos largos
    (geometrías crudas, GeoJSON) para no inundar el contexto del LLM."""
    df = pd.DataFrame(rows, columns=[d.name for d in cur.description])
    df = df.map(lambda v: v[:PG_CELL_MAX] + "…" if isinstance(v, str) and len(v) > PG_CELL_MAX else v)
    return df.to_markdown(index=False)


# ============================================================================
# DUCKDB: conexiones y datasets parquet
# ============================================================================
# DuckDB: conexiones y descubrimiento de los datasets parquet locales.

def get_connection(attach_pg: bool = False) -> duckdb.DuckDBPyConnection:
    """Conexión nueva y aislada por request — nada de estado entre queries.
    Con attach_pg=True adjunta además la base Postgres (solo lectura) como
    catálogo `pg`; solo se pide cuando el SQL la menciona, así las consultas
    sobre parquet no dependen de que Postgres esté arriba."""
    con = duckdb.connect(":memory:")
    con.execute("INSTALL h3 FROM community; LOAD h3;")
    con.execute("INSTALL spatial; LOAD spatial;")
    if attach_pg:
        if not PG_DSN:
            con.close()
            raise RuntimeError("Este servidor no tiene base Postgres configurada (PG_DSN).")
        try:
            con.execute("INSTALL postgres; LOAD postgres;")
            # ATTACH no admite parámetros preparados: se escapa la comilla simple.
            dsn = PG_DSN.replace("'", "''")
            con.execute(f"ATTACH '{dsn}' AS pg (TYPE postgres, READ_ONLY)")
        except Exception as e:
            con.close()
            raise RuntimeError(f"No se pudo adjuntar Postgres: {redact(e)}") from None
    return con


def discover_datasets() -> dict[str, Path]:
    """{nombre_sin_extension: ruta} de todos los .parquet bajo DATA_DIR."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return {p.stem: p for p in sorted(DATA_DIR.rglob("*.parquet"))}


def unknown_dataset_msg(dataset_id: str, datasets: dict) -> str:
    return f"Dataset desconocido: '{dataset_id}'. Disponibles: {', '.join(datasets) or '(ninguno)'}"


def columns_of(con: duckdb.DuckDBPyConnection, path: Path) -> list[str]:
    return [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path}')").fetchall()]


# ============================================================================
# PROMPT MCP: geospatial-analyst
# ============================================================================
# Prompts MCP: instrucciones reutilizables que el cliente puede pedirle al
# servidor (a diferencia de las tools, no ejecutan nada).

@mcp.prompt("geospatial-analyst")
def analyst_persona() -> str:
    text = (
        "Eres un analista geoespacial. Antes de cualquier consulta SQL, llama "
        "list_local_datasets y get_local_schema para conocer los datasets y sus rutas "
        "exactas. Usa las funciones H3 de DuckDB para operaciones espaciales "
        "(nunca ST_Intersects/ST_Within sobre datos ya indexados en hex). "
        "Reporta siempre áreas en km², nunca conteos de hex crudos.\n\n"
        "Para tareas comunes usa los tools dedicados en vez de escribir el SQL a mano: "
        "compute_area (área correcta, nunca SUM de una columna de área cruda), "
        "summarize_by_category (conteo/área/% por categoría, con máscara SEMI JOIN opcional), "
        "join_datasets_by_h3 (cruce entre dos datasets, resolución elegida automáticamente), "
        "register_hex_tiles + get_hex_tile_status (visualizar un agregado SQL como capa "
        "de hexágonos en el mapa, vía el tool del mapa add_hex_tile_layer)."
    )
    if PG_DSN:
        text += (
            "\n\nAdemás hay una base PostgreSQL/PostGIS (catálogo aparte de los parquet H3). "
            "Para preguntas sobre sus datos, la regla de arriba se reemplaza por: llama "
            "list_pg_tables (incluye notas de qué tabla usar) y get_pg_schema(tabla) antes de "
            "escribir SQL, y ejecútalo con query_pg (PostGIS nativo — ahí sí van ST_Intersects/"
            "ST_Contains sobre la columna geom). Prefiere las tablas/vistas de resumen y las "
            "columnas indexadas: hay tablas de millones de filas. Solo para cruzar Postgres con "
            "los parquet H3, o para pintarlo como hexágonos con register_hex_tiles, usa `query` "
            "con postgres_query('pg', '<sql postgres>')."
        )
    return text


# ============================================================================
# ARRANQUE: app HTTP (/mcp + /tiles + CORS)
# ============================================================================

def build_app():
    from tools import serve_tile  # importar tools.py registra todas las tools

    app = mcp.streamable_http_app()
    app.router.redirect_slashes = False
    app.router.routes.append(Route("/tiles/{name}", serve_tile))
    # geo-agent-LIB corre en el navegador (p. ej. http://localhost:8000) y le
    # pega a este servidor por fetch() — sin estas cabeceras, el preflight
    # OPTIONS que manda el navegador recibe 405 y la petición real nunca sale.
    return CORSMiddleware(
        app,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )


def _print_startup_summary() -> None:
    datasets = discover_datasets()
    TILES_DIR.mkdir(parents=True, exist_ok=True)
    print(f"DATA_DIR: {DATA_DIR}")
    print(f"TILES_DIR: {TILES_DIR}")
    print(f"Datasets encontrados: {len(datasets)} → {list(datasets)}")
    if PG_DSN:
        try:
            with get_pg_connection() as pg_con:
                print(f"Postgres: conectado, {len(pg_relations(pg_con))} tablas/vistas legibles")
        except Exception as e:
            print(f"Postgres: NO disponible ({redact(e)})")
    else:
        print("Postgres: deshabilitado (PG_DSN no definido)")
    print(f"Sirviendo MCP en http://{HOST}:{PORT}/mcp")


def main() -> None:
    _print_startup_summary()
    uvicorn.run(build_app(), host=HOST, port=PORT)


if __name__ == "__main__":
    # Con `python server.py` este archivo corre como `__main__`, pero tools.py
    # hace `from server import mcp`, que lo carga de nuevo como módulo `server`
    # (otra copia, con su propia instancia `mcp`). Para que las tools y el
    # arranque usen la MISMA instancia, se arranca desde el módulo `server`.
    # No reemplazar por una llamada directa a main().
    import server

    server.main()
