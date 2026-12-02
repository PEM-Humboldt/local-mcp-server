"""Tools MCP que expone el servidor, agrupadas por tema.

Importar este paquete registra todas las tools en `geoagent_mcp.server.mcp`:

| Módulo        | Tools                                                     |
|---------------|-----------------------------------------------------------|
| catalog.py    | list_local_datasets, get_local_schema, get_stac_details   |
| query.py      | query                                                     |
| analysis.py   | compute_area, summarize_by_category, join_datasets_by_h3  |
| hex_tiles.py  | register_hex_tiles, get_hex_tile_status (+ ruta /tiles)   |
| postgres.py   | list_pg_tables, get_pg_schema, query_pg (solo con PG_DSN) |
"""
from . import analysis, catalog, hex_tiles, postgres, query  # noqa: F401
