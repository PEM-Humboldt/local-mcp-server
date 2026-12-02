"""Prompts MCP: instrucciones reutilizables que el cliente puede pedirle al
servidor (a diferencia de las tools, no ejecutan nada)."""
from . import config
from .server import mcp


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
    if config.PG_DSN:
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
