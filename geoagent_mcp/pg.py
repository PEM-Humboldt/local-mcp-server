"""Acceso a la base PostgreSQL/PostGIS opcional (PG_DSN).

Utilidades compartidas por las tools de Postgres (`tools/postgres.py`) y por
la conexión DuckDB cuando una consulta cruza Postgres con los parquet H3.
"""
import re

import pandas as pd
import psycopg

from . import config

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
    if config.PG_DSN:
        try:
            pwd = psycopg.conninfo.conninfo_to_dict(config.PG_DSN).get("password")
        except Exception:
            pwd = None
        text = text.replace(config.PG_DSN, "<PG_DSN>")
        if pwd:
            text = text.replace(str(pwd), "***")
    return text


def get_pg_connection() -> psycopg.Connection:
    """Conexión nueva por request, en solo lectura y con timeout. El rol de
    PG_DSN debe tener solo SELECT."""
    if not config.PG_DSN:
        raise RuntimeError("Este servidor no tiene base Postgres configurada (PG_DSN).")
    return psycopg.connect(
        config.PG_DSN,
        connect_timeout=5,
        options=f"-c statement_timeout={config.PG_TIMEOUT_MS} -c default_transaction_read_only=on",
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
