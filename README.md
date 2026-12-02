# Servidor MCP local (DuckDB + H3)

Servidor [MCP](https://modelcontextprotocol.io) que le permite al agente de
**geo-agent** consultar con SQL datos geoespaciales propios, indexados en
hexágonos [H3](https://h3geo.org) y guardados como archivos `.parquet`.
Opcionalmente también expone una base PostgreSQL/PostGIS de solo lectura.

El repositorio tiene dos partes independientes:

| Carpeta | Qué es | Cuándo se usa |
|---|---|---|
| [`geoagent_mcp/`](geoagent_mcp/) | **El servidor MCP**: las tools que el agente llama (`query`, `compute_area`…) | Siempre, mientras la app está en uso |
| [`etl/`](etl/) | **Conversores a H3**: raster/vector → `.parquet` H3 | Una sola vez por dataset, offline |

> Este servidor es una pieza del ecosistema geo-agent. Para entender el
> sistema completo (la app, el agente, el mapa y cómo encaja este servidor)
> empieza por la documentación central en
> [geo-agent-LIB](https://github.com/paomon5/geo-agent-LIB), en especial
> [¿Qué es un MCP?](https://github.com/paomon5/geo-agent-LIB/blob/main/docs/02-que-es-mcp.md).

## Arquitectura

### Vista general del ecosistema

```mermaid
flowchart LR
    User(("Persona<br/>usando el chat"))
    LIB["geo-agent-LIB<br/>configuración: layers-input.json,<br/>system-prompt.md, index.html"]
    LibCore["geo-agent<br/>librería: mapa, chat, agente LLM<br/>(corre en el navegador)"]
    MCP["local-mcp-server<br/>(este repo)<br/>SQL sobre datos H3 locales"]
    STAC["Catálogos STAC<br/>local + público"]
    LLM[["LLM externo<br/>OpenRouter (API key del usuario)"]]

    User <-->|"pregunta →<br/>← mapa + respuesta"| LibCore
    LIB -->|configuración al arrancar| LibCore
    LibCore -->|metadata + capas visuales| STAC
    LibCore <-->|Chat Completions API| LLM
    LibCore <-->|MCP · Streamable HTTP| MCP
```

`geo-agent-LIB` es la app configurada: solo aporta configuración (datasets
propios, prompt, direcciones), no código. Los módulos que la hacen funcionar
(mapa, chat, agente LLM) vienen de la librería
[`geo-agent`](https://github.com/boettiger-lab/geo-agent), cargada desde CDN.
Esa librería habla con tres sistemas externos: el catálogo STAC (metadata +
capas visuales), un LLM externo (razonamiento del chat) y este servidor (SQL
sobre datos H3 propios).

### Este repositorio en detalle

```mermaid
flowchart TD
    Client[["Cliente MCP<br/>(geo-agent, en el navegador)"]]
    Map[["Mapa<br/>(MapLibre GL, en el navegador)"]]

    subgraph Repo["local-mcp-server"]
        direction TB
        Tools["geoagent_mcp/ — tools MCP<br/>list_local_datasets · get_local_schema · query<br/>get_stac_details · compute_area<br/>summarize_by_category · join_datasets_by_h3<br/>register_hex_tiles · get_hex_tile_status<br/>(opcional) list_pg_tables · get_pg_schema · query_pg"]
        Engine[("DuckDB<br/>+ extensiones h3, spatial")]
        Data[("data/*.parquet<br/>H3-indexado")]
        Tiles[("tiles/<br/>*.geojson + *.json (metadatos)")]
        Conv["etl/ — conversión a H3<br/>tif_to_h3_parquet.py · vector_to_h3_parquet.py"]

        Tools --> Engine --> Data
        Tools --> Tiles
        Conv --> Data
    end

    PG[("PostgreSQL/PostGIS<br/>(opcional, solo lectura)")]
    Raster[("Raster COG /<br/>GeoTIFF")] --> Conv
    Vector[("Vector GeoJSON /<br/>SHP / GPKG")] --> Conv

    Tools -.->|PG_DSN| PG
    Client <-->|"MCP · Streamable HTTP<br/>localhost:8001/mcp"| Tools
    Client -->|"add_hex_tile_layer<br/>(tool local, con la URL)"| Map
    Tools -.->|"GET /tiles/&lt;hash&gt;.geojson<br/>(ruta HTTP del servidor)"| Map
```

**Flujo de una consulta.** El cliente MCP (`geo-agent`, en el navegador) se
conecta al servidor por MCP sobre Streamable HTTP (`localhost:8001/mcp`) y
llama a sus tools. Las tools que consultan datos abren una conexión DuckDB
con las extensiones `h3` y `spatial` y leen los `.parquet` de `data/` sin
modificarlos: esos archivos se generan una sola vez, offline, con los
scripts de `etl/`, nunca en tiempo de consulta.

`register_hex_tiles` es la única tool que escribe: ejecuta un agregado SQL y
guarda el resultado en `tiles/` como `<hash>.geojson` + `<hash>.json` de
metadatos. Para mostrarlo, el cliente llama a la tool local del mapa
`add_hex_tile_layer` con la URL devuelta, y MapLibre descarga el GeoJSON por
HTTP desde la ruta `/tiles/<hash>.geojson` de este mismo servidor, sin pasar
por MCP. Como la página (p. ej. `localhost:8000`) y el servidor
(`localhost:8001`) están en puertos distintos, el servidor habilita CORS.

## Estructura del repositorio

```
local-mcp-server/
├── geoagent_mcp/          ← EL SERVIDOR MCP
│   ├── __main__.py        arranque: app HTTP, ruta /tiles, CORS, uvicorn
│   ├── config.py          variables de entorno (.env)
│   ├── server.py          instancia FastMCP compartida
│   ├── db.py              conexiones DuckDB y descubrimiento de parquet
│   ├── pg.py              utilidades de Postgres (opcional)
│   ├── prompts.py         prompt MCP "geospatial-analyst"
│   └── tools/             tools MCP, una por tema
│       ├── catalog.py     list_local_datasets, get_local_schema, get_stac_details
│       ├── query.py       query
│       ├── analysis.py    compute_area, summarize_by_category, join_datasets_by_h3
│       ├── hex_tiles.py   register_hex_tiles, get_hex_tile_status
│       └── postgres.py    list_pg_tables, get_pg_schema, query_pg
├── etl/                   ← CONVERSORES A H3 (offline)
├── data/                  parquet H3 que sirve el servidor (no se versiona)
├── data_raw/              insumos crudos: geojson, shp, tif (no se versiona)
├── tests/                 tests de humo de las tools
├── pg-guide.md            notas de dominio de la base Postgres para el LLM
├── .env.example           plantilla de configuración
├── environment.yml        ambiente conda (Python + GDAL + requirements.txt)
├── requirements.txt       versiones exactas para pip (generado desde uv.lock)
├── pyproject.toml         dependencias (rangos) y metadatos del paquete
└── uv.lock                fuente de verdad de las versiones exactas probadas
```

## 1. Instalar

> **Trabaja siempre dentro de un ambiente aislado** (conda o venv), nunca en
> el Python del sistema ni en el ambiente `base` de conda. Así las versiones
> de este proyecto no chocan con las de otros, y cualquier persona puede
> reproducir exactamente el mismo ambiente.

Requisitos: **Python ≥ 3.11** (probado con 3.13). Para convertir rasters
también hace falta **GDAL ≥ 3.8** (`gdalinfo`, `gdal_translate`).

### Opción A — conda (recomendada)

Instala Python, GDAL y las dependencias exactas en un solo paso. Requiere
[Miniconda](https://docs.conda.io/en/latest/miniconda.html) o
[Miniforge](https://github.com/conda-forge/miniforge).

```bash
cd local-mcp-server
conda env create -f environment.yml      # crea el ambiente "geoagent"
conda activate geoagent
```

Cada vez que abras una terminal nueva: `conda activate geoagent`.
Si cambia `requirements.txt` (por ejemplo, después de un `git pull`):

```bash
conda env update -f environment.yml --prune
```

### Opción B — venv + pip

Usa el Python que ya tengas instalado. GDAL se instala aparte, en el sistema.

```bash
cd local-mcp-server
python3 -m venv .venv                     # .venv está en .gitignore
source .venv/bin/activate                 # Windows: .venv\Scripts\activate
pip install -r requirements.txt           # versiones exactas probadas
pip install -e . --no-deps                # el paquete geoagent_mcp, en modo editable

sudo apt install gdal-bin                 # Ubuntu/Debian; solo para rasters
```

Cada vez que abras una terminal nueva: `source .venv/bin/activate`.

### Opción C — uv

Si usas [uv](https://docs.astral.sh/uv/), crea `.venv` directamente desde
`uv.lock`:

```bash
cd local-mcp-server
uv sync --all-extras
source .venv/bin/activate                 # o antepón "uv run" a cada comando
```

GDAL también va aparte (`sudo apt install gdal-bin`).

### Comprobar la instalación

Con el ambiente activado:

```bash
python -c "import geoagent_mcp, duckdb; print('ok', duckdb.__version__)"
gdalinfo --version          # solo si vas a convertir rasters
pytest -q                   # 7 passed
```

Configuración (opcional — todo tiene valores por defecto):

```bash
cp .env.example .env             # y edita lo que necesites
```

> **Todos los comandos de aquí en adelante asumen el ambiente activado**
> (`conda activate geoagent` o `source .venv/bin/activate`) y se corren desde
> la raíz del repositorio.

## 2. Convertir datos a H3

Los insumos crudos van en `data_raw/` y los parquet resultantes en `data/`.
Todos los comandos se corren desde la raíz del repositorio. Más detalle en
[`etl/README.md`](etl/README.md).

### 2a. Raster (ejemplo: colección "Coberturas")

El catálogo STAC expone la colección `Coberturas` (grado de
conservación/transformación de ecosistemas — **1=Natural, 2=Secundaria,
3=Transformada**) como un COG categórico. Para una primera prueba rápida usa
una resolución H3 gruesa (h6, ~36 km²/celda):

```bash
python etl/tif_to_h3_parquet.py \
    --stac-item http://172.191.168.255:8082/collections/Coberturas/items/2020 \
    --output data/coberturas_h6.parquet \
    --resolution 6 \
    --labels "1=Natural,2=Secundaria,3=Transformada"
```

Resolución "estándar" (h8, ~0.7 km²/celda, la misma que usa el servidor de
boettiger-lab):

```bash
python etl/tif_to_h3_parquet.py \
    --stac-item http://172.191.168.255:8082/collections/Coberturas/items/2020 \
    --output data/coberturas_h8.parquet \
    --resolution 8 --parent-resolutions "6,0" \
    --labels "1=Natural,2=Secundaria,3=Transformada"
```

**Nota de tamaño/tiempo:** el raster de Coberturas es 48657×66749 píxeles
(~27 m/píxel) cubriendo toda Colombia — del orden de mil millones de píxeles
válidos. A h8 puede tardar bastante: para pruebas basta con h6 o h7; deja h8
para la versión definitiva.

El mismo comando sirve para la colección `Humedales` (clase única
"humedal") — solo cambia `--stac-item` y `--labels`:

```bash
python etl/tif_to_h3_parquet.py \
    --stac-item http://172.191.168.255:8082/collections/Humedales/items/Humedales30 \
    --output data/humedales_h8.parquet \
    --resolution 8 --parent-resolutions "6,0" \
    --labels "1=Humedal"
```

Para datos **continuos** (elevación, HHContinua, etc.) usa `--agg avg` en vez
de `--agg mode` (el default) y omite `--labels`.

**Desde un archivo local (sin STAC):** `--source` acepta una ruta local o una
URL a cualquier COG/GeoTIFF. `--stac-item` y `--source` son mutuamente
excluyentes.

```bash
python etl/tif_to_h3_parquet.py \
    --source data_raw/mi_raster.tif \
    --output data/mi_raster_h8.parquet \
    --resolution 8 --parent-resolutions "6,0" \
    --labels "1=Clase A,2=Clase B"
```

### 2b. Vector (departamentos, páramos, cuencas...)

`vector_to_h3_parquet.py` convierte cada `.geojson`/`.shp`/`.gpkg` en un
parquet con una fila por cada (feature, hexágono) que esa geometría cubre —
el modelo de "tiling" que usa el resto del ecosistema para límites
administrativos, no el de "un valor agregado por celda" del raster.

```bash
python etl/vector_to_h3_parquet.py \
    --source data_raw/departamentos.geojson \
    --output data/departamentos_h8.parquet \
    --resolution 8 --parent-resolutions "6,0" \
    --keep-columns dpto_cnmbr,dpto_ccdgo

python etl/vector_to_h3_parquet.py --source data_raw/paramos.geojson \
    --output data/paramos_h8.parquet --resolution 8 --parent-resolutions "6,0" \
    --keep-columns NM_UA,COD_CMPLJ,Area_Ha

python etl/vector_to_h3_parquet.py --source data_raw/jurisdicciones-ambientales.geojson \
    --output data/jurisdicciones_h8.parquet --resolution 8 --parent-resolutions "6,0" \
    --keep-columns car,nombre

python etl/vector_to_h3_parquet.py --source data_raw/subzonas-hidrograficas.geojson \
    --output data/subzonas_h8.parquet --resolution 8 --parent-resolutions "6,0" \
    --keep-columns nom_szh,COD_SZH,nom_zh,nom_ah
```

`--keep-columns` es opcional pero recomendado: sin él se conservan todas las
columnas de atributos. A diferencia del raster, esto corre en segundos
incluso a h8 (los 33 departamentos a h8 son ~1.5M filas) y no necesita GDAL:
`ST_Read` de la extensión `spatial` de DuckDB lee el vector directamente.

### Ejemplo real: "cobertura natural en Antioquia"

Con `departamentos_h8.parquet` y `coberturas_h8.parquet` se cruza por la
columna `h8` con un `SEMI JOIN` — nunca con una intersección geométrica
sobre el polígono:

```sql
WITH antioquia_hex AS (
    SELECT DISTINCT h8
    FROM read_parquet('data/departamentos_h8.parquet')
    WHERE dpto_cnmbr = 'ANTIOQUIA'
),
cobertura_en_antioquia AS (
    SELECT c.h8, c.class_label
    FROM read_parquet('data/coberturas_h8.parquet') c
    SEMI JOIN antioquia_hex a USING (h8)
)
SELECT class_label,
       COUNT(*) AS celdas,
       SUM(h3_cell_area(h8, 'km^2')) AS area_km2,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 1) AS pct
FROM cobertura_en_antioquia
GROUP BY class_label
ORDER BY area_km2 DESC
```

Resultado real (recorte de Coberturas a la extensión de Antioquia):

| class_label | celdas | area_km2 | % |
|---|---:|---:|---:|
| Transformada | 48,950 | 36,932.7 | 58.7% |
| Secundaria | 26,686 | 20,190.3 | 32.0% |
| Natural | 7,806 | 5,887.4 | 9.4% |

El área total ≈ 63,020 km², consistente con el área oficial de Antioquia.
Es el mismo patrón que aplica la tool `summarize_by_category`, y el que el
agente usa cuando se le pregunta *"¿cuánta cobertura natural hay en
Antioquia?"*: `list_local_datasets` → `get_local_schema` en ambos datasets →
`summarize_by_category` (o `query` con el SQL de arriba).

## 3. Levantar el servidor MCP

```bash
python -m geoagent_mcp           # o simplemente: geoagent-mcp
```

```
DATA_DIR: /ruta/a/local-mcp-server/data
TILES_DIR: /ruta/a/local-mcp-server/tiles
Datasets encontrados: 2 → ['coberturas_h8', 'humedales_h8']
Postgres: deshabilitado (PG_DSN no definido)
Sirviendo MCP en http://127.0.0.1:8001/mcp
```

Variables de entorno (en `.env` o en el entorno; ver `.env.example`):

| Variable | Default | Para qué |
|---|---|---|
| `DATA_DIR` | `./data` | Carpeta con los `.parquet` a servir |
| `TILES_DIR` | `./tiles` | Dónde `register_hex_tiles` escribe los GeoJSON |
| `HOST` | `127.0.0.1` | Interfaz de red (`127.0.0.1` = solo este computador) |
| `PORT` | `8001` | Puerto HTTP |
| `PUBLIC_URL` | `http://127.0.0.1:<PORT>` | URL con la que el navegador alcanza `/tiles/...` |
| `PG_DSN` | — | Conexión Postgres (opcional, ver sección 3b) |
| `PG_TIMEOUT_MS` | `60000` | Tope por consulta en Postgres |
| `PG_GUIDE` | `./pg-guide.md` | Notas de dominio que se anexan a `list_pg_tables` |

### 3b. (Opcional) Base PostgreSQL/PostGIS junto a los parquet

El servidor puede servir además una base Postgres de solo lectura, como un
**tercer catálogo** separado del STAC y de los parquet H3. Si no se define
`PG_DSN`, todo funciona exactamente igual que sin esta sección.

| Tool | Para qué |
|---|---|
| `list_pg_tables` | Tablas/vistas, filas aproximadas, geometrías + notas de `pg-guide.md` |
| `get_pg_schema(table)` | Nombre exacto, columnas, **índices** y muestra de 3 filas |
| `query_pg(sql_query)` | SQL Postgres/PostGIS nativo, solo lectura, máx. 50 filas, timeout |
| `query` (existente) | Cruce Postgres × parquet H3 vía `postgres_query('pg', '...')` |

**Rol de solo lectura:** NUNCA conectes el MCP con el dueño de la base. Usa
siempre un usuario de solo lectura.

Define la conexión en `.env`:

```bash
PG_DSN=postgresql://<usuario>:<contraseña>@<host>:<puerto>/<base_de_datos>
```

y levanta el servidor normalmente:

```bash
python -m geoagent_mcp
# ...
# Postgres: conectado, 56 tablas/vistas legibles
```

Si Postgres está caído, el servidor arranca igual: las tools de parquet
siguen funcionando y las `*_pg` devuelven el error (con la contraseña
ocultada).

`pg-guide.md` contiene las notas de dominio de la base (qué tabla usar,
uniones, valores codificados). Se anexan a la salida de `list_pg_tables`, así
que si cambias de base, cambia ese archivo (o apunta `PG_GUIDE` a otro).

## 4. Conectar geo-agent a este servidor local

En `layers-input.json`, en la raíz del repositorio `geo-agent-LIB`:

```json
{
  "mcp_url": "http://localhost:8001/mcp"
}
```

Al preguntarle al chat algo como *"¿qué porcentaje del área tiene cobertura
natural?"*, el agente llamará `list_local_datasets` → `get_local_schema` →
`query` (o una de las tools de análisis).

> `localhost` es el computador de quien abre la app. Este modo sirve para
> desarrollo local; si la app se publica (p. ej. GitHub Pages), el servidor
> MCP tiene que estar en una URL pública con HTTPS.

### Probar el servidor sin la app

[MCP Inspector](https://github.com/modelcontextprotocol/inspector) es una
interfaz web para listar y ejecutar las tools a mano — la forma más rápida
de ver qué expone un servidor MCP:

```bash
npx @modelcontextprotocol/inspector
# Transport: Streamable HTTP · URL: http://localhost:8001/mcp
```

## 5. Tests

```bash
pytest -q            # con el ambiente activado
```

Los tests crean datasets H3 diminutos en una carpeta temporal y verifican
que cada tool se registre y responda. La primera vez DuckDB descarga las
extensiones `h3` y `spatial` (necesita internet).

## 6. Editar este repositorio

Antes de cambiar algo, lee la guía
[Cómo editar los repositorios](https://github.com/paomon5/geo-agent-LIB/blob/main/docs/09-como-editar-los-repositorios.md)
de geo-agent-LIB. Lo esencial para este repo:

- **Renombrar, quitar o cambiar los parámetros de una tool** obliga a revisar
  `system-prompt.md` y la documentación de geo-agent-LIB. Nunca renombres
  `query` (ni su parámetro `sql_query`) ni `get_stac_details`, y no cambies
  los campos que devuelve `register_hex_tiles`: la librería geo-agent depende
  de ellos por nombre.
- **Renombrar un parquet de `data/`** obliga a revisar `system-prompt.md`,
  que menciona algunos datasets por nombre.
- **Cambiar el puerto o la URL** obliga a revisar `mcp_url` en
  `layers-input.json`.
- **Cambiar dependencias:** edita los rangos en `pyproject.toml` y regenera los
  archivos de versiones exactas (requiere [uv](https://docs.astral.sh/uv/)):

  ```bash
  uv lock --upgrade-package <paquete>        # o: uv lock --upgrade (todo)
  uv export --format requirements-txt --all-extras --no-hashes --no-emit-project -o requirements.txt
  pytest -q
  ```

  Haz commit de `pyproject.toml`, `uv.lock` y `requirements.txt` juntos, y
  anota el cambio en `CHANGELOG.md`.
