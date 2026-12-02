"""DuckDB: conexiones y descubrimiento de los datasets parquet locales."""
from pathlib import Path

import duckdb

from . import config
from .pg import redact


def get_connection(attach_pg: bool = False) -> duckdb.DuckDBPyConnection:
    """Conexión nueva y aislada por request — nada de estado entre queries.
    Con attach_pg=True adjunta además la base Postgres (solo lectura) como
    catálogo `pg`; solo se pide cuando el SQL la menciona, así las consultas
    sobre parquet no dependen de que Postgres esté arriba."""
    con = duckdb.connect(":memory:")
    con.execute("INSTALL h3 FROM community; LOAD h3;")
    con.execute("INSTALL spatial; LOAD spatial;")
    if attach_pg:
        if not config.PG_DSN:
            con.close()
            raise RuntimeError("Este servidor no tiene base Postgres configurada (PG_DSN).")
        try:
            con.execute("INSTALL postgres; LOAD postgres;")
            # ATTACH no admite parámetros preparados: se escapa la comilla simple.
            dsn = config.PG_DSN.replace("'", "''")
            con.execute(f"ATTACH '{dsn}' AS pg (TYPE postgres, READ_ONLY)")
        except Exception as e:
            con.close()
            raise RuntimeError(f"No se pudo adjuntar Postgres: {redact(e)}") from None
    return con


def discover_datasets() -> dict[str, Path]:
    """{nombre_sin_extension: ruta} de todos los .parquet bajo DATA_DIR."""
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    return {p.stem: p for p in sorted(config.DATA_DIR.rglob("*.parquet"))}


def unknown_dataset_msg(dataset_id: str, datasets: dict) -> str:
    return f"Dataset desconocido: '{dataset_id}'. Disponibles: {', '.join(datasets) or '(ninguno)'}"


def columns_of(con: duckdb.DuckDBPyConnection, path: Path) -> list[str]:
    return [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path}')").fetchall()]
