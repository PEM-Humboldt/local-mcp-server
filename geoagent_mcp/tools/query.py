"""Tool `query`: SQL DuckDB libre sobre los parquet H3 (y, si hay PG_DSN,
cruces con Postgres vía postgres_query('pg', ...))."""
from .. import config
from ..db import discover_datasets, get_connection
from ..pg import mentions_pg, redact
from ..server import mcp

_PREVIEW_ROWS = 50


def query(sql_query: str) -> str:
    """El docstring real (usado como descripción del tool para el LLM) se
    arma más abajo, para poder inyectar DATA_DIR dinámicamente."""
    try:
        con = get_connection(attach_pg=mentions_pg(sql_query))
        result = con.sql(sql_query)
        if result is None:
            con.close()
            return "Comando ejecutado correctamente."

        df = result.limit(_PREVIEW_ROWS + 1).df()
        con.close()
        if df.empty:
            return "Sin resultados."
        truncated = len(df) > _PREVIEW_ROWS
        md = df.head(_PREVIEW_ROWS).to_markdown(index=False)
        if truncated:
            md += (
                f"\n\nMostrando solo las primeras {_PREVIEW_ROWS} filas — es una vista previa, "
                "no el conteo real. Usa COUNT/SUM/AVG para totales."
            )
        return md
    except Exception as e:
        return f"Error SQL: {redact(e)}"


query.__doc__ = f"""
Ejecuta SQL DuckDB sobre los datasets locales indexados en H3.

ANTES de escribir SQL:
1. Llama list_local_datasets para ver qué datasets existen.
2. Llama get_local_schema(dataset_id) para obtener la ruta EXACTA y las columnas.
3. Usa siempre `read_parquet('<ruta exacta devuelta por get_local_schema>')` —
   no existen tablas, y no debes adivinar ni modificar la ruta.
4. El `Collection ID` del catálogo STAC de la app (p. ej. "Coberturas") es solo
   para capas visuales del mapa — nunca lo pases como dataset_id aquí.

Datos disponibles ahora mismo en {config.DATA_DIR}:
{chr(10).join(f"- {p.stem}" for p in discover_datasets().values()) or "(ninguno todavía)"}

Funciones H3 útiles (extensión `h3` de DuckDB, ya cargada en cada conexión):
- h3_cell_to_parent(h, res) — celda padre en una resolución más gruesa
- h3_cell_to_lat(h) / h3_cell_to_lng(h) — coordenadas del centro de la celda
- h3_cell_area(h, 'km^2') — área exacta de una celda

Reglas de agregación:
- Nunca sumes columnas de área/porcentaje del dataset de origen directamente;
  si necesitas área, súmala como SUM(h3_cell_area(h8, 'km^2')) sobre celdas
  DISTINCT.
- Los datos raster ya vienen agregados por celda (una fila por hex) por
  tif_to_h3_parquet.py — no hace falta GROUP BY para eso, pero sí al cruzar
  (JOIN) dos datasets por columna hN.

Extensiones cargadas en cada conexión: h3, spatial.
"""

if config.PG_DSN:
    query.__doc__ += """
Base Postgres (solo lectura): este servidor también tiene una base PostgreSQL/
PostGIS — ver list_pg_tables / get_pg_schema. Para consultarla SOLA usa el tool
query_pg (SQL Postgres nativo, PostGIS, índices). Usa ESTE tool `query` solo
para CRUZAR Postgres con los parquet H3, envolviendo el SQL de Postgres en
postgres_query('pg', '<sql postgres>') — el filtro corre dentro de Postgres con
sus índices. Ej. conteo de puntos de Postgres por hexágono H3 (las comillas
simples dentro del SQL de Postgres se duplican):
  SELECT h3_latlng_to_cell(<col_lat>, <col_lon>, 8) AS h8, COUNT(*) n
  FROM postgres_query('pg', 'SELECT <col_lat>, <col_lon> FROM <tabla>
                             WHERE <col_indexada> = ''<valor>''')
  GROUP BY 1
Evita leer tablas grandes como pg.public.<tabla> directamente: DuckDB las
traería completas a memoria.
"""

mcp.tool(name="query", description=query.__doc__)(query)
