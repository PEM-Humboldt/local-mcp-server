"""Tools de la base PostgreSQL/PostGIS opcional.

Solo se registran en el servidor si PG_DSN está definido; sin él, el
servidor funciona igual pero sin estas tres tools.
"""
import re

import psycopg
from psycopg import sql as pgsql

from .. import config
from ..pg import PG_CELL_MAX, get_pg_connection, pg_markdown, pg_relations, redact
from ..server import mcp

_PG_ROW_LIMIT = 50
_PG_SAMPLE_COLS = 12
_PG_OUT_MAX = 20000


def list_pg_tables() -> str:
    """Lista las tablas y vistas de la base PostgreSQL/PostGIS de este
    servidor: tipo, filas aproximadas, columnas de geometría y notas de
    dominio (qué tabla usar para cada tipo de pregunta). Llama esto primero,
    antes de escribir SQL para query_pg.
    NO confundir con list_local_datasets (parquet H3, tool `query`) ni con el
    catálogo STAC del mapa: son tres catálogos distintos."""
    try:
        with get_pg_connection() as con:
            rels = pg_relations(con)
    except Exception as e:
        return f"Error conectando a Postgres: {redact(e)}"
    if not rels:
        return "La base Postgres no tiene tablas legibles en el esquema public."
    lines = ["Tablas Postgres (esquema public). Los nombres con mayúsculas van entre comillas dobles en SQL.\n"]
    for name, r in rels.items():
        parts = [f"- **{name}** ({r['kind']})",
                 f"~{r['rows']:,} filas" if r["rows"] >= 0 else "filas sin estimar"]
        if r["geom"]:
            parts.append(f"geometría: {r['geom']}")
        if not r["populated"]:
            parts.append("SIN POBLAR — todavía no se puede consultar")
        if r["comment"]:
            parts.append(r["comment"])
        lines.append(" — ".join(parts))
    out = "\n".join(lines)
    if config.PG_GUIDE.is_file():
        out += "\n\n" + config.PG_GUIDE.read_text()
    return out


def get_pg_schema(table: str) -> str:
    """Muestra el nombre exacto para SQL, las columnas/tipos, las geometrías,
    los ÍNDICES y una muestra de 3 filas de una tabla/vista de la base
    Postgres. Usa el nombre exacto devuelto por list_pg_tables. Llama esto
    antes de escribir SQL para query_pg: filtrar por columnas indexadas es lo
    que hace rápida una consulta sobre tablas de millones de filas."""
    try:
        with get_pg_connection() as con:
            rels = pg_relations(con)
            if table not in rels:
                return f"Tabla desconocida: '{table}'. Disponibles: {', '.join(rels) or '(ninguna)'}"
            r = rels[table]
            ident = pgsql.Identifier("public", table)
            cols = con.execute("""
                SELECT a.attname, format_type(a.atttypid, a.atttypmod),
                       col_description(a.attrelid, a.attnum)
                FROM pg_attribute a
                WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped
                ORDER BY a.attnum
            """, [r["oid"]]).fetchall()
            # Solo la parte "USING método (columnas)"; DISTINCT porque una tabla
            # puede tener índices duplicados con otro nombre.
            idx = con.execute("""
                SELECT DISTINCT i.indisunique,
                       substring(pg_get_indexdef(i.indexrelid) FROM 'USING (.*)$') AS d
                FROM pg_index i WHERE i.indrelid = %s ORDER BY d
            """, [r["oid"]]).fetchall()

            rows_txt = f"~{r['rows']:,} filas" if r["rows"] >= 0 else "filas sin estimar"
            out = [f"### {table} ({r['kind']}, {rows_txt})",
                   f"Nombre exacto para SQL: `{r['ref']}`"]
            if r["comment"]:
                out.append(r["comment"])
            out.append("\nColumnas:")
            out += [f"- `{c}` ({t})" + (f" — {d}" if d else "") for c, t, d in cols]
            if r["geom"]:
                out.append(
                    f"\nGeometría: {r['geom']}. Para verla usa ST_AsText/ST_AsGeoJSON; para "
                    "cruces espaciales ST_Intersects/ST_Contains (usan el índice GiST); área "
                    "en m² con ST_Area(geom::geography)."
                )
            if idx:
                out.append("\nÍndices (filtra/une por estas columnas para consultas rápidas):")
                for unique, d in idx:
                    out.append(f"- {'UNIQUE ' if unique else ''}{d}")
            else:
                out.append("\nSin índices: en tablas grandes evita filtros que obliguen a leerla completa.")

            if not r["populated"]:
                out.append("\nVista materializada SIN POBLAR — todavía no se puede consultar.")
                return "\n".join(out)
            plain = [c for c, t, _ in cols if not t.startswith(("geometry", "geography"))]
            shown = plain[:_PG_SAMPLE_COLS]
            sample_sql = pgsql.SQL("SELECT {} FROM {} LIMIT 3").format(
                pgsql.SQL(", ").join(map(pgsql.Identifier, shown)), ident)
            with con.cursor() as cur:
                cur.execute(sample_sql)
                sample = cur.fetchall()
                if sample:
                    note = (f", primeras {len(shown)} de {len(plain)} columnas"
                            if len(shown) < len(plain) else "")
                    out.append(f"\nMuestra (3 filas, sin geometría{note}):\n" + pg_markdown(cur, sample))
    except Exception as e:
        return f"Error Postgres: {redact(e)}"
    return "\n".join(out)


def query_pg(sql_query: str) -> str:
    """El docstring real (descripción del tool para el LLM) se arma más
    abajo, para poder inyectar PG_TIMEOUT_MS."""
    stmt = sql_query.strip().rstrip(";").strip()
    if not re.match(r"(select|with|values|table|\()", stmt, re.IGNORECASE):
        return "Error SQL (Postgres): query_pg solo acepta consultas de lectura (SELECT o WITH ... SELECT)."
    try:
        with get_pg_connection() as con, con.cursor(name="mcp_query") as cur:
            cur.execute(stmt)
            rows = cur.fetchmany(_PG_ROW_LIMIT + 1)
            md = pg_markdown(cur, rows[:_PG_ROW_LIMIT]) if rows else None
    except psycopg.errors.QueryCanceled:
        return (
            f"Error SQL (Postgres): la consulta superó el límite de {config.PG_TIMEOUT_MS // 1000}s y se "
            "canceló. Usa las tablas/vistas de resumen si existen, o filtra por columnas "
            "indexadas (get_pg_schema las lista)."
        )
    except Exception as e:
        return f"Error SQL (Postgres): {redact(e)}"
    if md is None:
        return "Sin resultados."
    if len(md) > _PG_OUT_MAX:
        md = md[:_PG_OUT_MAX] + (
            f"\n\n[Resultado recortado a {_PG_OUT_MAX} caracteres: selecciona solo las "
            "columnas necesarias en vez de SELECT *.]"
        )
    if len(rows) > _PG_ROW_LIMIT:
        md += (
            f"\n\nMostrando solo las primeras {_PG_ROW_LIMIT} filas — es una vista previa, "
            "no el conteo real. Usa COUNT/SUM/AVG para totales."
        )
    return md


query_pg.__doc__ = f"""
Ejecuta SQL PostgreSQL/PostGIS de SOLO LECTURA sobre la base Postgres de este
servidor (no sobre los parquet H3 — esos van por el tool `query`).

ANTES de escribir SQL:
1. Llama list_pg_tables: tablas, tamaño aproximado y notas de qué tabla usar.
2. Llama get_pg_schema(tabla): nombre exacto, columnas, índices y muestra.
   Nunca adivines nombres de tabla, columna ni valores codificados.

Reglas:
- Una sola sentencia SELECT (o WITH ... SELECT). La sesión es de solo lectura.
- Nombres con mayúsculas van entre comillas dobles: "RESGUARDOS", "DESCRIP".
- Tablas de millones de filas: filtra por columnas indexadas y agrega
  (COUNT/SUM/GROUP BY); si hay tablas/vistas de resumen precalculadas,
  úsalas primero. Cada consulta tiene un límite de {config.PG_TIMEOUT_MS // 1000}s.
- Devuelve como máximo {_PG_ROW_LIMIT} filas (vista previa) — para totales usa COUNT/SUM.
- Aquí SÍ hay PostGIS: ST_Intersects/ST_Contains/ST_DWithin, y área en m² con
  ST_Area(geom::geography). No selecciones la columna geom cruda (usa
  ST_AsText/ST_AsGeoJSON u omítela); textos de más de {PG_CELL_MAX} caracteres se recortan.
- Para cruzar Postgres con los parquet H3, o para pintar resultados como
  hexágonos (register_hex_tiles), usa el tool `query` con
  postgres_query('pg', '<sql postgres>').
"""

if config.PG_DSN:
    mcp.tool()(list_pg_tables)
    mcp.tool()(get_pg_schema)
    mcp.tool(name="query_pg", description=query_pg.__doc__)(query_pg)
