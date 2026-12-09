
from pathlib import Path
import argparse
import os
import pandas as pd

BASE = Path(__file__).resolve().parent.parent
SCREENSHOT_SUFFIX = os.getenv("SCREENSHOT_SUFFIX", "")

parser = argparse.ArgumentParser()
parser.add_argument("month")
args = parser.parse_args()

MONTH = args.month

FOLDER = (
    BASE / "output" / MONTH /
    "deliveries" / "id_reconciliation"
)

INPUT = FOLDER / f"deliveries_id_verified_{MONTH}.csv"
OUTPUT = FOLDER / f"deliveries_id_corrected_{MONTH}.csv"

d = pd.read_csv(INPUT)

d["Pre_Correction_ID"] = d["Order_ID"]
d["Pre_Correction_Distance"] = d["Distance_km"]
d["Source_Correction"] = "Not_Required"

before = d["Order_ID"].nunique()

audit = []


def load_rules(filename):

    path = BASE / "database" / filename

    if not path.exists():
        return pd.DataFrame()

    rules = pd.read_csv(path, dtype=str)

    return rules[
        rules["Month"].eq(MONTH)
    ].drop_duplicates()


def merge_ids(keep, remove):

    if pd.isna(keep) or pd.isna(remove):
        raise RuntimeError("Missing merge ID.")

    if keep == remove:
        return

    a = d[d["Order_ID"].eq(keep)]
    b = d[d["Order_ID"].eq(remove)]

    if a.empty or b.empty:
        raise RuntimeError("Merge target not found.")

    shared = set(a["Screenshot"]) & set(b["Screenshot"])

    for screenshot in shared:

        x = a[a["Screenshot"].eq(screenshot)]
        y = b[b["Screenshot"].eq(screenshot)]

        combined = pd.concat([x, y])

        # Different blocks in the same OCR version
        # must never be merged automatically.

        if combined["OCR_Version"].duplicated().any():
            raise RuntimeError(
                "Unsafe merge: same OCR version."
            )

        coordinates = pd.to_numeric(
            combined["Block_Y"], errors="coerce"
        )

        if coordinates.isna().any():
            raise RuntimeError(
                "Unsafe merge: missing coordinates."
            )

        offset = coordinates.max() - coordinates.min()

        if offset > 20:
            raise RuntimeError(
                "Unsafe merge: different physical blocks."
            )

        # Require identical delivery signatures.

        for field in [
            "Distance_km",
            "Start_Time",
            "End_Time"
        ]:

            if combined[field].isna().any():
                raise RuntimeError(
                    f"Unsafe merge: missing {field}."
                )

            if combined[field].nunique() != 1:
                raise RuntimeError(
                    f"Unsafe merge: conflicting {field}."
                )

        if combined["Delivery_Date"].dropna().nunique() > 1:
            raise RuntimeError(
                "Unsafe merge: conflicting dates."
            )

        print(
            "Verified same-block merge:",
            screenshot,
            f"Offset={offset:.1f}px"
        )

    mask = d["Order_ID"].eq(remove)

    affected = int(mask.sum())

    d.loc[mask, "Order_ID"] = keep

    d.loc[
        d["Order_ID"].eq(keep),
        "Source_Correction"
    ] = "Verified_Duplicate_Merged"

    audit.append({
        "Action": "Merge_ID",
        "Retained_ID": keep,
        "Replaced_ID": remove,
        "Affected_Rows": affected
    })


# ==========================================
# EXPLICIT ID MERGES
# ==========================================

rules = load_rules("manual_id_merges.csv")

for _, row in rules.iterrows():

    if row["Decision"] == "Verified_Duplicate":

        merge_ids(
            row["Keep_ID"],
            row["Replace_ID"]
        )


# ==========================================
# VERIFIED BOUNDARY MERGES
# ==========================================

rules = load_rules("manual_signature_reviews.csv")

overlap_path = (
    FOLDER / f"screenshot_overlap_audit_{MONTH}.csv"
)

if not rules.empty and overlap_path.exists():

    overlaps = pd.read_csv(overlap_path)

    for _, rule in rules.iterrows():

        if rule["Decision"] != "Verified_Duplicate":
            continue

        match = overlaps[
            overlaps["Previous_Screenshot"]
            .str.endswith(
                f"_{rule['Previous_Stamp']}{SCREENSHOT_SUFFIX}"
            )
            & overlaps["Current_Screenshot"]
            .str.endswith(
                f"_{rule['Current_Stamp']}{SCREENSHOT_SUFFIX}"
            )
        ]

        # Boundary-only rules are handled here.
        # Non-boundary signatures require explicit IDs.

        match = match[
            match["Shared_Observed_IDs"].gt(0)
            & match["Previous_Distance"].eq(
                match["Current_Distance"]
            )
        ]

        if match.empty:
            continue

        if len(match) != 1:
            raise RuntimeError("Ambiguous boundary.")

        row = match.iloc[0]

        keep = row["Current_ID"]
        remove = row["Previous_ID"]

        if row["Current_Method"] == "Provisional_Surrogate":
            keep, remove = remove, keep

        merge_ids(keep, remove)


# ==========================================
# VERIFIED DISTANCE CORRECTIONS
# ==========================================

rules = load_rules("manual_distance_corrections.csv")

if not rules.empty:

    rules = rules[
        rules["Decision"].eq("Source_Verified")
    ].copy()

    rules["Distance_km"] = pd.to_numeric(
        rules["Distance_km"], errors="raise"
    )

    if rules.groupby("Order_ID")[
        "Distance_km"
    ].nunique().gt(1).any():
        raise RuntimeError("Conflicting distance rules.")

    for _, row in rules.drop_duplicates("Order_ID").iterrows():

        mask = d["Order_ID"].eq(row["Order_ID"])

        if not mask.any():
            raise RuntimeError(
                "Distance correction target not found."
            )

        distance = float(row["Distance_km"])

        if distance <= 0:
            raise RuntimeError("Invalid distance.")

        d.loc[mask, "Distance_km"] = distance
        d.loc[mask, "Distance_Quality"] = "Manual_Verified"

        d.loc[
            mask, "Source_Correction"
        ] = "Distance_Source_Verified"

        audit.append({
            "Action": "Distance_Correction",
            "Retained_ID": row["Order_ID"],
            "Verified_Distance_km": distance,
            "Affected_Rows": int(mask.sum())
        })


# ==========================================
# VERIFIED EMPTY OCR BLOCKS
# ==========================================

rules = load_rules("manual_excluded_blocks.csv")

excluded = []

for _, row in rules.iterrows():

    if row["Decision"] != "Verified_Empty_Block":
        continue

    mask = (
        d["Screenshot"].eq(row["Screenshot"])
        & d["OCR_Version"].eq(row["OCR_Version"])
        & d["Block_Y"].sub(float(row["Block_Y"])).abs().lt(0.01)
    )

    if int(mask.sum()) != 1:
        raise RuntimeError("Empty block target ambiguous.")

    fields = [
        "Order_ID",
        "Distance_km",
        "Start_Time",
        "End_Time"
    ]

    if d.loc[mask, fields].notna().any().any():
        raise RuntimeError("Block contains delivery evidence.")

    excluded.append(d.loc[mask].copy())

    d = d.loc[~mask].copy()

    audit.append({
        "Action": "Exclude_Empty_OCR_Block",
        "Screenshot": row["Screenshot"],
        "Affected_Rows": 1
    })


# ==========================================
# EXPORT
# ==========================================

d.to_csv(
    OUTPUT,
    index=False,
    encoding="utf-8-sig"
)

pd.DataFrame(audit).to_csv(
    FOLDER / f"source_correction_audit_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

if excluded:

    pd.concat(excluded).to_csv(
        FOLDER / f"excluded_ocr_blocks_{MONTH}.csv",
        index=False,
        encoding="utf-8-sig"
    )

print("\n--- SOURCE CORRECTION REPORT ---")
print("Month:", MONTH)
print("Orders before:", before)
print("Orders after:", d.Order_ID.nunique())
print("Missing ID observations:", d.Order_ID.isna().sum())
print("Applied corrections:", len(audit))
print("Excluded empty blocks:", len(excluded))
print("Output:", OUTPUT)
print("Original datasets preserved.")
print("Completed successfully.")

