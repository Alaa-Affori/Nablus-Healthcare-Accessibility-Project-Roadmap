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

from . import service
from .engine import ToolError

logging.basicConfig(stream=sys.stderr, level=logging.WARNING)   # stdout is reserved for the MCP protocol

mcp = FastMCP(
    "nablus-health-access",
    instructions=(
        "Read-only GIS tools for healthcare accessibility in the 7 PCBS localities of Nablus (Nablus city, Balata, 'Askar "
        "al Qadeem, 'Askar al Jadeed, 'Ein Beit el Ma camps, Zawata, Beit Wazan). Coordinates are WGS84 lon/lat. "
        "Categories: hospital, primary_care, pharmacy, dentist (Arabic names accepted). Methods: straight, network_distance, "
        "walk_constant, walk_terrain. Route tools: compare_routes (shortest vs fastest to one facility), closure_reroute "
        "(hypothetical segment closure, simulation only), reachable_facilities (all facilities within a time), "
        "compare_straight_network (straight-line vs walking nearest), network_segment (segment at a clicked location). "
        "Locations by name: resolve_location (Arabic/English place names -> verified index points; never guess coordinates), "
        "route_to_facility (walking route from a point to one named facility). "
        "Documents: search_documents (plans and studies about Nablus, quoted with year and page). "
        "Population = PCBS 2020 projections; roads/facilities = OSM 2026-12-13. "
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
        return ToolResponse(**service.envelope(tool, {k: v for k, v in kw.items() if v is not None and k not in ("_fn", "_tool")}, {}, status=e.code, sources=()),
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
    return _run("service_area", service.cached, _tool="service_area", _fn=service.service_area, category=category, threshold=threshold, unit=unit, method=method,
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
    return _run("coverage_gaps", service.cached, _tool="coverage_gaps", _fn=service.coverage_gaps, category=category, threshold=threshold, unit=unit, method=method,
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
    return _run("summarize_by", service.cached, _tool="summarize_by", _fn=service.summarize_by, metric=metric, category=category, threshold=threshold, unit=unit,
                method=method, network_version=network_version, speed_m_s=speed_m_s, eligibility=eligibility, ascending=ascending)


Facility = Annotated[Optional[str], Field(None, description="Facility fac_id or name (Arabic/English); default = the nearest one")]


@mcp.tool(annotations=RO)
def compare_routes(
    point: Annotated[LonLat, Field(description="Origin")],
    category: Category = "hospital",
    facility: Facility = None,
    network_version: Version = "inclusive",
    speed_m_s: Speed = None,
    eligibility: Elig = "baseline",
) -> ToolResponse:
    """Compare the SHORTEST-distance route and the FASTEST slope-adjusted (Tobler/FABDEM) route from one origin to the SAME
    facility on the same network and speed. Distance and both times are summed along each route's own geometry; reports
    whether both criteria choose the same path. Two route layers (shortest / fastest)."""
    return _run("compare_routes", service.compare_routes, point=_pt(point), category=category, facility=facility,
                network_version=network_version, speed_m_s=speed_m_s, eligibility=eligibility)


@mcp.tool(annotations=RO)
def network_segment(
    point: Annotated[LonLat, Field(description="Clicked location")],
    network_version: Version = "inclusive",
    max_m: Annotated[float, Field(gt=0, le=100, description="Max distance from the click to the segment (m)")] = 30.0,
) -> ToolResponse:
    """Return the physical walking-network segment nearest to a clicked location (id, OSM highway type, length, geometry),
    used to choose a hypothetical closure."""
    return _run("network_segment", service.network_segment, point=_pt(point), network_version=network_version, max_m=max_m)


@mcp.tool(annotations=RO)
def closure_reroute(
    point: Annotated[LonLat, Field(description="Origin")],
    closed_point: Annotated[Optional[LonLat], Field(None, description="Location on the segment to close (nearest segment is used)")] = None,
    closed_edge_uid: Annotated[Optional[str], Field(None, description="physical_edge_uid of the segment to close (from network_segment)")] = None,
    category: Category = "hospital",
    facility: Facility = None,
    method: Annotated[Literal["network_distance", "walk_constant", "walk_terrain"], Field(description="Route criterion")] = "walk_terrain",
    network_version: Version = "inclusive",
    speed_m_s: Speed = None,
    eligibility: Elig = "baseline",
) -> ToolResponse:
    """HYPOTHETICAL closure simulation: original route to a facility, then the alternative route to the SAME facility with one
    physical segment excluded in both directions (simulation only; the shared network is not modified). Reports the change
    in distance and time, or why the origin/destination cannot connect or no alternative exists."""
    return _run("closure_reroute", service.closure_reroute, point=_pt(point), closed_point=_pt(closed_point),
                closed_edge_uid=closed_edge_uid, category=category, facility=facility, method=method,
                network_version=network_version, speed_m_s=speed_m_s, eligibility=eligibility)


@mcp.tool(annotations=RO)
def reachable_facilities(
    point: Annotated[LonLat, Field(description="Origin")],
    categories: Annotated[Optional[list[str]], Field(None, description="Categories (default primary_care + pharmacy)")] = None,
    threshold: Annotated[float, Field(gt=0, description="Time (min) or distance (m) limit")] = 15,
    unit: Annotated[Literal["min", "m"], Field(description="'min' for walk models, 'm' for network_distance")] = "min",
    method: Annotated[Literal["network_distance", "walk_constant", "walk_terrain"], Field(description="Measure")] = "walk_terrain",
    network_version: Version = "inclusive",
    speed_m_s: Speed = None,
    eligibility: Elig = "baseline",
    max_routes: Annotated[int, Field(ge=0, le=30, description="Routes drawn (display limit; all facilities are always listed)")] = 5,
    route_fac_id: Annotated[Optional[str], Field(None, description="Draw only this facility's route")] = None,
) -> ToolResponse:
    """ALL facilities of the categories reachable from one origin within a walking time/distance (found before any display
    limit), sorted by walking time, with names, types, times, route distances along each route, and route geometries."""
    return _run("reachable_facilities", service.reachable_facilities, point=_pt(point), categories=categories, threshold=threshold,
                unit=unit, method=method, network_version=network_version, speed_m_s=speed_m_s, eligibility=eligibility,
                max_routes=max_routes, route_fac_id=route_fac_id)


@mcp.tool(annotations=RO)
def compare_straight_network(
    point: Annotated[LonLat, Field(description="Origin")],
    category: Category = "hospital",
    network_version: Version = "inclusive",
    speed_m_s: Speed = None,
    eligibility: Elig = "baseline",
) -> ToolResponse:
    """Nearest facility by straight-line (air) distance vs by walking-network distance, with BOTH distances and their
    difference for every facility (same destination), and the nearest facility actually connected in the modeled network."""
    return _run("compare_straight_network", service.compare_straight_network, point=_pt(point), category=category,
                network_version=network_version, speed_m_s=speed_m_s, eligibility=eligibility)


@mcp.tool(annotations=RO)
def resolve_location(
    question: Annotated[Optional[str], Field(None, description="A whole question: origin ('أنا عند ...', 'I am near ...', "
                                                                "'من ... لـ ...', 'بين ... و ...'), destination and 'where is' target are found")] = None,
    name: Annotated[Optional[str], Field(None, description="One place name (street, landmark, square, campus, neighbourhood, "
                                                           "facility, locality; Arabic or English)")] = None,
    near_street: Annotated[Optional[str], Field(None, description="place_id of a street: prefer matches close to it")] = None,
) -> ToolResponse:
    """Resolve place names to verified points of the offline place index (OSM + PCBS data in the project). Returns status
    resolved / ambiguous (options) / needs_detail (long street or large area: options) / outside_coverage / unknown
    (suggestions), the point (lon/lat), type, source, confidence and match method. No coordinates are ever guessed."""
    return _run("resolve_location", service.resolve_location, question=question, name=name, near_street=near_street)


@mcp.tool(annotations=RO)
def route_to_facility(
    point: Annotated[LonLat, Field(description="Origin")],
    facility: Annotated[str, Field(description="fac_id or facility name (Arabic/English)")],
    category: Annotated[Optional[str], Field(None, description="Optional category to restrict a name search")] = None,
    method: Annotated[Literal["walk_terrain", "network_distance", "walk_constant"], Field(description="walk_terrain = fastest "
                                                                                              "slope-adjusted route (default)")] = "walk_terrain",
    network_version: Version = "inclusive",
    speed_m_s: Speed = None,
    eligibility: Elig = "baseline",
    origin_label: Annotated[Optional[str], Field(None, description="Label of the origin (echoed only)")] = None,
) -> ToolResponse:
    """Walking route from a point to ONE named facility: route geometry, network distance, slope-adjusted and constant-speed
    walking times (same network matrices as nearest_facility)."""
    return _run("route_to_facility", service.route_to_facility, point=_pt(point), facility=facility, category=category,
                method=method, network_version=network_version, speed_m_s=speed_m_s, eligibility=eligibility,
                origin_label=origin_label)


@mcp.tool(annotations=RO)
def search_documents(
    question: Annotated[str, Field(min_length=1, max_length=500, description="Question or keywords, Arabic or English")],
    k: Annotated[int, Field(ge=1, le=8, description="Maximum number of passages (default 5)")] = 5,
) -> ToolResponse:
    """Search municipal plans, studies and camp/village profiles about Nablus for WHY access is difficult, what is PLANNED and
    what studies FOUND. Returns quoted passages with title, publisher, year, PDF page and URL; 'no_results' when the documents
    do not cover the question. Not for distances, counts or routes: use the GIS tools."""
    return _run("search_documents", service.search_documents, question=question, k=k)


def main():
    mcp.run("stdio")


if __name__ == "__main__":
    main()
