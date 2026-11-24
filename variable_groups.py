"""
Census topics the app can download.

Each topic says:
  label        - name shown in the app
  description  - one line shown under the picker
  dataset      - "acs" (ACS 5-year) or "dec" (2020 Decennial redistricting file)
  variables    - Census API variables to request (max 50 per call, or "group(TABLE)")
  rename_map   - Census variable -> readable column name
  definitions  - column name -> plain-English description (README sheet)
  derive       - optional function that adds calculated columns
  map_field    - column shown on the map by default

To add a topic, copy one of the entries below and edit it.
"""

import numpy as np
import pandas as pd


# ---------------------------------------------------------------------------
# Population by age and sex (table B01001)
#
# B01001 has 49 rows. Ages 20, 21 and 22-24 are SEPARATE rows, and the female
# rows start at B01001_026E. The map below is built from the table's real row
# order so every column lines up with the right Census row.
# ---------------------------------------------------------------------------
AGE_BRACKETS = [
    ("0_4", "under 5 years"), ("5_9", "5-9 years"), ("10_14", "10-14 years"),
    ("15_17", "15-17 years"), ("18_19", "18-19 years"), ("20", "20 years"),
    ("21", "21 years"), ("22_24", "22-24 years"), ("25_29", "25-29 years"),
    ("30_34", "30-34 years"), ("35_39", "35-39 years"), ("40_44", "40-44 years"),
    ("45_49", "45-49 years"), ("50_54", "50-54 years"), ("55_59", "55-59 years"),
    ("60_61", "60-61 years"), ("62_64", "62-64 years"), ("65_66", "65-66 years"),
    ("67_69", "67-69 years"), ("70_74", "70-74 years"), ("75_79", "75-79 years"),
    ("80_84", "80-84 years"), ("85UP", "85 years and over"),
]


def _age_maps():
    rename = {"B01001_001E": "TOT_POP", "B01001_002E": "M_TOT", "B01001_026E": "F_TOT"}
    defs = {
        "TOT_POP": "Total population",
        "M_TOT": "Total male population",
        "F_TOT": "Total female population",
    }
    for i, (code, label) in enumerate(AGE_BRACKETS):
        rename[f"B01001_{3 + i:03d}E"] = f"M_{code}"    # male rows 003-025
        rename[f"B01001_{27 + i:03d}E"] = f"F_{code}"   # female rows 027-049
        defs[f"M_{code}"] = f"Male population ({label})"
        defs[f"F_{code}"] = f"Female population ({label})"
    for code, label in AGE_BRACKETS:
        defs[f"TOT_{code}"] = f"Total population ({label}) - calculated, male + female"
    defs.update({
        "TOT_20_24": "Total population (20-24 years) - calculated, ages 20 + 21 + 22-24",
        "TOT_U18": "Total population under 18 - calculated",
        "TOT_18_64": "Total population 18-64 - calculated",
        "TOT_65UP": "Total population 65 and over - calculated",
        "PCT_U18": "Share of population under 18 (0-1) - calculated",
        "PCT_65UP": "Share of population 65 and over (0-1) - calculated",
    })
    return rename, defs


AGE_RENAME, AGE_DEFS = _age_maps()


def derive_age(df):
    for code, _ in AGE_BRACKETS:
        df[f"TOT_{code}"] = df[f"M_{code}"] + df[f"F_{code}"]
    df["TOT_20_24"] = df["TOT_20"] + df["TOT_21"] + df["TOT_22_24"]
    under18 = ["0_4", "5_9", "10_14", "15_17"]
    over65 = ["65_66", "67_69", "70_74", "75_79", "80_84", "85UP"]
    df["TOT_U18"] = sum(df[f"TOT_{c}"] for c in under18)
    df["TOT_65UP"] = sum(df[f"TOT_{c}"] for c in over65)
    df["TOT_18_64"] = df["TOT_POP"] - df["TOT_U18"] - df["TOT_65UP"]
    pop = df["TOT_POP"].astype("Float64").where(df["TOT_POP"] > 0)
    df["PCT_U18"] = (df["TOT_U18"] / pop).astype("Float64")
    df["PCT_65UP"] = (df["TOT_65UP"] / pop).astype("Float64")
    return df


# ---------------------------------------------------------------------------
# Housing cost burden (tables B25070 and B25091)
# ---------------------------------------------------------------------------
_BURDEN_SRC = {
    # renters (B25070)
    "B25070_001": ("TOT_RENTER", "Total renter households"),
    "B25070_007": ("RENT_30_34", "Renter households paying 30.0-34.9% of income on gross rent"),
    "B25070_008": ("RENT_35_39", "Renter households paying 35.0-39.9% of income on gross rent"),
    "B25070_009": ("RENT_40_49", "Renter households paying 40.0-49.9% of income on gross rent"),
    "B25070_010": ("RENT_50UP", "Renter households paying 50% or more of income on gross rent"),
    "B25070_011": ("RENT_NC", "Renter households where cost burden is not computed (no income or no cash rent)"),
    # owners (B25091)
    "B25091_001": ("TOT_OWNER", "Total owner households (with and without a mortgage)"),
    "B25091_008": ("MTG_30_34", "Owners with a mortgage paying 30.0-34.9% of income on owner costs"),
    "B25091_009": ("MTG_35_39", "Owners with a mortgage paying 35.0-39.9% of income on owner costs"),
    "B25091_010": ("MTG_40_49", "Owners with a mortgage paying 40.0-49.9% of income on owner costs"),
    "B25091_011": ("MTG_50UP", "Owners with a mortgage paying 50% or more of income on owner costs"),
    "B25091_012": ("MTG_NC", "Owners with a mortgage where cost burden is not computed"),
    "B25091_019": ("NOMTG_30_34", "Owners without a mortgage paying 30.0-34.9% of income on owner costs"),
    "B25091_020": ("NOMTG_35_39", "Owners without a mortgage paying 35.0-39.9% of income on owner costs"),
    "B25091_021": ("NOMTG_40_49", "Owners without a mortgage paying 40.0-49.9% of income on owner costs"),
    "B25091_022": ("NOMTG_50UP", "Owners without a mortgage paying 50% or more of income on owner costs"),
    "B25091_023": ("NOMTG_NC", "Owners without a mortgage where cost burden is not computed"),
}
BURDEN_RENAME, BURDEN_DEFS = {}, {}
for _var, (_name, _desc) in _BURDEN_SRC.items():
    BURDEN_RENAME[f"{_var}E"] = _name
    BURDEN_RENAME[f"{_var}M"] = f"{_name}_MOE"
    BURDEN_DEFS[_name] = _desc
    BURDEN_DEFS[f"{_name}_MOE"] = f"Margin of error (90%) for {_name}"
BURDEN_DEFS.update({
    "TOT_HH": "Total households (renters + owners) - calculated",
    "TOT_HH_MOE": "Margin of error (90%) for TOT_HH - calculated",
    "HH_COMPUTED": "Households for which cost burden can be computed (total minus 'not computed') - calculated",
    "HH_COMPUTED_MOE": "Margin of error (90%) for HH_COMPUTED - calculated",
    "BURDENED": "Households paying 30% or more of income on housing - calculated",
    "BURDENED_MOE": "Margin of error (90%) for BURDENED - calculated",
    "PCT_BURDEN": "Share of households paying 30%+ of income on housing (0-1), BURDENED / HH_COMPUTED - calculated",
    "PCT_BURDEN_MOE": "Margin of error (90%) for PCT_BURDEN, Census proportion formula - calculated",
})


def _moe_sum(df, cols):
    """MOE of a sum = square root of the sum of squared MOEs (Census guidance)."""
    return np.sqrt((df[cols].astype(float) ** 2).sum(axis=1, skipna=False))


def derive_burden(df):
    f = df.astype({c: float for c in BURDEN_RENAME.values()})
    burden = [n for n in BURDEN_RENAME.values()
              if n.endswith(("_30_34", "_35_39", "_40_49", "_50UP"))]
    totals, not_computed = ["TOT_RENTER", "TOT_OWNER"], ["RENT_NC", "MTG_NC", "NOMTG_NC"]

    tot_hh = f[totals].sum(axis=1, skipna=False)
    computed = tot_hh - f[not_computed].sum(axis=1, skipna=False)
    burdened = f[burden].sum(axis=1, skipna=False)
    tot_hh_moe = _moe_sum(f, [f"{c}_MOE" for c in totals])
    computed_moe = _moe_sum(f, [f"{c}_MOE" for c in totals + not_computed])
    burdened_moe = _moe_sum(f, [f"{c}_MOE" for c in burden])

    denom = computed.where(computed > 0)
    pct = burdened / denom
    # Census proportion MOE; fall back to the ratio formula if the radicand is negative
    rad = burdened_moe ** 2 - pct ** 2 * computed_moe ** 2
    rad = rad.where(rad >= 0, burdened_moe ** 2 + pct ** 2 * computed_moe ** 2)

    df["TOT_HH"] = tot_hh.round().astype("Int64")
    df["TOT_HH_MOE"] = tot_hh_moe.round(1)
    df["HH_COMPUTED"] = computed.round().astype("Int64")
    df["HH_COMPUTED_MOE"] = computed_moe.round(1)
    df["BURDENED"] = burdened.round().astype("Int64")
    df["BURDENED_MOE"] = burdened_moe.round(1)
    df["PCT_BURDEN"] = pct.astype("Float64")
    df["PCT_BURDEN_MOE"] = (np.sqrt(rad) / denom).astype("Float64")
    return df


def derive_race(df):
    pop = df["TOT_POP"].astype("Float64").where(df["TOT_POP"] > 0)
    df["PCT_MINOR"] = ((df["TOT_POP"] - df["White_NH"]) / pop).astype("Float64")
    return df


# ---------------------------------------------------------------------------
# All topics
# ---------------------------------------------------------------------------
VARIABLE_GROUPS = {
    "population_age_brackets": {
        "label": "Population by age and sex",
        "description": "Male, female and total population in 23 age brackets (table B01001).",
        "dataset": "acs",
        "variables": ["group(B01001)"],
        "rename_map": AGE_RENAME,
        "definitions": AGE_DEFS,
        "derive": derive_age,
        "map_field": "TOT_POP",
    },
    "population_by_race": {
        "label": "Population by race and ethnicity",
        "description": "Hispanic/Latino and non-Hispanic race groups (table B03002).",
        "dataset": "acs",
        "variables": ["B03002_001E", "B03002_012E", "B03002_003E", "B03002_004E", "B03002_005E",
                      "B03002_006E", "B03002_007E", "B03002_008E", "B03002_009E"],
        "rename_map": {
            "B03002_001E": "TOT_POP", "B03002_012E": "Latino", "B03002_003E": "White_NH",
            "B03002_004E": "Black", "B03002_005E": "Native", "B03002_006E": "Asian",
            "B03002_007E": "NHPI", "B03002_008E": "Other_Race", "B03002_009E": "Mixed_Race",
        },
        "definitions": {
            "TOT_POP": "Total population",
            "Latino": "Hispanic or Latino (any race)",
            "White_NH": "White alone, not Hispanic or Latino",
            "Black": "Black or African American alone, not Hispanic or Latino",
            "Native": "American Indian and Alaska Native alone, not Hispanic or Latino",
            "Asian": "Asian alone, not Hispanic or Latino",
            "NHPI": "Native Hawaiian and Other Pacific Islander alone, not Hispanic or Latino",
            "Other_Race": "Some other race alone, not Hispanic or Latino",
            "Mixed_Race": "Two or more races, not Hispanic or Latino",
            "PCT_MINOR": "Share of population that is not non-Hispanic White (0-1) - calculated",
        },
        "derive": derive_race,
        "map_field": "PCT_MINOR",
    },
    "household_counts": {
        "label": "Households by type",
        "description": "Family, married-couple, single-parent and nonfamily households (table B11001).",
        "dataset": "acs",
        "variables": [f"B11001_{i:03d}E" for i in range(1, 10)],
        "rename_map": {
            "B11001_001E": "HSHLD_TOT", "B11001_002E": "FMLY_HH", "B11001_003E": "FMLY_MRRD",
            "B11001_004E": "OTH_FMLY", "B11001_005E": "ML_NOSPS", "B11001_006E": "FML_NOSPS",
            "B11001_007E": "NON_FMLY", "B11001_008E": "NNFMLY_ALN", "B11001_009E": "NNFMLY_NAL",
        },
        "definitions": {
            "HSHLD_TOT": "Total number of households",
            "FMLY_HH": "Family households (two or more related people living together)",
            "FMLY_MRRD": "Married-couple family households",
            "OTH_FMLY": "Other family households (no married couple present)",
            "ML_NOSPS": "Family households, male householder, no spouse present",
            "FML_NOSPS": "Family households, female householder, no spouse present",
            "NON_FMLY": "Nonfamily households (householder alone or with non-relatives)",
            "NNFMLY_ALN": "Nonfamily households, householder living alone",
            "NNFMLY_NAL": "Nonfamily households, householder not living alone",
        },
        "map_field": "HSHLD_TOT",
    },
    "household_size": {
        "label": "Household size by owner/renter",
        "description": "Owner- and renter-occupied homes by number of people (table B25009).",
        "dataset": "acs",
        "variables": [f"B25009_{i:03d}E" for i in range(1, 18)],
        "rename_map": {
            "B25009_001E": "TOT_TENURE", "B25009_002E": "TOT_OWNROC",
            "B25009_003E": "OWNR_1PRSN", "B25009_004E": "OWNR_2PPL", "B25009_005E": "OWNR_3PPL",
            "B25009_006E": "OWNR_4PPL", "B25009_007E": "OWNR_5PPL", "B25009_008E": "OWNR_6PPL",
            "B25009_009E": "OWNR_GTE7", "B25009_010E": "TOT_RNTROC",
            "B25009_011E": "RNTR_1PRSN", "B25009_012E": "RNTR_2PPL", "B25009_013E": "RNTR_3PPL",
            "B25009_014E": "RNTR_4PPL", "B25009_015E": "RNTR_5PPL", "B25009_016E": "RNTR_6PPL",
            "B25009_017E": "RNTR_GTE7",
        },
        "definitions": {
            "TOT_TENURE": "Total occupied housing units",
            "TOT_OWNROC": "Total owner-occupied housing units",
            **{f"OWNR_{k}": f"Owner-occupied units ({v})" for k, v in
               [("1PRSN", "1 person"), ("2PPL", "2 people"), ("3PPL", "3 people"), ("4PPL", "4 people"),
                ("5PPL", "5 people"), ("6PPL", "6 people"), ("GTE7", "7 or more people")]},
            "TOT_RNTROC": "Total renter-occupied housing units",
            **{f"RNTR_{k}": f"Renter-occupied units ({v})" for k, v in
               [("1PRSN", "1 person"), ("2PPL", "2 people"), ("3PPL", "3 people"), ("4PPL", "4 people"),
                ("5PPL", "5 people"), ("6PPL", "6 people"), ("GTE7", "7 or more people")]},
        },
        "map_field": "TOT_TENURE",
    },
    "housing_units": {
        "label": "Housing units, occupancy and vacancy",
        "description": "Occupied vs vacant units, owner vs renter, and vacancy reasons (B25002-B25004).",
        "dataset": "acs",
        "variables": ["B25002_001E", "B25002_002E", "B25002_003E", "B25003_001E", "B25003_002E",
                      "B25003_003E", "B25004_002E", "B25004_003E", "B25004_004E", "B25004_005E",
                      "B25004_006E", "B25004_007E", "B25004_008E"],
        "rename_map": {
            "B25002_001E": "TOT_HSUNTS", "B25002_002E": "TOT_OCCPD", "B25002_003E": "TOT_VCNT",
            "B25003_001E": "TOT_TENURE", "B25003_002E": "TOT_OWNROC", "B25003_003E": "TOT_RNTROC",
            "B25004_002E": "TOT_FORRNT", "B25004_003E": "TOT_RNTNOC", "B25004_004E": "TOT_FORSAL",
            "B25004_005E": "TOT_SLDNOC", "B25004_006E": "TOT_SNLUSE", "B25004_007E": "TOT_MGRNTW",
            "B25004_008E": "TOT_OTHRVC",
        },
        "definitions": {
            "TOT_HSUNTS": "Total housing units",
            "TOT_OCCPD": "Occupied housing units",
            "TOT_VCNT": "Vacant housing units",
            "TOT_TENURE": "Occupied housing units by tenure (owner + renter)",
            "TOT_OWNROC": "Owner-occupied housing units",
            "TOT_RNTROC": "Renter-occupied housing units",
            "TOT_FORRNT": "Vacant: for rent",
            "TOT_RNTNOC": "Vacant: rented, not occupied",
            "TOT_FORSAL": "Vacant: for sale only",
            "TOT_SLDNOC": "Vacant: sold, not occupied",
            "TOT_SNLUSE": "Vacant: seasonal, recreational or occasional use",
            "TOT_MGRNTW": "Vacant: for migrant workers",
            "TOT_OTHRVC": "Vacant: other",
            "PCT_VACANT": "Share of housing units that are vacant (0-1) - calculated",
        },
        "derive": lambda df: df.assign(PCT_VACANT=(
            df["TOT_VCNT"] / df["TOT_HSUNTS"].astype("Float64").where(df["TOT_HSUNTS"] > 0)).astype("Float64")),
        "map_field": "PCT_VACANT",
    },
    "housing_costburden": {
        "label": "Housing cost burden",
        "description": "Renters and owners paying 30%+ of income on housing, with margins of error (B25070, B25091).",
        "dataset": "acs",
        "variables": list(BURDEN_RENAME),
        "rename_map": BURDEN_RENAME,
        "definitions": BURDEN_DEFS,
        "derive": derive_burden,
        "map_field": "PCT_BURDEN",
    },
    "group_quarters": {
        "label": "Group quarters population (2020 Census)",
        "description": "People in prisons, nursing homes, dorms, military quarters etc. 2020 Decennial Census only.",
        "dataset": "dec",
        "variables": [f"P5_{i:03d}N" for i in range(1, 11)],
        "rename_map": {
            "P5_001N": "TOT_GQ", "P5_002N": "INST_GQ", "P5_003N": "INST_CRLAD",
            "P5_004N": "INST_JVNL", "P5_005N": "INST_NRSNG", "P5_006N": "INST_OTHER",
            "P5_007N": "NONINST_GQ", "P5_008N": "NONINST_ST", "P5_009N": "NONINST_ML",
            "P5_010N": "NONINST_OT",
        },
        "definitions": {
            "TOT_GQ": "Total group quarters population",
            "INST_GQ": "Institutionalized population",
            "INST_CRLAD": "Institutionalized: correctional facilities for adults",
            "INST_JVNL": "Institutionalized: juvenile facilities",
            "INST_NRSNG": "Institutionalized: nursing / skilled-nursing facilities",
            "INST_OTHER": "Institutionalized: other institutional facilities",
            "NONINST_GQ": "Noninstitutionalized population",
            "NONINST_ST": "Noninstitutionalized: college / university student housing",
            "NONINST_ML": "Noninstitutionalized: military quarters",
            "NONINST_OT": "Noninstitutionalized: other noninstitutional facilities",
        },
        "map_field": "TOT_GQ",
    },
}
