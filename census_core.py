"""
Data logic for the Census download app: Census API calls, TIGERweb boundaries,
joins and file exports. No Streamlit code here, so it can also be used from a
notebook or script.
"""

import io
import re
import tempfile
import time
import zipfile
from datetime import date
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests

from variable_groups import VARIABLE_GROUPS

API_BASE = "https://api.census.gov/data"
TIGER_BASE = "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb"

DATASETS = {
    "acs": {"path": "acs/acs5", "source": "ACS 5-year Estimates"},
    "dec": {"path": "dec/pl", "source": "2020 Decennial Census (P.L. 94-171)"},
}

GEOGRAPHIES = {
    "block group": {"api_for": "block group", "parts": ["state", "county", "tract", "block group"],
                    "layer": "Census Block Groups"},
    "tract": {"api_for": "tract", "parts": ["state", "county", "tract"], "layer": "Census Tracts"},
    "county": {"api_for": "county", "parts": ["state", "county"], "layer": "Counties"},
}

STATES = {
    "01": "Alabama", "02": "Alaska", "04": "Arizona", "05": "Arkansas", "06": "California",
    "08": "Colorado", "09": "Connecticut", "10": "Delaware", "11": "District of Columbia",
    "12": "Florida", "13": "Georgia", "15": "Hawaii", "16": "Idaho", "17": "Illinois",
    "18": "Indiana", "19": "Iowa", "20": "Kansas", "21": "Kentucky", "22": "Louisiana",
    "23": "Maine", "24": "Maryland", "25": "Massachusetts", "26": "Michigan", "27": "Minnesota",
    "28": "Mississippi", "29": "Missouri", "30": "Montana", "31": "Nebraska", "32": "Nevada",
    "33": "New Hampshire", "34": "New Jersey", "35": "New Mexico", "36": "New York",
    "37": "North Carolina", "38": "North Dakota", "39": "Ohio", "40": "Oklahoma", "41": "Oregon",
    "42": "Pennsylvania", "44": "Rhode Island", "45": "South Carolina", "46": "South Dakota",
    "47": "Tennessee", "48": "Texas", "49": "Utah", "50": "Vermont", "51": "Virginia",
    "53": "Washington", "54": "West Virginia", "55": "Wisconsin", "56": "Wyoming",
    "72": "Puerto Rico",
}

# PlanRVA's 8 member localities: Charles City, Chesterfield, Goochland, Hanover,
# Henrico, New Kent, Powhatan, and Richmond city.
PLANRVA_LOCALITIES = ["036", "041", "075", "085", "087", "127", "145", "760"]

# PlanRVA plus the Tri-Cities area (the broader set from the original notebook),
# kept for anyone who wants it: adds Prince George, Dinwiddie, Colonial Heights,
# Hopewell and Petersburg.
GREATER_RICHMOND_LOCALITIES = PLANRVA_LOCALITIES + ["149", "053", "570", "670", "730"]

# Back-compat alias - some older code may still refer to this name.
DEFAULT_VA_LOCALITIES = PLANRVA_LOCALITIES

# ACS special values (jam values) that mean "not available"
_MOE_CONTROLLED = -555555555   # MOE not applicable because the estimate is controlled -> 0
_JAM_THRESHOLD = -100000000

TIMEOUT = 90


class CensusError(Exception):
    """A problem worth showing to the user in plain words."""


def _group(g):
    """A topic is either a key in VARIABLE_GROUPS or a ready-made dict (any-table mode)."""
    return VARIABLE_GROUPS[g] if isinstance(g, str) else g


def _path(group):
    return group.get("path") or DATASETS[group["dataset"]]["path"]


def _source(group):
    return group.get("source") or DATASETS[group["dataset"]]["source"]


def _get(url, params=None, tries=4, want_json=False, **kw):
    """requests.get with retries: Census servers sometimes drop or blank a response."""
    last = None
    for attempt in range(tries):
        try:
            r = requests.get(url, params=params, timeout=TIMEOUT, **kw)
            if r.status_code >= 500:
                raise requests.HTTPError(f"server error {r.status_code}")
            if want_json:
                return r.json()
            return r
        except (requests.RequestException, ValueError) as e:
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise last


# ---------------------------------------------------------------------------
# Census API
# ---------------------------------------------------------------------------
def _api_get(url, params, key):
    params = dict(params)
    if key:
        params["key"] = key
    try:
        r = _get(url, params, allow_redirects=False)
    except requests.RequestException as e:
        raise CensusError(f"Could not reach the Census API: {e}") from e
    if r.status_code in (301, 302):
        where = r.headers.get("location", "")
        if "missing_key" in where:
            raise CensusError("The Census API needs an API key. Enter one in the sidebar.")
        if "invalid_key" in where:
            raise CensusError("The Census API rejected the API key. Check it for typos, "
                              "or activate it from the email the Census Bureau sent you.")
        raise CensusError(f"The Census API redirected the request unexpectedly ({where}).")
    if r.status_code == 204:
        raise CensusError("The Census API returned no data for this selection.")
    if r.status_code != 200:
        msg = r.text.strip()[:300]
        raise CensusError(f"Census API error {r.status_code}: {msg}")
    try:
        return r.json()
    except ValueError as e:
        raise CensusError("The Census API returned something that is not data: "
                          f"{r.text.strip()[:200]}") from e


def acs_years_available(first=2019, last=None):
    """ACS 5-year vintages that exist on the API (metadata calls need no key)."""
    last = last or date.today().year
    years = []
    for y in range(first, last + 1):
        try:
            r = requests.get(f"{API_BASE}/{y}/acs/acs5.json", timeout=20)
            if r.status_code == 200 and r.headers.get("content-type", "").startswith("application/json"):
                years.append(str(y))
        except requests.RequestException:
            pass
    return years


def list_counties(state, year, dataset, key):
    """Return {county_fips: short name} for a state, e.g. {'760': 'Richmond'}."""
    data = _api_get(f"{API_BASE}/{year}/{DATASETS[dataset]['path']}",
                    {"get": "NAME", "for": "county:*", "in": f"state:{state}"}, key)
    full = {county: name.split(",")[0] for name, _st, county in data[1:]}
    short = {}
    for county, name in full.items():
        s = re.sub(r" (County|city|Parish|Borough|Census Area|City and Borough|Municipality|Municipio)$",
                   "", name)
        short[county] = s
    # Keep the full name when two places would share a short name
    # (e.g. Richmond city vs Richmond County, Virginia)
    counts = pd.Series(short).value_counts()
    out = {c: (full[c] if counts[s] > 1 else s) for c, s in short.items()}
    return dict(sorted(out.items(), key=lambda kv: kv[1]))


# ---------------------------------------------------------------------------
# Any ACS table by number (B25064, C17002, S1701, DP04, ...)
# ---------------------------------------------------------------------------
TABLE_TYPES = [  # (prefix, API path, label, smallest geography)
    ("DP", "acs/acs5/profile", "ACS 5-year Data Profile", "tract"),
    ("CP", "acs/acs5/cprofile", "ACS 5-year Comparison Profile", "county"),
    ("S", "acs/acs5/subject", "ACS 5-year Subject Table", "tract"),
    ("B", "acs/acs5", "ACS 5-year Estimates", "block group"),
    ("C", "acs/acs5", "ACS 5-year Estimates", "block group"),
]
_table_cache = {}


def clean_label(label):
    """'Estimate!!Total:!!Male:' -> 'Total > Male'; MOE and percent labels say so."""
    parts = [p.strip().rstrip(":") for p in label.split("!!")]
    kind, rest = parts[0], " > ".join(p for p in parts[1:] if p)
    if kind == "Estimate":
        return rest or label
    if kind == "Margin of Error":
        return f"Margin of error (90%): {rest}"
    if kind == "Percent":
        return f"Percent: {rest}"
    if kind == "Percent Margin of Error":
        return f"Margin of error (90%) of percent: {rest}"
    return " > ".join(p for p in parts if p)


def table_info(year, table):
    """Look up a table's title and columns (metadata calls need no key)."""
    table = table.strip().upper()
    if not re.fullmatch(r"[A-Z]{1,2}\d{2,5}[A-Z]?(_\d+)?", table):
        raise CensusError(f"“{table}” doesn't look like a table number. Examples: B25064, S1701, DP04.")
    kind = next((t for t in TABLE_TYPES if table.startswith(t[0])), None)
    if not kind:
        raise CensusError("Table numbers start with B, C, S, DP or CP, for example B25064.")
    prefix, path, source, smallest = kind
    k = (year, table)
    if k in _table_cache:
        return _table_cache[k]
    try:
        r = _get(f"{API_BASE}/{year}/{path}/groups/{table}.json")
    except requests.RequestException as e:
        raise CensusError(f"Could not reach the Census API: {e}") from e
    if r.status_code == 404:
        raise CensusError(f"Table {table} is not in the {year} ACS 5-year data. Check the number "
                          "at data.census.gov.")
    try:
        variables = r.json()["variables"]
    except (ValueError, KeyError) as e:
        raise CensusError(f"Could not read the Census description of table {table}.") from e
    title = ""
    try:  # the table list gives a clean title (subject tables have messy per-column concepts)
        groups = _get(f"{API_BASE}/{year}/{path}/groups.json", want_json=True).get("groups", [])
        title = next((g["description"] for g in groups if g["name"] == table), "")
    except (requests.RequestException, ValueError):
        pass
    est = sorted(v for v in variables if v.startswith(table + "_") and v.endswith("E"))
    moe = sorted(v for v in variables if v.startswith(table + "_") and v.endswith("M"))
    if not title and est:
        title = variables[est[0]].get("concept", "")
    info = {
        "table": table, "path": path, "source": source, "smallest": smallest,
        "title": title.strip() or table,
        "estimates": est, "moes": moe,
        "labels": {v: clean_label(variables[v]["label"]) for v in est + moe},
    }
    _table_cache[k] = info
    return info


# ---------------------------------------------------------------------------
# Any decennial (U.S. Census) table by number (P1, P12, H1, PCT12, DP1, ...)
# ---------------------------------------------------------------------------
# Only years TIGERweb has boundaries for are offered - there is no map to
# draw for anything older. Each source also says how to tell a real data
# column from an annotation/footnote flag: 2020-era files mark a flag by
# adding an extra "A" to the real suffix (N -> NA, C -> CA); 2000/2010-era
# files mark one with a separate "ERR" suffix instead.
DECENNIAL_YEARS = ["2020", "2010", "2000"]
DECENNIAL_SOURCES_BY_YEAR = {
    "2020": [
        ("dec/pl", "2020 Census Redistricting Data (PL 94-171)", "block group", "A"),
        ("dec/dhc", "2020 Census Demographic and Housing Characteristics", "block group", "A"),
        ("dec/dp", "2020 Census Demographic Profile", "tract", "A"),
    ],
    "2010": [
        ("dec/pl", "2010 Census Redistricting Data (PL 94-171)", "block group", "ERR"),
        ("dec/sf1", "2010 Census Summary File 1", "block group", "ERR"),
    ],
    "2000": [
        ("dec/pl", "2000 Census Redistricting Data (PL 94-171)", "block group", None),
        ("dec/sf1", "2000 Census Summary File 1", "block group", None),
        ("dec/sf3", "2000 Census Summary File 3 (sample data)", "tract", None),
    ],
}
# TIGERweb (the Census Bureau's boundary service) only publishes map layers
# for 2020 and 2010. 2000 and older decennial tables exist in the data API
# but have no matching map service - those years are data-table only.
DECENNIAL_HAS_BOUNDARIES = {"2020": True, "2010": True, "2000": False}
_dec_table_cache = {}


def decennial_years_for(table):
    """Which of the supported decennial years actually have this table, in
    the app's year order (newest first). Used to build the year dropdown
    once someone has typed a table number."""
    table = table.strip().upper()
    years = []
    for year in DECENNIAL_YEARS:
        for path, *_ in DECENNIAL_SOURCES_BY_YEAR[year]:
            try:
                r = _get(f"{API_BASE}/{year}/{path}/groups/{table}.json")
            except requests.RequestException:
                continue
            if r.status_code == 200:
                years.append(year)
                break
    return years


def decennial_table_info(year, table):
    table = table.strip().upper()
    if not re.fullmatch(r"[A-Z]{1,4}\d{1,4}[A-Z]{0,2}", table):
        raise CensusError(f"“{table}” doesn't look like a decennial table number. "
                          "Examples: P1 (race), P12 (age/sex), H1 (housing), DP1 (profile).")
    if year not in DECENNIAL_SOURCES_BY_YEAR:
        raise CensusError(f"{year} isn't a supported decennial Census year. "
                          f"Choose from: {', '.join(DECENNIAL_YEARS)}.")
    k = (year, table)
    if k in _dec_table_cache:
        return _dec_table_cache[k]
    tried = []
    for path, source, smallest, ann_suffix in DECENNIAL_SOURCES_BY_YEAR[year]:
        try:
            r = _get(f"{API_BASE}/{year}/{path}/groups/{table}.json")
        except requests.RequestException as e:
            tried.append(f"{source}: could not reach it ({e})")
            continue
        if r.status_code == 404:
            tried.append(f"{source}: no table {table}")
            continue
        if r.status_code != 200:
            tried.append(f"{source}: error {r.status_code}")
            continue
        try:
            variables = r.json()["variables"]
        except (ValueError, KeyError):
            tried.append(f"{source}: could not read its description of {table}")
            continue
        title = ""
        try:
            g2 = _get(f"{API_BASE}/{year}/{path}/groups.json", want_json=True)
            title = next((g["description"] for g in g2.get("groups", []) if g["name"] == table), "")
        except (requests.RequestException, ValueError):
            pass
        data_vars = sorted(v for v in variables if v not in ("GEO_ID", "NAME")
                          and (not ann_suffix or not v.endswith(ann_suffix)))
        if not title and data_vars:
            title = variables[data_vars[0]].get("concept", "")
        info = {
            "table": table, "year": year, "path": path, "source": source, "smallest": smallest,
            "title": (title or table).strip(), "variables": data_vars,
            "labels": {v: clean_label(variables[v]["label"]) for v in data_vars},
        }
        _dec_table_cache[k] = info
        return info
    raise CensusError(f"Table {table} is not in any {year} Census file. Checked: "
                      f"{'; '.join(tried)}. Check the number at data.census.gov.")


def decennial_custom_group(year, table):
    """Build a topic for any decennial table, in the same shape as a
    VARIABLE_GROUPS entry - no margin-of-error variant, since the decennial
    Census is a full count, not a sample."""
    info = decennial_table_info(year, table)
    cols = info["variables"]
    return {
        "label": f"{info['table']}: {info['title']}",
        "description": f"{info['source']}, table {info['table']}, {len(cols)} columns.",
        "dataset": "dec", "path": info["path"], "source": info["source"],
        "table": info["table"], "smallest": info["smallest"], "year": year,
        "variables": [f"group({info['table']})"],
        "rename_map": {v: v for v in cols},
        "definitions": {v: info["labels"][v] for v in cols},
        "map_field": cols[0] if cols else None,
    }


def custom_group(year, table, include_moe=True):
    """Build a topic for any table, in the same shape as VARIABLE_GROUPS entries."""
    info = table_info(year, table)
    cols = sorted(info["estimates"] + (info["moes"] if include_moe else []))
    return {
        "label": f"{info['table']}: {info['title']}",
        "description": f"{info['source']} table {info['table']}, {len(info['estimates'])} estimates.",
        "dataset": "acs", "path": info["path"], "source": info["source"], "table": info["table"],
        "variables": [f"group({info['table']})"],
        "rename_map": {v: v for v in cols},
        "definitions": {v: info["labels"][v] for v in cols},
        "map_field": info["estimates"][0] if info["estimates"] else None,
    }


def fetch_census(group_key, state, counties, geography, year, key):
    """Download one topic for the chosen localities and return (DataFrame, request URL)."""
    group = _group(group_key)
    dataset = group["dataset"]
    geo = GEOGRAPHIES[geography]
    url = f"{API_BASE}/{year}/{_path(group)}"
    counties_str = ",".join(counties)

    if geography == "county":
        params = {"for": f"county:{counties_str}", "in": f"state:{state}"}
    else:
        params = {"for": f"{geo['api_for']}:*", "in": f"state:{state} county:{counties_str}"}
    params["get"] = ",".join(group["variables"])

    data = _api_get(url, params, key)
    df = pd.DataFrame(data[1:], columns=data[0])
    shown_url = requests.Request("GET", url, params=params).prepare().url

    missing = [v for v in group["rename_map"] if v not in df.columns]
    if missing:
        raise CensusError(f"These variables are not in the {year} data: {', '.join(missing[:8])}")

    df["GEOID"] = df[geo["parts"]].astype(str).agg("".join, axis=1)
    out = df[["GEOID", "state", "county"] + [p for p in geo["parts"][2:]]].copy()
    out = out.rename(columns={"block group": "blockgroup"})

    for var, name in group["rename_map"].items():
        vals = pd.to_numeric(df[var], errors="coerce")
        if var.endswith("M"):
            vals = vals.mask(vals == _MOE_CONTROLLED, 0)
        vals = vals.mask(vals <= _JAM_THRESHOLD)
        if (vals.dropna() % 1 == 0).all():
            out[name] = vals.round().astype("Int64")
        else:
            out[name] = vals.astype("Float64")

    if group.get("derive"):
        out = group["derive"](out)

    # Hand back the original Census variable codes as column names, not the
    # readable names used internally - matching what data.census.gov shows.
    reverse = {v: k for k, v in group["rename_map"].items() if k != v}
    out = out.rename(columns=reverse)
    return out, shown_url


# ---------------------------------------------------------------------------
# TIGERweb boundaries
# ---------------------------------------------------------------------------
def _tiger_service(dataset, year):
    if dataset == "dec":
        return f"{TIGER_BASE}/tigerWMS_Census{year}/MapServer"
    if year == "2020":     # 2020 ACS uses 2020 Census boundaries
        return f"{TIGER_BASE}/tigerWMS_Census2020/MapServer"
    return f"{TIGER_BASE}/tigerWMS_ACS{year}/MapServer"


def _layer_id(service, layer_name):
    try:
        info = _get(service, {"f": "json"}, want_json=True)
    except (requests.RequestException, ValueError) as e:
        raise CensusError(f"Could not reach the Census boundary service: {e}") from e
    for layer in info.get("layers", []):
        if layer["name"] == layer_name:
            return layer["id"]
    raise CensusError(f"No '{layer_name}' boundaries found at {service}.")


def fetch_boundaries(state, counties, geography, year, dataset):
    """Download boundary polygons from TIGERweb, paging through large results."""
    service = _tiger_service(dataset, year)
    layer = _layer_id(service, GEOGRAPHIES[geography]["layer"])
    where = f"STATE = '{state}' AND COUNTY IN ({','.join(repr(c) for c in counties)})"
    features, offset, page = [], 0, 1000
    while True:
        params = {"where": where, "outFields": "GEOID,NAME,AREALAND,AREAWATER",
                  "outSR": "4326", "f": "geojson", "resultOffset": offset,
                  "resultRecordCount": page, "orderByFields": "GEOID"}
        try:
            js = _get(f"{service}/{layer}/query", params, want_json=True)
        except (requests.RequestException, ValueError) as e:
            raise CensusError(f"Could not download boundaries: {e}") from e
        if "error" in js:
            raise CensusError(f"Boundary service error: {js['error'].get('message')}")
        batch = js.get("features", [])
        features.extend(batch)
        if len(batch) < page:
            break
        offset += page
    if not features:
        raise CensusError("The boundary service returned no shapes for this selection.")
    gdf = gpd.GeoDataFrame.from_features(features, crs="EPSG:4326")
    gdf = gdf.rename(columns={"NAME": "GEO_NAME"})
    gdf["AREALAND"] = pd.to_numeric(gdf["AREALAND"], errors="coerce")
    gdf["AREAWATER"] = pd.to_numeric(gdf["AREAWATER"], errors="coerce")
    return gdf[["GEOID", "GEO_NAME", "AREALAND", "AREAWATER", "geometry"]]


# ---------------------------------------------------------------------------
# Whole pipeline
# ---------------------------------------------------------------------------
def build_dataset(group_key, state, counties, county_names, geography, year, key):
    group = _group(group_key)
    dataset = group["dataset"]
    has_boundaries = DECENNIAL_HAS_BOUNDARIES.get(year, True) if dataset == "dec" else True

    data, url = fetch_census(group_key, state, counties, geography, year, key)

    data.insert(1, "locality", data["county"].map(county_names))
    data.insert(2, "year", year)
    data.insert(3, "source", _source(group))
    data = data.drop(columns=["state", "county", "tract", "blockgroup"], errors="ignore")

    notes = {
        "has_boundaries": has_boundaries,
        "url": url.replace(f"key={key}", "key=YOUR_KEY") if key else url,
    }

    if not has_boundaries:
        cols = ["GEOID", "locality", "year", "source"]
        data = data[cols + [c for c in data.columns if c not in cols]]
        notes.update({"rows_data": len(data), "rows_shapes": 0, "rows_joined": len(data),
                      "no_shape": [], "no_data": []})
        return data, notes

    shapes = fetch_boundaries(state, counties, geography, year, dataset)
    merged = shapes.merge(data, on="GEOID", how="inner")
    merged = gpd.GeoDataFrame(merged, geometry="geometry", crs="EPSG:4326")
    cols = ["GEOID", "GEO_NAME", "locality", "year", "source"]
    merged = merged[cols + [c for c in merged.columns if c not in cols]]

    notes.update({
        "rows_data": len(data),
        "rows_shapes": len(shapes),
        "rows_joined": len(merged),
        "no_shape": sorted(set(data["GEOID"]) - set(shapes["GEOID"])),
        "no_data": sorted(set(shapes["GEOID"]) - set(data["GEOID"])),
    })
    return merged, notes


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------
def shapefile_names(columns, table=None):
    """Shapefile field names max out at 10 characters. Make short, unique names."""
    out, used = {}, set()
    for c in columns:
        if c == "geometry":
            continue
        base = re.sub(r"[^A-Za-z0-9_]", "_", c)
        if table and base.startswith(table + "_"):
            rest = base[len(table) + 1:]
            m = re.fullmatch(r"(\d+)([A-Z]+)", rest)
            base = m.group(2) + m.group(1) if m else rest   # 001E -> E001, 0001PE -> PE0001
        if len(base) > 10:
            body, suf = (base[:-4], "_M") if base.endswith("_MOE") else (base, "")
            if len(body) + len(suf) > 10:
                body = body.replace("_", "")      # RENT_30_34_MOE -> RENT3034_M
            base = body[: 10 - len(suf)] + suf
        name, n = base, 1
        while name.upper() in used:
            suffix = str(n)
            name = base[: 10 - len(suffix)] + suffix
            n += 1
        used.add(name.upper())
        out[c] = name
    return out


def data_dictionary(gdf, group_key):
    group = _group(group_key)
    forward = group["rename_map"]  # Census variable code -> readable name used internally
    base_defs = {
        "GEOID": "Census geographic identifier (join key)",
        "GEO_NAME": "Census name of the area",
        "locality": "County or independent city",
        "year": "Data year (end year of the ACS 5-year period, or the decennial Census year)",
        "source": "Census product the data comes from",
        "AREALAND": "Land area in square meters",
        "AREAWATER": "Water area in square meters",
    }
    shp = shapefile_names(gdf.columns, group.get("table"))
    rows = []
    for c in gdf.columns:
        if c == "geometry":
            continue
        friendly = forward.get(c, c)
        rows.append({
            "Field Name": c,
            "Shapefile Field": shp[c],
            "Census Variable": c if c in forward else ("calculated" if friendly in group["definitions"] else ""),
            "Description": group["definitions"].get(friendly, base_defs.get(c, "")),
        })
    return pd.DataFrame(rows)


def to_excel(gdf, group_key, about):
    from openpyxl.utils import get_column_letter
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        table = pd.DataFrame(gdf.drop(columns="geometry", errors="ignore"))
        table.to_excel(xw, sheet_name="Data", index=False)
        data_dictionary(gdf, group_key).to_excel(xw, sheet_name="README", index=False)
        pd.DataFrame(list(about.items()), columns=["Item", "Value"]).to_excel(
            xw, sheet_name="About", index=False)
        for sheet, widths in (("Data", [13] * len(table.columns)),
                              ("README", [22, 16, 18, 90]), ("About", [22, 120])):
            ws = xw.sheets[sheet]
            ws.freeze_panes = "A2"
            for i, w in enumerate(widths, start=1):
                ws.column_dimensions[get_column_letter(i)].width = w
    return buf.getvalue()


SHP_MAX_FIELDS = 254


def shapefile_columns(gdf, group_key):
    """Columns that fit in a shapefile (max 255 fields): drop margins of error first if needed."""
    group = _group(group_key)
    cols = [c for c in gdf.columns if c != "geometry"]
    if len(cols) > SHP_MAX_FIELDS:
        moe = {k for k in group["rename_map"] if k.endswith("M")} | {c for c in cols if c.endswith("_MOE")}
        cols = [c for c in cols if c not in moe]
    return cols[:SHP_MAX_FIELDS], len([c for c in gdf.columns if c != "geometry"])


def to_shapefile_zip(gdf, group_key, name):
    group = _group(group_key)
    cols, _total = shapefile_columns(gdf, group_key)
    gdf = gdf[cols + ["geometry"]]
    names = shapefile_names(gdf.columns, group.get("table"))
    out = gdf.rename(columns=names)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"{name}.shp"
        out.to_file(path, engine="pyogrio")
        data_dictionary(gdf, group_key).to_csv(Path(tmp) / f"{name}_fields.csv", index=False)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in sorted(Path(tmp).iterdir()):
                z.write(f, f.name)
    return buf.getvalue()


def to_geopackage(gdf, name):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / f"{name}.gpkg"
        gdf.to_file(path, layer=name, driver="GPKG", engine="pyogrio")
        return path.read_bytes()


def to_csv(gdf):
    return pd.DataFrame(gdf.drop(columns="geometry", errors="ignore")).to_csv(index=False).encode("utf-8")
