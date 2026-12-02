"""Punto de entrada: `python -m geoagent_mcp` (o el comando `geoagent-mcp`).

Arma la app HTTP (endpoint MCP en /mcp + ruta /tiles/<hash>.geojson + CORS)
y la sirve con uvicorn.
"""
import uvicorn
from starlette.middleware.cors import CORSMiddleware
from starlette.routing import Route

from . import config, prompts, tools  # noqa: F401  (importar = registrar tools/prompts)
from .db import discover_datasets
from .pg import get_pg_connection, pg_relations, redact
from .server import mcp
from .tools.hex_tiles import serve_tile


def build_app():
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
    config.TILES_DIR.mkdir(parents=True, exist_ok=True)
    print(f"DATA_DIR: {config.DATA_DIR}")
    print(f"TILES_DIR: {config.TILES_DIR}")
    print(f"Datasets encontrados: {len(datasets)} → {list(datasets)}")
    if config.PG_DSN:
        try:
            with get_pg_connection() as pg_con:
                print(f"Postgres: conectado, {len(pg_relations(pg_con))} tablas/vistas legibles")
        except Exception as e:
            print(f"Postgres: NO disponible ({redact(e)})")
    else:
        print("Postgres: deshabilitado (PG_DSN no definido)")
    print(f"Sirviendo MCP en http://{config.HOST}:{config.PORT}/mcp")


def main() -> None:
    _print_startup_summary()
    uvicorn.run(build_app(), host=config.HOST, port=config.PORT)


if __name__ == "__main__":
    main()
