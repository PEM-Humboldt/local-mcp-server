"""Tools de análisis que encapsulan las reglas del modelo de datos H3
(área correcta, resumen por categoría con máscara, cruce entre datasets).
Así el LLM no tiene que escribir a mano el SQL más propenso a errores."""
import re

from ..db import columns_of, discover_datasets, get_connection, unknown_dataset_msg
from ..server import mcp


@mcp.tool()
def compute_area(
    dataset_id: str,
    resolution_col: str,
    group_by: str = None,
    filter_sql: str = None,
    unit: str = "km2",
) -> str:
    """Calcula área (km2 o acres) de un dataset local indexado en H3, de la
    ÚNICA forma correcta según h3-guide.md: SUM(h3_cell_area(...)) sobre
    celdas DISTINCT — nunca sumando una columna de área cruda del dataset
    de origen (eso repite el área total del feature una vez por fila/hex y
    infla el resultado 10x–1e6x).

    Args:
      dataset_id: nombre de list_local_datasets (sin .parquet).
      resolution_col: columna H3 a usar, p. ej. "h6" u "h8" (verifica con
        get_local_schema que exista en el dataset).
      group_by: columna opcional para desglosar el área (p. ej.
        "class_label", "dpto_cnmbr"). Omite para un total único.
      filter_sql: fragmento SQL de WHERE opcional (p. ej.
        "dpto_cnmbr = 'ANTIOQUIA'"). Omite para no filtrar.
      unit: "km2" (default) o "acres".

    Siempre deduplica por DISTINCT (resolution_col[, group_by]) antes de
    sumar, para que un feature tilado en muchas filas de hex con los mismos
    atributos no se cuente varias veces."""
    datasets = discover_datasets()
    if dataset_id not in datasets:
        return unknown_dataset_msg(dataset_id, datasets)
    path = datasets[dataset_id]
    con = get_connection()
    try:
        cols = columns_of(con, path)
        if resolution_col not in cols:
            return f"Columna '{resolution_col}' no existe en {dataset_id}. Columnas: {cols}"
        if group_by and group_by not in cols:
            return f"Columna group_by '{group_by}' no existe en {dataset_id}. Columnas: {cols}"

        select_cols = f'"{group_by}", "{resolution_col}"' if group_by else f'"{resolution_col}"'
        where = f"WHERE {filter_sql}" if filter_sql else ""
        factor = 247.105 if unit == "acres" else 1.0
        unit_label = "acres" if unit == "acres" else "km2"
        group_sql = f'GROUP BY "{group_by}"\n                ORDER BY area_{unit_label} DESC' if group_by else ""
        select_group = f'"{group_by}",\n                       ' if group_by else ""

        sql = f"""
            SELECT {select_group}COUNT(*) AS n_cells,
                   SUM(h3_cell_area("{resolution_col}", 'km^2')) * {factor} AS area_{unit_label}
            FROM (SELECT DISTINCT {select_cols} FROM read_parquet('{path}') {where})
            {group_sql}
        """
        df = con.execute(sql).df()
    finally:
        con.close()
    return "Sin resultados (revisa filter_sql)." if df.empty else df.to_markdown(index=False)


@mcp.tool()
def summarize_by_category(
    dataset_id: str,
    category_col: str,
    resolution_col: str,
    mask_dataset_id: str = None,
    mask_filter_sql: str = None,
    dataset_filter_sql: str = None,
) -> str:
    """Resume un dataset por columna categórica (conteo, área, %), opcional-
    mente acotado a una región vía SEMI JOIN contra un dataset máscara
    (departamento, cuenca, área protegida...) en la misma resolución H3.
    Es el patrón documentado en el README de este repo ("cobertura natural
    en Antioquia"): primero máscara vía SEMI JOIN, luego GROUP BY.

    Args:
      dataset_id: dataset a resumir (de list_local_datasets).
      category_col: columna categórica para agrupar (p. ej. "class_label").
      resolution_col: columna H3 compartida por dataset_id y
        mask_dataset_id (p. ej. "h8") — ambos deben tener esta columna exacta.
      mask_dataset_id: dataset de región/límite opcional para acotar (p. ej.
        "departamentos_h8"). Omite para resumir todo el dataset.
      mask_filter_sql: fragmento WHERE aplicado al dataset máscara (p. ej.
        "dpto_cnmbr = 'ANTIOQUIA'"). Requerido si se da mask_dataset_id.
      dataset_filter_sql: fragmento WHERE extra opcional sobre el dataset
        principal (p. ej. "class_label IS NOT NULL")."""
    datasets = discover_datasets()
    if dataset_id not in datasets:
        return unknown_dataset_msg(dataset_id, datasets)
    path = datasets[dataset_id]
    con = get_connection()
    try:
        cols = columns_of(con, path)
        if category_col not in cols:
            return f"Columna '{category_col}' no existe en {dataset_id}. Columnas: {cols}"
        if resolution_col not in cols:
            return f"Columna '{resolution_col}' no existe en {dataset_id}. Columnas: {cols}"

        scope_cte, semi_join = "", ""
        if mask_dataset_id:
            if mask_dataset_id not in datasets:
                return f"Mask dataset desconocido: '{mask_dataset_id}'. Disponibles: {', '.join(datasets)}"
            mask_path = datasets[mask_dataset_id]
            mask_cols = columns_of(con, mask_path)
            if resolution_col not in mask_cols:
                return (
                    f"El mask '{mask_dataset_id}' no tiene la columna '{resolution_col}'. "
                    f"Columnas del mask: {mask_cols}. Usa una resolución presente en ambos."
                )
            mask_where = f"WHERE {mask_filter_sql}" if mask_filter_sql else ""
            scope_cte = f"""
                mask_hex AS (
                    SELECT DISTINCT "{resolution_col}"
                    FROM read_parquet('{mask_path}')
                    {mask_where}
                ),"""
            semi_join = f'SEMI JOIN mask_hex USING ("{resolution_col}")'

        extra_where = f"AND {dataset_filter_sql}" if dataset_filter_sql else ""
        sql = f"""
            WITH {scope_cte}
            scoped AS (
                SELECT "{resolution_col}", "{category_col}"
                FROM read_parquet('{path}')
                {semi_join}
                WHERE "{category_col}" IS NOT NULL {extra_where}
            )
            SELECT "{category_col}",
                   COUNT(*) AS celdas,
                   SUM(h3_cell_area("{resolution_col}", 'km^2')) AS area_km2,
                   ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct
            FROM scoped
            GROUP BY "{category_col}"
            ORDER BY area_km2 DESC
        """
        df = con.execute(sql).df()
    finally:
        con.close()
    return "Sin resultados (revisa los filtros)." if df.empty else df.to_markdown(index=False)


@mcp.tool()
def join_datasets_by_h3(
    dataset_a: str,
    dataset_b: str,
    select_a: str = "a.*",
    select_b: str = None,
    resolution_col: str = None,
    filter_sql: str = None,
    limit: int = 50,
) -> str:
    """Une dos datasets locales indexados en H3 por celda hexagonal, eligiendo
    automáticamente la resolución H3 más fina presente en AMBOS esquemas
    (excluyendo h0). Si no hay ninguna columna en común, convierte el lado
    más fino con h3_cell_to_parent() a la resolución más fina del lado más
    grueso (según h3-guide.md: unir siempre convirtiendo la resolución más
    fina a la más gruesa — nunca al revés con h3_cell_to_children).

    Devuelve una vista previa (primeras `limit` filas, markdown) Y el SQL
    exacto usado, para que puedas revisarlo/ajustarlo.

    Args:
      dataset_a, dataset_b: nombres de list_local_datasets.
      select_a: columnas de dataset_a (default "a.*").
      select_b: columnas de dataset_b (default: todas menos cualquier
        columna h<N>, para evitar columnas hex duplicadas en la salida).
      resolution_col: fuerza una columna compartida específica (p. ej. "h6")
        en vez de auto-detectarla.
      filter_sql: fragmento WHERE opcional (referencia columnas como
        a.<col> / b.<col> para desambiguar).
      limit: tope de filas de la vista previa (default 50; es una vista
        previa, no un conteo)."""
    datasets = discover_datasets()
    for d in (dataset_a, dataset_b):
        if d not in datasets:
            return unknown_dataset_msg(d, datasets)
    path_a, path_b = datasets[dataset_a], datasets[dataset_b]
    con = get_connection()
    try:
        cols_a = columns_of(con, path_a)
        cols_b = columns_of(con, path_b)
        h_pat = re.compile(r"^h(\d+)$")
        res_a = {int(m.group(1)): c for c in cols_a if (m := h_pat.match(c))}
        res_b = {int(m.group(1)): c for c in cols_b if (m := h_pat.match(c))}

        if resolution_col:
            if resolution_col not in cols_a or resolution_col not in cols_b:
                return f"'{resolution_col}' no existe en ambos datasets. A: {cols_a} | B: {cols_b}"
            join_expr = f'a."{resolution_col}" = b."{resolution_col}"'
        else:
            # h0 se excluye a propósito: es la partición global (casi todo
            # dataset la tiene), no una resolución de análisis real — usarla
            # sola como llave de join produce un cruce casi-cartesiano.
            # Entre las resoluciones compartidas reales, la MÁS FINA es
            # preferible (más precisa) — ambas son igual de "gratis" porque
            # ya existen como columnas nativas en los dos datasets.
            shared = sorted((set(res_a) & set(res_b)) - {0}, reverse=True)
            if shared:
                res_used = f"h{shared[0]}"
                join_expr = f'a."{res_used}" = b."{res_used}"'
            elif res_a and res_b:
                finest_a, finest_b = max(res_a), max(res_b)
                if finest_a <= finest_b:
                    join_expr = f'h3_cell_to_parent(b."{res_b[finest_b]}", {finest_a}) = a."{res_a[finest_a]}"'
                else:
                    join_expr = f'h3_cell_to_parent(a."{res_a[finest_a]}", {finest_b}) = b."{res_b[finest_b]}"'
            else:
                return f"No se encontraron columnas H3 (h<N>) en uno de los datasets. A: {cols_a} | B: {cols_b}"

        if "h0" in cols_a and "h0" in cols_b:
            join_expr += ' AND a."h0" = b."h0"'

        sel_b = select_b
        if sel_b is None:
            keep_b = [c for c in cols_b if not h_pat.match(c)]
            sel_b = ", ".join(f'b."{c}"' for c in keep_b) if keep_b else "b.* EXCLUDE (" + ", ".join(cols_b) + ")"

        where = f"WHERE {filter_sql}" if filter_sql else ""
        sql = f"""
            SELECT {select_a}, {sel_b}
            FROM read_parquet('{path_a}') a
            JOIN read_parquet('{path_b}') b ON {join_expr}
            {where}
            LIMIT {int(limit)}
        """
        df = con.execute(sql).df()
    finally:
        con.close()
    preview = "Sin resultados." if df.empty else df.to_markdown(index=False)
    return f"SQL usado:\n```sql\n{sql.strip()}\n```\n\nVista previa:\n{preview}"
