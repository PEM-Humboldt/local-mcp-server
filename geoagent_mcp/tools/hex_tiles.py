"""Visualización dinámica: un agregado SQL por celda H3 → GeoJSON de
hexágonos que el mapa descarga por HTTP desde /tiles/<hash>.geojson."""
import hashlib
import json
import re

from starlette.responses import JSONResponse, PlainTextResponse

from .. import config
from ..db import get_connection
from ..pg import mentions_pg, redact
from ..server import mcp

_VALID_AGGS = {"COUNT", "AVG", "SUM", "MIN", "MAX"}
_HEX_LIMIT = 20000
_TILE_NAME_RE = re.compile(r"^[0-9a-f]{16}\.geojson$")


def _tile_paths(h: str) -> dict:
    return {
        "geojson_path": config.TILES_DIR / f"{h}.geojson",
        "meta_path": config.TILES_DIR / f"{h}.json",
        "url": f"{config.PUBLIC_URL}/tiles/{h}.geojson",
    }


@mcp.tool()
def register_hex_tiles(sql: str, agg: str = "COUNT") -> dict:
    """Convierte un agregado SQL por celda H3 en un GeoJSON de hexágonos
    listo para el tool del mapa `add_hex_tile_layer`.

    A diferencia de register_hex_tiles del servidor público de geo-agent
    (que arma una pirámide de vector tiles en S3 para datasets de escala
    global), esta versión local construye UN SOLO archivo GeoJSON de forma
    síncrona — apropiado para el tamaño de tus datos — y siempre devuelve
    status="done" de inmediato (no hace falta hacer polling, pero
    get_hex_tile_status existe por compatibilidad).

    Parámetros:
    - sql: un SELECT cuya PRIMERA columna sea una celda H3 (cualquier
      resolución).
        - agg="COUNT" (default): sql solo necesita la columna H3; la
          propiedad de salida es "value" (conteo de filas por hexágono).
        - agg="AVG"/"SUM"/"MIN"/"MAX": sql debe devolver la columna H3 y,
          justo después, UNA columna numérica — se agrega por hexágono.
    - agg: "COUNT" (default), "AVG", "SUM", "MIN" o "MAX".

    Devuelve un dict con status="done" (o "failed"+error) y, si tuvo éxito:
    tile_url_template / geojson_url (iguales, formato siempre "geojson"),
    value_columns, value_stats ({<col>: {"by_res": {"<res>": {min, max}}}}),
    bounds ([w,s,e,n]), hash, feature_count.

    Pasa tile_url_template como el `tile_url` de add_hex_tile_layer junto
    con format="geojson" y geojson_url — ver la descripción de
    add_hex_tile_layer para el mapeo completo de campos.

    Límite: máximo 20000 celdas por llamada. Para un mapa más liviano,
    proyecta la columna H3 a una resolución más gruesa en el propio `sql`
    con h3_cell_to_parent(<col>, <resolución_menor>)."""
    agg_u = (agg or "COUNT").upper()
    if agg_u not in _VALID_AGGS:
        return {"status": "failed", "error": f"agg debe ser uno de {sorted(_VALID_AGGS)}"}

    h = hashlib.sha256(f"{sql}|{agg_u}".encode()).hexdigest()[:16]
    paths = _tile_paths(h)
    config.TILES_DIR.mkdir(parents=True, exist_ok=True)

    if paths["meta_path"].exists():
        meta = json.loads(paths["meta_path"].read_text())
        meta["status"] = "done"
        return meta

    try:
        con = get_connection(attach_pg=mentions_pg(sql))
    except Exception as e:
        return {"status": "failed", "error": str(e)}
    try:
        probe = con.execute(f"SELECT * FROM ({sql}) LIMIT 0")
        cols = [d[0] for d in probe.description]
        if not cols:
            return {"status": "failed", "error": "La consulta no devuelve columnas."}
        h_col = cols[0]

        if agg_u == "COUNT":
            agg_sql = "COUNT(*)"
        else:
            if len(cols) < 2:
                return {
                    "status": "failed",
                    "error": f"agg='{agg_u}' requiere una segunda columna numérica en el SELECT.",
                }
            agg_sql = f'{agg_u}("{cols[1]}")'

        agg_query = f"""
            SELECT "{h_col}" AS h3_cell, {agg_sql} AS value
            FROM ({sql})
            GROUP BY "{h_col}"
        """
        rows = con.execute(f"""
            SELECT h3_cell,
                   value,
                   h3_get_resolution(h3_cell) AS res,
                   ST_AsGeoJSON(ST_GeomFromText(h3_cell_to_boundary_wkt(h3_cell))) AS geom_json
            FROM ({agg_query})
            LIMIT {_HEX_LIMIT + 1}
        """).fetchall()
    except Exception as e:
        return {"status": "failed", "error": f"Error SQL: {redact(e)}"}
    finally:
        con.close()

    if not rows:
        return {"status": "failed", "error": "La consulta no produjo ninguna celda H3."}

    truncated = len(rows) > _HEX_LIMIT
    rows = rows[:_HEX_LIMIT]

    features, lons, lats, by_res = [], [], [], {}
    for h3_cell, value, res, geom_json in rows:
        geom = json.loads(geom_json)
        for ring in geom["coordinates"]:
            for lon, lat in ring:
                lons.append(lon)
                lats.append(lat)
        features.append({
            "type": "Feature",
            "geometry": geom,
            "properties": {"h3": str(h3_cell), "value": value},
        })
        by_res.setdefault(str(res), []).append(value)

    paths["geojson_path"].write_text(json.dumps({"type": "FeatureCollection", "features": features}))

    result = {
        "status": "done",
        "hash": h,
        "tile_url_template": paths["url"],
        "geojson_url": paths["url"],
        "format": "geojson",
        "value_columns": ["value"],
        "value_stats": {"value": {"by_res": {r: {"min": min(v), "max": max(v)} for r, v in by_res.items()}}},
        "bounds": [min(lons), min(lats), max(lons), max(lats)],
        "feature_count": len(features),
    }
    if truncated:
        result["warning"] = (
            f"Resultado truncado a {_HEX_LIMIT} celdas. Para un mapa más liviano, proyecta "
            "el SQL a una resolución más gruesa con h3_cell_to_parent(<col>, <res_menor>)."
        )
    paths["meta_path"].write_text(json.dumps(result))
    return result


@mcp.tool()
def get_hex_tile_status(hash: str, wait_seconds: int = 0) -> dict:
    """Consulta el estado de un build de register_hex_tiles. Incluido por
    compatibilidad de API con el servidor MCP público de geo-agent — este
    servidor local construye de forma síncrona, así que register_hex_tiles
    nunca devuelve status="running" en la práctica y normalmente no
    necesitas llamar esto. Devuelve el mismo dict que register_hex_tiles
    si el build existe en disco, si no {status: "unknown"}."""
    paths = _tile_paths(hash)
    if paths["meta_path"].exists():
        meta = json.loads(paths["meta_path"].read_text())
        meta["status"] = "done"
        return meta
    return {"hash": hash, "status": "unknown"}


async def serve_tile(request):
    """Ruta HTTP (no MCP) GET /tiles/{name}: sirve los GeoJSON que
    register_hex_tiles escribe en TILES_DIR. El nombre se valida contra un
    hash hex fijo, porque el parámetro viene de la URL."""
    name = request.path_params["name"]
    if not _TILE_NAME_RE.fullmatch(name):
        return PlainTextResponse("Not found", status_code=404)
    path = config.TILES_DIR / name
    if not path.exists():
        return PlainTextResponse("Not found", status_code=404)
    return JSONResponse(json.loads(path.read_text()))
