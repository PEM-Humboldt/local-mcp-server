"""Tools de catálogo: qué datasets parquet hay y cómo son.

- list_local_datasets / get_local_schema: catálogo SQL (parquet H3).
- get_stac_details: puente entre el Collection ID del STAC (mapa) y los
  parquet locales (SQL).
"""
import re
from pathlib import Path

from .. import config
from ..db import discover_datasets, get_connection, unknown_dataset_msg
from ..server import mcp


@mcp.tool()
def list_local_datasets() -> str:
    """Lista los datasets (.parquet) disponibles en el servidor MCP local, con su
    ruta absoluta y número de filas. Llama esto primero, antes de escribir
    cualquier SQL, para saber qué puedes consultar.
    NO confundir con el `Collection ID` del catálogo STAC de la app (p. ej. "Coberturas"):
    esos IDs son solo para capas visuales del mapa y no existen aquí — usa siempre
    el nombre exacto devuelto por esta función para SQL."""
    datasets = discover_datasets()
    if not datasets:
        return (
            f"No hay archivos .parquet en {config.DATA_DIR}. "
            "Genera uno con etl/tif_to_h3_parquet.py o etl/vector_to_h3_parquet.py "
            "y vuelve a intentar."
        )
    con = get_connection()
    lines = []
    for name, path in datasets.items():
        try:
            n = con.execute(f"SELECT COUNT(*) FROM read_parquet('{path}')").fetchone()[0]
            lines.append(f"- **{name}** — {n:,} filas — ruta: `{path}`")
        except Exception as e:
            lines.append(f"- **{name}** — error leyendo el archivo: {e}")
    con.close()
    return "\n".join(lines)


@mcp.tool()
def get_local_schema(dataset_id: str) -> str:
    """Muestra la ruta exacta y las columnas/tipos de un dataset local.
    Usa el nombre devuelto por list_local_datasets (sin la extensión .parquet).
    Llama esto antes de escribir SQL sobre un dataset que no conoces."""
    datasets = discover_datasets()
    if dataset_id not in datasets:
        return unknown_dataset_msg(dataset_id, datasets)
    path = datasets[dataset_id]
    con = get_connection()
    rows = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path}')").fetchall()
    con.close()
    cols = "\n".join(f"- `{r[0]}` ({r[1]})" for r in rows)
    return (
        f"### {dataset_id}\n"
        f"Ruta exacta a usar en SQL: `read_parquet('{path}')`\n\n"
        f"Columnas:\n{cols}"
    )


# -------------------------------------------------------------------------
# Puente STAC (mapa) ↔ parquet local (SQL)
# -------------------------------------------------------------------------
def _normalize(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def _match_local_datasets(dataset_id: str) -> dict:
    """Empareja un Collection ID de STAC contra los .parquet locales por
    coincidencia de nombre normalizado (prefijo o substring) — p. ej.
    "Coberturas" empareja con "coberturas_h6", "coberturas_h8",
    "coberturas_antioquia_h8". Evita mantener un mapeo manual STAC→parquet."""
    target = _normalize(dataset_id)
    return {
        name: path
        for name, path in discover_datasets().items()
        if _normalize(name).startswith(target) or target in _normalize(name)
    }


def _describe_parquet(con, name: str, path: Path) -> str:
    rows = con.execute(f"DESCRIBE SELECT * FROM read_parquet('{path}')").fetchall()
    cols = "\n".join(f"  - `{r[0]}` ({r[1]})" for r in rows)
    block = f"**{name}**\n  Ruta exacta para SQL: `read_parquet('{path}')`\n  Columnas:\n{cols}"
    try:
        sample = con.execute(f"SELECT * FROM read_parquet('{path}') LIMIT 3").df()
        if not sample.empty:
            preview = sample.to_markdown(index=False).replace("\n", "\n  ")
            block += f"\n  Muestra:\n  {preview}"
    except Exception:
        pass
    return block


@mcp.tool()
def get_stac_details(dataset_id: str, collection: dict = None) -> str:
    """Describe, en términos del dataset .parquet local para SQL, un
    Collection ID del catálogo STAC de la app (p. ej. "Coberturas" — el
    mismo ID que usan los tools locales del mapa list_datasets/get_schema).

    Este servidor tiene DOS catálogos separados por diseño (ver AGENTS.md /
    system-prompt.md de la app): el STAC del mapa usa un ID de colección
    para capas visuales, que casi nunca coincide textualmente con el nombre
    del .parquet que sirve este servidor para SQL. Esta herramienta hace de
    puente: recibe el Collection ID de STAC, lo empareja por nombre contra
    los .parquet descubiertos en DATA_DIR, y devuelve la ruta exacta +
    columnas + muestra de cada uno para que puedas escribir SQL de una vez.

    Existe principalmente para que el tool `get_schema` del mapa (que llama
    a esta función por MCP) deje de fallar con "tool not found" — no hace
    falta llamarla directo salvo que quieras confirmar el emparejamiento."""
    lines = [f"### {dataset_id}"]
    if collection:
        if collection.get("title"):
            lines[0] += f" — {collection['title']}"
        if collection.get("description"):
            lines.append(collection["description"])

    matches = _match_local_datasets(dataset_id)
    if not matches:
        available = ", ".join(discover_datasets()) or "(ninguno)"
        lines.append(
            f"\n Ningún .parquet local corresponde a este Collection ID. "
            f"Datasets SQL disponibles: {available}. "
            "Si el dataset debería existir, revisa el nombre del archivo en DATA_DIR "
            "o llama list_local_datasets."
        )
        return "\n".join(lines)

    con = get_connection()
    try:
        lines.append(f"\nDataset(s) SQL correspondientes ({len(matches)}):\n")
        for name, path in matches.items():
            lines.append(_describe_parquet(con, name, path))
    finally:
        con.close()
    return "\n".join(lines)
