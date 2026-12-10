"""
Census Data Download - a point-and-click version of the ACS block group notebook.

Run with:   streamlit run app.py
"""

import os
from datetime import datetime

import numpy as np
import pandas as pd
import pydeck as pdk
import streamlit as st

import census_core as cc
from variable_groups import VARIABLE_GROUPS

st.set_page_config(page_title="Census Data Download", page_icon="🗺️", layout="wide")

# Sequential blue ramp (light -> dark) for the map; gray = no data
MAP_COLORS = ["#b7d3f6", "#6da7ec", "#3987e5", "#256abf", "#104281"]
NO_DATA = "#c9c8c3"


def hex_rgb(h, alpha=200):
    h = h.lstrip("#")
    return [int(h[i:i + 2], 16) for i in (0, 2, 4)] + [alpha]


# ---------------------------------------------------------------------------
# Cached data calls
# ---------------------------------------------------------------------------
@st.cache_data(ttl=24 * 3600, show_spinner=False)
def acs_years():
    return cc.acs_years_available() or ["2024", "2023", "2022", "2021", "2020", "2019"]


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def counties(state, year, dataset, key):
    return cc.list_counties(state, year, dataset, key)


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def custom_group(year, table, include_moe):
    return cc.custom_group(year, table, include_moe)


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def dec_custom_group(year, table):
    return cc.decennial_custom_group(year, table)


@st.cache_data(ttl=24 * 3600, show_spinner=False)
def dec_years_for(table):
    return cc.decennial_years_for(table)


@st.cache_data(ttl=3600, show_spinner=False, max_entries=20)
def build(group_key, custom, state, county_codes, county_names, geography, year, key):
    if custom:
        kind = custom[0]
        group = custom_group(year, custom[1], custom[2]) if kind == "acs" else dec_custom_group(custom[2], custom[1])
    else:
        group = group_key
    return cc.build_dataset(group, state, list(county_codes), county_names, geography, year, key)


ANY_TABLE = "__any_table__"
ANY_DEC_TABLE = "__any_dec_table__"
GEO_ORDER = ["block group", "tract", "county"]

# ---------------------------------------------------------------------------
# Deep-link support: a link like
#   https://.../?table=B01002&year=2024&geo=tract
# pre-fills the form, so an AI assistant (or anyone else) can hand someone
# straight into a ready-to-run lookup instead of them typing it in by hand.
# Applied once per browser session, so it never fights with later edits.
# ---------------------------------------------------------------------------
if "deep_link_applied" not in st.session_state:
    st.session_state["deep_link_applied"] = True
    qp = st.query_params
    qp_topic = (qp.get("topic") or "").strip()
    qp_table = (qp.get("table") or "").strip().upper()
    qp_dectable = (qp.get("dectable") or "").strip().upper()
    qp_year = (qp.get("year") or "").strip()
    qp_geo = (qp.get("geo") or "").strip().lower()
    if qp_topic in VARIABLE_GROUPS:
        st.session_state["topic_select"] = qp_topic
    elif qp_dectable:
        st.session_state["topic_select"] = ANY_DEC_TABLE
        st.session_state["dec_table_number_input"] = qp_dectable
        if qp_year:
            st.session_state["dec_year_select"] = qp_year
    elif qp_table:
        st.session_state["topic_select"] = ANY_TABLE
        st.session_state["table_number_input"] = qp_table
    if qp_year:
        st.session_state["year_select"] = qp_year
    if qp_geo in GEO_ORDER:
        st.session_state["geo_radio"] = qp_geo


def default_key():
    try:
        if "CENSUS_API_KEY" in st.secrets:
            return st.secrets["CENSUS_API_KEY"]
    except Exception:
        pass
    return os.environ.get("CENSUS_API_KEY", "")


# ---------------------------------------------------------------------------
# Sidebar: API key and help
# ---------------------------------------------------------------------------
with st.sidebar:
    st.header("Census API key")
    api_key = st.text_input(
        "API key", value=default_key(), type="password",
        help="Free from the Census Bureau. Get one at api.census.gov/data/key_signup.html",
    ).strip()
    if not api_key:
        st.info("The Census API needs a free key. "
                "[Request one here](https://api.census.gov/data/key_signup.html); "
                "it arrives by email within a few minutes.")
    st.divider()
    st.markdown(
        "**How it works**\n\n"
        "1. Pick a topic, year and area.\n"
        "2. Click **Get data**.\n"
        "3. Check the map and table.\n"
        "4. Download a shapefile or GeoPackage for ArcGIS/QGIS, or an Excel file.\n\n"
        "Data: U.S. Census Bureau API. Boundaries: Census TIGERweb."
    )

# ---------------------------------------------------------------------------
# Main form
# ---------------------------------------------------------------------------
st.title("Census Data Download")
st.caption("Download Census data with map boundaries for any set of counties and cities, "
           "ready for ArcGIS, QGIS or Excel.")

group_keys = [ANY_TABLE, ANY_DEC_TABLE] + list(VARIABLE_GROUPS)
c1, c2 = st.columns([2, 1])
with c1:
    def _topic_label(k):
        if k == ANY_TABLE:
            return "Any ACS table (enter a table number)"
        if k == ANY_DEC_TABLE:
            return "Any decennial Census table (2020, 2010, or 2000)"
        return VARIABLE_GROUPS[k]["label"]
    group_key = st.selectbox(
        "Topic", group_keys, index=group_keys.index("population_age_brackets"),
        key="topic_select", format_func=_topic_label,
    )
    is_any = group_key == ANY_TABLE
    is_any_dec = group_key == ANY_DEC_TABLE
    if is_any:
        group = {"dataset": "acs"}
    elif is_any_dec:
        group = {"dataset": "dec"}
    else:
        group = VARIABLE_GROUPS[group_key]
    if not (is_any or is_any_dec):
        st.caption(group["description"])
with c2:
    if group["dataset"] == "dec" and not is_any_dec:
        year = "2020"
        st.selectbox("Year", ["2020"], disabled=True,
                     help="This topic only exists in the 2020 Decennial Census.")
    elif is_any_dec:
        # Streamlit keeps a widget's current value in session_state under its key
        # even before that widget's own line runs - read it here so the year
        # list can depend on whatever table number is already typed in.
        dec_table_now = (st.session_state.get("dec_table_number_input", "P1") or "").strip().upper()
        dec_years_avail = dec_years_for(dec_table_now) if dec_table_now else []
        if not dec_years_avail:
            dec_years_avail = list(cc.DECENNIAL_YEARS)  # table not typed/found yet - offer all
        if st.session_state.get("dec_year_select") not in dec_years_avail:
            st.session_state["dec_year_select"] = dec_years_avail[0]
        year = st.selectbox("Year (decennial Census)", dec_years_avail, key="dec_year_select",
                            help="Only years this table actually exists in are listed. 2000 has no map "
                                 "boundaries, so it gives a data table only (no shapefile/map).")
    else:
        years = sorted(acs_years(), reverse=True)
        if st.session_state.get("year_select") not in years:
            st.session_state.pop("year_select", None)  # a bad/old deep-link year - ignore it
        year = st.selectbox("Year (ACS 5-year, end year)", years, key="year_select",
                            help="e.g. 2024 = survey years 2020-2024.")

custom = None
table_problem = None
if is_any:
    t1, t2 = st.columns([1, 2])
    with t1:
        table_id = st.text_input(
            "Table number", value="B25064", key="table_number_input",
            help="Any ACS 5-year table: detailed (B, C), subject (S), data profile (DP) or "
                 "comparison profile (CP). Find numbers at data.census.gov.",
        ).strip().upper()
        include_moe = st.checkbox("Include margins of error", value=True)
    with t2:
        if table_id:
            try:
                g_try = custom_group(year, table_id, include_moe)
                info = cc.table_info(year, table_id)
                st.success(f"**{info['table']}: {info['title']}**  \n"
                           f"{info['source']} · {len(info['estimates'])} estimate column"
                           + ("s" if len(info['estimates']) != 1 else "")
                           + (f" + {len(info['moes'])} margin" + ("s" if len(info['moes']) != 1 else "")
                              + " of error" if include_moe else ""))
                custom = ("acs", table_id, include_moe)
                group = g_try
            except cc.CensusError as e:
                table_problem = str(e)
                st.error(table_problem)
        else:
            table_problem = "Enter a table number, for example B25064."
            st.info(table_problem)
elif is_any_dec:
    t1, t2 = st.columns([1, 2])
    with t1:
        table_id = st.text_input(
            "Table number", value="P1", key="dec_table_number_input",
            help="Any decennial Census table (2020, 2010, or 2000). Examples: P1 (race), P12 (age/sex), "
                 "H1 (housing), PCT12 (detailed age/sex), DP1 (summary profile), P001 (2000-style number). "
                 "No margin of error - the decennial Census counts everyone, it isn't a sample. 2000 has no "
                 "map boundaries - data table only. Find numbers at data.census.gov.",
        ).strip().upper()
    with t2:
        if table_id:
            try:
                g_try = dec_custom_group(year, table_id)
                info = cc.decennial_table_info(year, table_id)
                st.success(f"**{info['table']}: {info['title']}** ({year})  \n"
                           f"{info['source']} · {len(info['variables'])} column"
                           + ("s" if len(info['variables']) != 1 else ""))
                custom = ("dec", table_id, year)
                group = g_try
            except cc.CensusError as e:
                table_problem = str(e)
                st.error(table_problem)
        else:
            table_problem = "Enter a table number, for example P1."
            st.info(table_problem)

c3, c4 = st.columns([1, 2])
with c3:
    state_codes = list(cc.STATES)
    state = st.selectbox("State", state_codes, index=state_codes.index("51"),
                         format_func=lambda s: cc.STATES[s])
    geography = st.radio(
        "Level of detail", ["block group", "tract", "county"], index=1, horizontal=True,
        key="geo_radio",
        format_func=lambda g: {"block group": "Block group", "tract": "Tract",
                               "county": "County"}[g],
        help="Block groups are smallest (about 600-3,000 people) but have the largest "
             "margins of error. Tracts are about 1,200-8,000 people.",
    )

COUNTIES_KEY = "counties_ms"

county_names = {}
with c4:
    if api_key:
        try:
            county_names = counties(state, year, group["dataset"], api_key)
        except cc.CensusError as e:
            st.error(str(e))
    codes = list(county_names)

    if COUNTIES_KEY not in st.session_state:
        st.session_state[COUNTIES_KEY] = [c for c in cc.PLANRVA_LOCALITIES if c in codes] if state == "51" else []
    # Drop any previously picked codes that no longer exist for this state/topic,
    # so the multiselect never errors with a value outside its current options.
    st.session_state[COUNTIES_KEY] = [c for c in st.session_state[COUNTIES_KEY] if c in codes]

    b1, b2, b3 = st.columns(3)
    planrva_disabled = not codes or state != "51"
    if b1.button("PlanRVA region (8)", disabled=planrva_disabled,
                help="Charles City, Chesterfield, Goochland, Hanover, Henrico, New Kent, "
                     "Powhatan and Richmond city."):
        st.session_state[COUNTIES_KEY] = [c for c in cc.PLANRVA_LOCALITIES if c in codes]
        st.rerun()
    if b2.button("All", disabled=not codes):
        st.session_state[COUNTIES_KEY] = list(codes)
        st.rerun()
    if b3.button("None", disabled=not codes):
        st.session_state[COUNTIES_KEY] = []
        st.rerun()

    select_all = st.checkbox(f"All of {cc.STATES[state]}", value=False, disabled=not codes)
    picked = st.multiselect(
        "Counties and cities", codes, key=COUNTIES_KEY,
        format_func=lambda c: f"{county_names.get(c, c)} ({c})",
        disabled=select_all or not codes,
        placeholder="Enter your API key first" if not api_key else "Choose localities",
        help="Click \"PlanRVA region\" to select its 8 localities in one go, or pick your own.",
    )
    chosen = codes if select_all else picked

if custom:
    kind, table_num = custom[0], custom[1]
    smallest = (cc.table_info(year, table_num) if kind == "acs"
               else cc.decennial_table_info(custom[2], table_num))["smallest"]
    if GEO_ORDER.index(geography) < GEO_ORDER.index(smallest):
        table_problem = (f"{table_num} is published down to {smallest} level only. "
                         f"Choose {smallest.title()} or a larger level of detail.")
        st.warning(table_problem)

topic_slug = custom[1] if custom else ("table" if is_any else group_key)
file_name = st.text_input("File name for downloads", value=f"census_{topic_slug}_{year}",
                          key=f"fname_{topic_slug}_{year}")
file_name = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in file_name) or "census_data"

if select_all and geography == "block group" and len(codes) > 40:
    st.warning("Block groups for a whole state is a large download and can take a few minutes.")

go = st.button("Get data", type="primary",
               disabled=not (api_key and chosen)
               or ((is_any or is_any_dec) and (not custom or bool(table_problem))))

if go:
    with st.spinner("Downloading Census data and boundaries..."):
        try:
            gdf, notes = build(None if custom else group_key, custom, state, tuple(chosen),
                               {c: county_names[c] for c in chosen}, geography, year, api_key)
        except cc.CensusError as e:
            st.error(str(e))
            st.stop()
        except Exception as e:  # unexpected - show it rather than a blank page
            st.exception(e)
            st.stop()
    st.session_state["result"] = {
        "gdf": gdf, "notes": notes, "group": group if custom else group_key, "file_name": file_name,
        "about": {
            "Topic": group["label"],
            "Source": group.get("source") or cc.DATASETS[group["dataset"]]["source"],
            "Year": year,
            "State": cc.STATES[state],
            "Geography": geography,
            "Localities": ", ".join(county_names[c] for c in chosen),
            "Census API request": notes["url"],
            "Boundaries": "U.S. Census Bureau TIGERweb",
            "Downloaded": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "Note": ("The 2020 Census counts everyone - these are exact counts, not estimates, "
                     "and there is no margin of error." if group["dataset"] == "dec" else
                     "ACS figures are estimates. Columns ending in _MOE are 90% margins of error."),
        },
    }

# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------
res = st.session_state.get("result")
if not res:
    st.stop()

gdf, notes, gkey = res["gdf"], res["notes"], res["group"]
g = gkey if isinstance(gkey, dict) else VARIABLE_GROUPS[gkey]
moe_names = ({k for k in g["rename_map"] if k.endswith("M")}
             | {c for c in gdf.columns if c.endswith("_MOE")})


def moe_of(col):
    """The margin-of-error column that goes with an estimate column, if any."""
    for cand in (f"{col}_MOE", col[:-1] + "M" if col.endswith("E") else None):
        if cand and cand in gdf.columns:
            return cand
    return None
st.divider()
st.subheader(f"{g['label']} — {res['about']['Year']}, by {res['about']['Geography']}")

has_bounds = notes.get("has_boundaries", True)
meta_cols = {"GEOID", "GEO_NAME", "locality", "year", "source", "AREALAND", "AREAWATER", "geometry"}
m1, m2, m3 = st.columns(3)
m1.metric("Areas", f"{len(gdf):,}")
m2.metric("Localities", gdf["locality"].nunique())
m3.metric("Data columns", len([c for c in gdf.columns if c not in meta_cols]))
if not has_bounds:
    st.info(f"📍 No map boundaries exist for {res['about']['Year']} (TIGERweb, the Census Bureau's "
            "boundary service, only has map layers for 2020 and 2010). This is a data table only - "
            "each row has a GEOID and locality name, but no shape to map or put in GIS.")
elif notes["no_shape"] or notes["no_data"]:
    st.warning(f"{len(notes['no_shape'])} areas had data but no boundary and "
               f"{len(notes['no_data'])} had a boundary but no data; they were left out.")

# --- downloads -------------------------------------------------------------
st.markdown("#### Download")
name = res["file_name"]
if has_bounds:
    d1, d2, d3, d4 = st.columns(4)
    shp_cols, n_cols = cc.shapefile_columns(gdf, gkey)
    if len(shp_cols) < n_cols:
        st.info(f"Shapefiles hold at most 255 columns, so the shapefile has {len(shp_cols)} of the "
                f"{n_cols} columns (margins of error dropped first). The GeoPackage, Excel and CSV "
                "files have them all.")
    d1.download_button("Shapefile (.zip)", cc.to_shapefile_zip(gdf, gkey, name),
                       f"{name}_shp.zip", "application/zip", width="stretch",
                       help="For ArcGIS/QGIS. Field names are shortened to 10 characters; "
                            "the README sheet and _fields.csv list the full names.")
    d2.download_button("GeoPackage (.gpkg)", cc.to_geopackage(gdf, name),
                       f"{name}.gpkg", "application/geopackage+sqlite3", width="stretch",
                       help="For ArcGIS Pro/QGIS. One file, keeps full field names.")
    d3.download_button("Excel (.xlsx)", cc.to_excel(gdf, gkey, res["about"]),
                       f"{name}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       width="stretch", help="Data, README (field definitions) and About sheets.")
    d4.download_button("CSV (.csv)", cc.to_csv(gdf), f"{name}.csv", "text/csv",
                       width="stretch", help="Table only, no shapes.")
else:
    d3, d4 = st.columns(2)
    d3.download_button("Excel (.xlsx)", cc.to_excel(gdf, gkey, res["about"]),
                       f"{name}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       width="stretch", help="Data, README (field definitions) and About sheets.")
    d4.download_button("CSV (.csv)", cc.to_csv(gdf), f"{name}.csv", "text/csv",
                       width="stretch", help="Table only - no map shapes available for this year.")

tab_map, tab_table, tab_dict = st.tabs(["Map", "Table", "Field definitions"])

# --- map -------------------------------------------------------------------
with tab_map:
    if not has_bounds:
        st.info("No map shapes for this year - see the note above.")
    else:
        numeric = [c for c in gdf.columns if c not in ("AREALAND", "AREAWATER")
                   and pd.api.types.is_numeric_dtype(gdf[c]) and c not in moe_names]
        # map_field may be a readable name (presets) or already a raw Census
        # code (any-table/decennial lookups); translate it to the actual
        # column name, which is now always the raw Census code where one exists.
        raw_map_field = next((k for k, v in g["rename_map"].items() if v == g.get("map_field")),
                             g.get("map_field"))
        default = raw_map_field if raw_map_field in numeric else numeric[0]
        field = st.selectbox("Color areas by", numeric, index=numeric.index(default),
                             format_func=lambda c: f"{c} — {g['definitions'].get(g['rename_map'].get(c, c), '')}"[:110])
        is_share = field.startswith("PCT_")
        whole = bool((pd.to_numeric(gdf[field], errors="coerce").dropna() % 1 == 0).all())

        vals = pd.to_numeric(gdf[field], errors="coerce").astype(float)
        valid = vals.dropna()
        if valid.nunique() >= 5:
            edges = np.unique(np.quantile(valid, [0, .2, .4, .6, .8, 1]))
        else:
            edges = np.unique(valid) if len(valid) else np.array([0.0])
        if len(edges) == 1:
            edges = np.array([edges[0], edges[0]])
        n_cls = len(edges) - 1
        palette = MAP_COLORS[-n_cls:] if n_cls < 5 else MAP_COLORS
        cls = np.clip(np.searchsorted(edges, vals, side="right") - 1, 0, n_cls - 1)

        def fmt(v):
            if pd.isna(v):
                return "no data"
            if is_share:
                return f"{v:.1%}"
            return f"{v:,.0f}" if whole else f"{v:,.1f}"

        moe_col = moe_of(field) or "__none__"
        show = gdf[["GEOID", "GEO_NAME", "locality", "geometry"]].copy()
        show["geometry"] = show.geometry.simplify(0.0002, preserve_topology=True)
        show["fill"] = [hex_rgb(NO_DATA, 140) if pd.isna(v) else hex_rgb(palette[c])
                        for v, c in zip(vals, cls)]
        show["label"] = [fmt(v) for v in vals]
        show["moe"] = ([f" ± {fmt(m)}" if pd.notna(m) else "" for m in gdf[moe_col]]
                       if moe_col in gdf.columns else "")

        bounds = gdf.total_bounds
        view = pdk.ViewState(latitude=(bounds[1] + bounds[3]) / 2,
                             longitude=(bounds[0] + bounds[2]) / 2,
                             zoom=float(np.clip(8.6 - np.log2(max(bounds[2] - bounds[0],
                                                                   bounds[3] - bounds[1], 0.05)), 4, 13)))
        layer = pdk.Layer(
            "GeoJsonLayer", data=show.__geo_interface__, pickable=True, stroked=True, filled=True,
            get_fill_color="properties.fill", get_line_color=[255, 255, 255, 220],
            line_width_min_pixels=0.6, auto_highlight=True, highlight_color=[255, 255, 255, 90],
        )
        st.pydeck_chart(pdk.Deck(
            layers=[layer], initial_view_state=view, map_style="light",
            tooltip={"html": "<b>{GEO_NAME}</b><br/>{locality}<br/>"
                             f"{field}: " + "<b>{label}</b>{moe}",
                     "style": {"fontSize": "13px"}},
        ), height=560)

        # legend (5 equal-count classes)
        items = []
        for i in range(n_cls):
            lo, hi = edges[i], edges[i + 1]
            items.append(f"<span style='display:inline-flex;align-items:center;gap:6px;margin-right:16px'>"
                         f"<span style='width:14px;height:14px;border-radius:3px;background:{palette[i]}'></span>"
                         f"{fmt(lo)} – {fmt(hi)}</span>")
        if vals.isna().any():
            items.append(f"<span style='display:inline-flex;align-items:center;gap:6px'>"
                         f"<span style='width:14px;height:14px;border-radius:3px;background:{NO_DATA}'></span>"
                         f"no data ({vals.isna().sum()})</span>")
        st.markdown(f"<div style='font-size:13px;line-height:2'><b>{field}</b> "
                    f"(each color ≈ one fifth of areas)<br/>{''.join(items)}</div>",
                    unsafe_allow_html=True)
        if moe_col in gdf.columns:
            st.caption(f"Hover an area to see its margin of error ({moe_col}). "
                       "Small areas can have large margins; compare with care.")

# --- table -----------------------------------------------------------------
with tab_table:
    st.dataframe(pd.DataFrame(gdf.drop(columns="geometry", errors="ignore")), width="stretch",
                 hide_index=True, height=520)

# --- data dictionary -------------------------------------------------------
with tab_dict:
    st.dataframe(cc.data_dictionary(gdf, gkey), width="stretch", hide_index=True,
                 height=520)
    st.caption(f"Census API request: `{notes['url']}`")
