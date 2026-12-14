"""
Nablus Healthcare Accessibility - project MCP server (read-only).

Launch (stdio, for MCP clients):   .venv\\Scripts\\python.exe -m mcp_server.server
All tools are read-only: no tool writes files, edits layers or runs commands.
"""
from __future__ import annotations

import logging
import sys
import traceback
from typing import Annotated, Any, Literal, Optional

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from . import documents, service
from .engine import ToolError

logging.basicConfig(stream=sys.stderr, level=logging.WARNING)   # stdout is reserved for the MCP protocol

mcp = FastMCP(
    "nablus-health-access",
    instructions=(
        "Read-only GIS tools for healthcare accessibility in the 7 PCBS localities of Nablus (Nablus city, Balata, 'Askar "
        "al Qadeem, 'Askar al Jadeed, 'Ein Beit el Ma camps, Zawata, Beit Wazan). Coordinates are WGS84 lon/lat. "
        "Categories: hospital, primary_care, pharmacy, dentist (Arabic names accepted). Methods: straight, network_distance, "
        "walk_constant, walk_terrain.  Population = PCBS 2020 projections; roads/facilities = OSM 2026-12-13. "
        "search_documents returns cited passages from official Ministry of Health documents. "
        "Always report the units, reference years and limitations returned. If status is not 'ok', explain the error and "
        "never substitute an invented value."),
)
RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)


# ------------------------------------------------------------------------------------------- typed schemas
class LonLat(BaseModel):
    lon: Annotated[float, Field(ge=-180, le=180, description="Longitude, WGS84 (EPSG:4326)")]
    lat: Annotated[float, Field(ge=-90, le=90, description="Latitude, WGS84 (EPSG:4326)")]


class ToolResponse(BaseModel):
    """Common envelope for every tool."""
    tool: str
    status: str = Field(description="'ok', 'no_results', 'unsnapped_location' or an error code (e.g. outside_coverage, "
                                    "invalid_geometry, year_not_available, unsupported_indicator, unsupported_category)")
    query: dict[str, Any] = Field(description="Normalised query actually evaluated")
    results: dict[str, Any] = Field(description="Tool-specific results (see README)")
    units: dict[str, Any] = Field(default_factory=dict)
    model: Optional[str] = Field(None, description="Model / method description")
    network_version: Optional[dict[str, Any]] = None
    data_sources: list[dict[str, Any]] = Field(default_factory=list)
    reference_dates: dict[str, Any] = Field(default_factory=dict, description="Population 2020 (PCBS); network/facilities 2026-12-13 (OSM)")
    assumptions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error: Optional[dict[str, Any]] = None
    geojson: Optional[dict[str, Any]] = Field(None, description="GeoJSON FeatureCollection, EPSG:4326 lon/lat")


Category = Annotated[str, Field(description="hospital | primary_care | pharmacy | dentist (Arabic e.g. مستشفى، عيادة، صيدلية، طبيب أسنان)")]
Version = Annotated[Literal["strict", "inclusive"], Field(description="Walking network version (default inclusive)")]
Elig = Annotated[Literal["baseline", "all_tagged"], Field(description="baseline = verified classes (default); all_tagged = OSM tags as-is (sensitivity)")]
Speed = Annotated[Optional[float], Field(None, ge=0.3, le=2.5, description="Flat walking speed m/s (default 1.35; slower reference 0.94)")]
Polygon = Annotated[Optional[dict[str, Any]], Field(None, description="GeoJSON Polygon/MultiPolygon geometry in EPSG:4326")]
Locality = Annotated[Optional[str], Field(None, description="Locality name (EN/AR) or PCBS code (6 digits) / LOCCODE (8 digits)")]


def _run(tool: str, fn, **kw) -> ToolResponse:
    try:
        return ToolResponse(**fn(**kw))
    except ToolError as e:
        return ToolResponse(**service.envelope(tool, {k: v for k, v in kw.items() if v is not None}, {}, status=e.code, sources=()),
                            error={"code": e.code, "message": str(e), **e.details})
    except Exception as e:      # never leak a stack trace as an answer
        logging.error("internal error in %s: %s", tool, traceback.format_exc())
        return ToolResponse(**service.envelope(tool, {}, {}, status="internal_error", sources=()),
                            error={"code": "internal_error", "message": f"{type(e).__name__}: {e}"})


def _pt(p: Optional[LonLat]):
    return None if p is None else {"lon": p.lon, "lat": p.lat}


# ------------------------------------------------------------------------------------------- tools
@mcp.tool(annotations=RO)
def list_layers() -> ToolResponse:
    """List the datasets the server uses (layer, file, feature count, CRS, date/source) and the spatial coverage."""
    return _run("list_layers", service.list_layers)


@mcp.tool(annotations=RO)
def find_facilities(
    categories: Annotated[Optional[list[str]], Field(None, description="Categories to include (default all four)")] = None,
    point: Annotated[Optional[LonLat], Field(None, description="Centre point (use with radius_m)")] = None,
    radius_m: Annotated[Optional[float], Field(None, gt=0, le=20000, description="Search radius in metres")] = None,
    polygon: Polygon = None,
    locality: Locality = None,
    distance_method: Annotated[Literal["straight", "network_distance"], Field(description="Radius measured straight or along the walking network")] = "straight",
    network_version: Version = "inclusive",
    eligibility: Elig = "baseline",
) -> ToolResponse:
    """Find mapped health facilities in an area: point + radius, a drawn polygon, or a locality. Returns counts by category,
    facility list (name AR/EN, category, operator - 'unknown' when not tagged, locality, distances) and GeoJSON."""
    return _run("find_facilities", service.find_facilities, categories=categories, point=_pt(point), radius_m=radius_m,
                polygon=polygon, locality=locality, distance_method=distance_method, network_version=network_version,
                eligibility=eligibility)


@mcp.tool(annotations=RO)
def nearest_facility(
    point: Annotated[LonLat, Field(description="Query location")],
    category: Category,
    method: Annotated[Literal["straight", "network_distance", "walk_constant", "walk_terrain"], Field(description="Ranking measure")] = "network_distance",
    network_version: Version = "inclusive",
    k: Annotated[int, Field(ge=1, le=20, description="Number of ranked facilities")] = 3,
    speed_m_s: Speed = None,
    eligibility: Elig = "baseline",
    include_routes: bool = True,
) -> ToolResponse:
    """Rank the k nearest facilities of a category from a location by straight-line distance, network distance, constant-speed
    walking time or terrain-adjusted (directional Tobler/FABDEM) walking time, with route geometries along the network."""
    return _run("nearest_facility", service.nearest_facility, point=_pt(point), category=category, method=method,
                network_version=network_version, k=k, speed_m_s=speed_m_s, eligibility=eligibility, include_routes=include_routes)


@mcp.tool(annotations=RO)
def service_area(
    category: Category,
    threshold: Annotated[float, Field(gt=0, description="Threshold value (minutes or metres, see unit)")],
    unit: Annotated[Literal["min", "m"], Field(description="'min' for walk_constant/walk_terrain, 'm' for network_distance")] = "min",
    method: Annotated[Literal["network_distance", "walk_constant", "walk_terrain"], Field(description="Network measure")] = "walk_terrain",
    network_version: Version = "inclusive",
    speed_m_s: Speed = None,
    eligibility: Elig = "baseline",
    locality: Locality = None,
    polygon: Polygon = None,
    include_geometry: bool = True,
    simplify_m: Annotated[float, Field(ge=0, le=20, description="Display-only line simplification tolerance (m)")] = 0.0,
) -> ToolResponse:
    """Network service area: the actual walking-network lines from which the nearest facility of a category is within the
    threshold (partial edges interpolated), plus covered/uncovered population (PCBS 2020). Not an approximate polygon."""
    return _run("service_area", service.service_area, category=category, threshold=threshold, unit=unit, method=method,
                network_version=network_version, speed_m_s=speed_m_s, eligibility=eligibility, locality=locality,
                polygon=polygon, include_geometry=include_geometry, simplify_m=simplify_m)


@mcp.tool(annotations=RO)
def coverage_gaps(
    category: Category,
    threshold: Annotated[float, Field(gt=0, description="Threshold (metres or minutes, see unit)")],
    unit: Annotated[Literal["m", "min"], Field(description="'m' for straight/network_distance, 'min' for walk models")] = "m",
    method: Annotated[Literal["straight", "network_distance", "walk_constant", "walk_terrain"], Field(description="Measure")] = "straight",
    network_version: Version = "inclusive",
    speed_m_s: Speed = None,
    eligibility: Elig = "baseline",
    locality: Locality = None,
    polygon: Polygon = None,
    include_geometry: bool = True,
    max_features: Annotated[int, Field(ge=0, le=5000, description="Max gap origins returned as GeoJSON (largest population first)")] = 500,
) -> ToolResponse:
    """Coverage gaps: population (PCBS 2020) and population origins beyond the threshold or without a network path, by
    locality. Residential-area dunams are NOT computed (no residential/planning polygons acquired)."""
    return _run("coverage_gaps", service.coverage_gaps, category=category, threshold=threshold, unit=unit, method=method,
                network_version=network_version, speed_m_s=speed_m_s, eligibility=eligibility, locality=locality,
                polygon=polygon, include_geometry=include_geometry, max_features=max_features)


@mcp.tool(annotations=RO)
def pcbs_indicator(
    indicator: Annotated[str, Field(description="population | population_change | population_growth_pct")],
    locality: Locality = None,
    year: Annotated[Optional[int], Field(None, description="Year for 'population' (available 2017-2021; default 2020)")] = None,
    year_from: Annotated[Optional[int], Field(None, description="Start year for change/growth")] = None,
    year_to: Annotated[Optional[int], Field(None, description="End year for change/growth")] = None,
    polygon: Polygon = None,
) -> ToolResponse:
    """PCBS locality indicators from the acquired 2017-2021 projection table (all 62 Nablus-governorate localities), with
    value type and source link. Years outside 2017-2021 are reported as not available (never extrapolated). A polygon
    returns a clearly-labelled 2020 grid-based estimate (not a PCBS figure)."""
    return _run("pcbs_indicator", service.pcbs_indicator, indicator=indicator, locality=locality, year=year,
                year_from=year_from, year_to=year_to, polygon=polygon)


@mcp.tool(annotations=RO)
def summarize_by(
    metric: Annotated[Literal["facilities_per_10k", "facility_count", "population_2020", "pct_population_within",
                              "median_value", "gap_population"], Field(description="Metric to rank localities by")],
    category: Annotated[Optional[str], Field(None, description="Category (default all four for counts)")] = None,
    threshold: Annotated[Optional[float], Field(None, gt=0, description="Threshold for pct_population_within/gap_population")] = None,
    unit: Annotated[Literal["min", "m"], Field(description="Unit of threshold / median")] = "min",
    method: Annotated[Literal["straight", "network_distance", "walk_constant", "walk_terrain"], Field(description="Measure")] = "walk_terrain",
    network_version: Version = "inclusive",
    speed_m_s: Speed = None,
    eligibility: Elig = "baseline",
    ascending: Annotated[Optional[bool], Field(None, description="Sort order (default: worst first)")] = None,
) -> ToolResponse:
    """Ranked comparison of the 7 study localities (e.g. facilities per 10,000 residents, % population within a threshold)."""
    return _run("summarize_by", service.summarize_by, metric=metric, category=category, threshold=threshold, unit=unit,
                method=method, network_version=network_version, speed_m_s=speed_m_s, eligibility=eligibility, ascending=ascending)


documents.register(mcp, RO, ToolResponse, _run)  # search_documents (8th tool): registered when the RAG index exists


def main():
    mcp.run("stdio")


if __name__ == "__main__":
    main()
