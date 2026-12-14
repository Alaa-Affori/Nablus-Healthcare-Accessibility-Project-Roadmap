# Nablus Healthcare Accessibility – GIS + MCP + RAG + PCBS

## Project objective
Analyze healthcare accessibility in Nablus, Palestine, using GIS, OpenStreetMap (OSM),
PCBS (Palestinian Central Bureau of Statistics) data, MCP and RAG.

## Folder layout
- `data/raw/` – original downloaded data (read-only)
- `data/processed/` – cleaned datasets, including `nablus_health.gpkg`
- `docs/` – data sources, methodology, assumptions, limitations
- `qgis/` – QGIS project files and styles
- `analysis/` – analysis scripts
- `mcp_server/` – custom MCP server code
- `app/` – application code (e.g. RAG interface)
- `tests/` – tests
- `outputs/maps/` – exported maps

## Rules

### Data and spatial
1. Use **EPSG:28191 (Palestine Grid)** for all spatial calculations (distances, areas, buffers).
2. **Never modify original files in `data/raw/`.** Treat them as read-only.
3. Store cleaned datasets in `data/processed/`.
4. The main geographic database is **`data/processed/nablus_health.gpkg`**.
5. Healthcare facility layers must include these fields:
   `fac_id`, `name_ar`, `name_en`, `type`, `operator`, `source`, `osm_date`.
6. Document data sources, download dates, assumptions and limitations (in `docs/`).
7. **Never invent geographic features, facilities or statistics.** If data is missing, say so.

### Working style
8. Explain technical operations in beginner-friendly language (the user is a university GIS student).
9. Use QGIS MCP to interact with the actual running QGIS application.
   The QGIS MCP plugin server must be started inside QGIS (port 9876) after each QGIS restart.
10. Before each major operation, explain the plan and **wait for approval**.
11. After each major operation, show the results and the relevant map.
12. Work one step at a time.
