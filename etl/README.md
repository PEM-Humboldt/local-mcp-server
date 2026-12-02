# etl/ — conversión de datos geoespaciales a parquet H3

Scripts **offline** que preparan los datos que sirve el servidor MCP. Se
corren una vez por dataset (o cuando el dato fuente cambia), nunca en tiempo
de consulta. Su salida va a `data/`, que es lo que lee el servidor.

> No confundir con las *tools* MCP de `geoagent_mcp/tools/`: esas son las
> funciones que el agente llama en vivo; estos scripts solo producen archivos.

| Script | Entrada | Salida | Modelo |
|---|---|---|---|
| `tif_to_h3_parquet.py` | Raster COG/GeoTIFF (ruta local, URL o item STAC) | `data/<nombre>_hN.parquet` | **Una fila por hexágono**: moda (categórico, `--agg mode`) o promedio (continuo, `--agg avg`) |
| `vector_to_h3_parquet.py` | Polígonos GeoJSON / Shapefile / GeoPackage | `data/<nombre>_hN.parquet` | **Una fila por (feature, hexágono)**: conserva los atributos del polígono |

## Requisitos

Usa el mismo ambiente del servidor (sección 1 del [README principal](../README.md#1-instalar)):

- **conda** (`conda env create -f environment.yml`): ya incluye todo, también GDAL.
- **venv**: `pip install -r requirements.txt` incluye las dependencias de Python
  del ETL; GDAL ≥ 3.8 se instala aparte en el sistema (`sudo apt install gdal-bin`).

Corre los scripts con el ambiente activado y desde la raíz del repositorio.

## Convenciones

- Insumos crudos en `data_raw/`; salidas en `data/`. Ambas carpetas están en `.gitignore`.
- Nombre de salida: `<tema>[_<recorte>]_h<resolución>.parquet`
  (p. ej. `coberturas_h8.parquet`, `coberturas_antioquia_h8.parquet`).
  El servidor usa el nombre del archivo, sin extensión, como `dataset_id`.
- Usa `--parent-resolutions "6,0"` para que el parquet incluya columnas `h6`
  y `h0` además de la resolución principal: permiten cruzar con datasets más
  gruesos sin recalcular.
- Para rasters categóricos pasa siempre `--labels` (p. ej.
  `"1=Natural,2=Secundaria,3=Transformada"`), así el parquet trae la columna
  de texto `class_label` y el agente no depende de códigos numéricos.

Ejemplos completos de cada script: sección 2 del [README principal](../README.md)
y el encabezado de cada archivo (`python etl/<script>.py --help`).
