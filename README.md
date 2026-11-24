# Census Data Download (web app)

A point-and-click version of the `ACS_BlockGroup_Customizable` notebook.
Pick a topic, year and set of counties/cities, click **Get data**, look at the
map, and download the result for ArcGIS/QGIS or Excel. No code editing needed.

## What it does
1. Downloads Census data from the Census API (ACS 5-year, or 2020 Census for group quarters).
2. Downloads matching boundaries (block groups, tracts or counties) from Census TIGERweb.
3. Joins them on GEOID and adds calculated fields (age totals, cost-burden %, etc.).
4. Shows a map and table, and offers downloads:
   - **Shapefile (.zip)**: field names shortened to 10 characters; `*_fields.csv` lists the full names
   - **GeoPackage (.gpkg)**: one file that keeps the full field names (recommended for ArcGIS Pro/QGIS)
   - **Excel (.xlsx)**: `Data`, `README` (field definitions) and `About` (source, year, request URL) sheets
   - **CSV**

## Run it on your computer
Needs Python 3.13 (install with `py install 3.13`, or from python.org).

**Windows:** double-click `run_app.bat`. The first run creates a private Python
environment in `.venv` and installs the libraries; later runs start straight away.

**Manually / other systems:**
```
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m streamlit run app.py
```
It opens in your browser at http://localhost:8501.

## API key
Get a free key at https://api.census.gov/data/key_signup.html and paste it in the sidebar.
To avoid pasting it each time, copy `.streamlit/secrets.toml.example` to
`.streamlit/secrets.toml` and put the key there (that file is git-ignored),
or set the environment variable `CENSUS_API_KEY`.

## Share it with coworkers
Push this folder to GitHub (without `secrets.toml`) and deploy it free on
Streamlit Community Cloud (share.streamlit.io); put the key under the app's
**Secrets** setting as `CENSUS_API_KEY = "..."`. Anyone with the link can then use it.

## Any ACS table
Choose **Any ACS table** as the topic and type a table number, e.g. `B25064`
(median gross rent), `B19013` (median household income), `S1701` (poverty) or
`DP04` (housing profile). The app looks the table up, shows its title, and pulls
every column for the chosen year, localities and level of detail. Column names are
the Census variable codes (`B25064_001E` = estimate, `_001M` = margin of error);
the README sheet gives each column's plain-English label. Subject (S) and profile
(DP) tables go down to tract level only. Shapefiles hold at most 255 columns, so for
very wide tables the shapefile drops margins of error first; the GeoPackage, Excel
and CSV keep everything.

## Add a new topic
Open `variable_groups.py`, copy an existing entry, and change the Census
variables, column names and definitions. It appears in the Topic list automatically.

## Files
| File | Purpose |
|---|---|
| `app.py` | The web page (Streamlit) |
| `census_core.py` | Census API, boundaries, joins and exports (also usable from a notebook) |
| `variable_groups.py` | The topics: Census variables, column names, definitions, calculations |

## Changes from the notebook
- **Age brackets fixed.** Table B01001 has separate rows for ages 20, 21 and 22-24, and
  female rows start at B01001_026E. The notebook's map skipped those, so most age
  columns (and every female column) were shifted. Columns are now `M_20`, `M_21`,
  `M_22_24` (and the same for F_/TOT_), plus `TOT_20_24`, `TOT_U18`, `TOT_18_64`,
  `TOT_65UP`, `PCT_U18`, `PCT_65UP`.
- **Cost burden** now divides by households whose burden can be computed
  (`HH_COMPUTED`, excludes "not computed" households), the standard Census/HUD
  approach. Field names were shortened (e.g. `GROSS_RENT_30_34` -> `RENT_30_34`).
- API key is no longer stored in the code.
- Census "not available" codes (e.g. -666666666) become blanks instead of huge negative numbers.
- Network calls retry automatically when Census servers hiccup.
