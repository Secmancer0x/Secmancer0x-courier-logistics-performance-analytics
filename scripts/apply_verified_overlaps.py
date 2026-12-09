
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

INPUT = FOLDER / f"deliveries_id_reconciled_{MONTH}.csv"

AUDIT = FOLDER / f"screenshot_overlap_review_{MONTH}.csv"

VERIFIED = BASE / "database" / "manual_verified_overlaps.csv"

OUTPUT = FOLDER / f"deliveries_id_verified_{MONTH}.csv"

d = pd.read_csv(INPUT)
audit = pd.read_csv(AUDIT)

verified = pd.read_csv(
    VERIFIED,
    dtype={
        "Previous_Stamp": str,
        "Current_Stamp": str
    }
)

verified = verified[
    (verified["Month"] == MONTH)
    & (verified["Decision"] == "Verified_Duplicate")
]

d["Pre_Verification_ID"] = d["Order_ID"]
d["Manual_Verification"] = "Not_Reviewed"

before = d["Order_ID"].nunique()

changes = []

for _, item in verified.iterrows():

    previous = item["Previous_Stamp"]
    current = item["Current_Stamp"]

    match = audit[
        audit["Previous_Screenshot"].str.endswith(
            f"_{previous}{SCREENSHOT_SUFFIX}"
        )
        & audit["Current_Screenshot"].str.endswith(
            f"_{current}{SCREENSHOT_SUFFIX}"
        )
    ]

    if len(match) != 1:
        raise SystemExit(
            f"Ambiguous or missing audit match: "
            f"{previous} / {current}"
        )

    row = match.iloc[0]

    a = row["Previous_ID"]
    b = row["Current_ID"]

    if pd.isna(a) or pd.isna(b):
        raise SystemExit("Missing analytical ID.")

    if a == b:
        continue

    if row["Previous_Method"] == "Provisional_Surrogate":
        keep, remove = b, a
    else:
        keep, remove = a, b

    if not d["Order_ID"].eq(keep).any():
        raise SystemExit(f"Target ID not found: {keep}")

    if not d["Order_ID"].eq(remove).any():
        raise SystemExit(f"Source ID not found: {remove}")

    keep_rows = d[d["Order_ID"] == keep]
    remove_rows = d[d["Order_ID"] == remove]

    shared_screenshots = (
        set(keep_rows["Screenshot"])
        & set(remove_rows["Screenshot"])
    )

    if shared_screenshots:
        raise SystemExit(
            "Unsafe merge: IDs coexist in a screenshot."
        )

    affected = d["Order_ID"].eq(remove)

    d.loc[affected, "Order_ID"] = keep

    d.loc[
        d["Order_ID"].eq(keep),
        "Manual_Verification"
    ] = "Verified_Duplicate_Merged"

    changes.append({
        "Previous_Stamp": previous,
        "Current_Stamp": current,
        "Retained_ID": keep,
        "Replaced_ID": remove,
        "Affected_Rows": int(affected.sum()),
        "Duplicate_Distance_km":
            row["Previous_Distance"]
    })

after = d["Order_ID"].nunique()

d.to_csv(
    OUTPUT,
    index=False,
    encoding="utf-8-sig"
)

pd.DataFrame(changes).to_csv(
    FOLDER / f"verified_overlap_audit_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

b = d[d["OCR_Version"] == "V3B"]
g = b.groupby("Order_ID")["Distance_km"]

distance = g.first().sum()

print("\n--- VERIFIED OVERLAP CORRECTION ---")
print("Month:", MONTH)
print("Verified merges:", len(changes))
print("Unique IDs before:", before)
print("Unique IDs after:", after)
print("Duplicate IDs removed:", before - after)
print("Distance:", round(distance, 2), "km")
print("Distance conflicts:", int((g.nunique() > 1).sum()))
print("Missing distances:", int((g.count() == 0).sum()))

reference_path = BASE / "database" / "monthly_reference_master.csv"
if reference_path.exists():
    reference = pd.read_csv(reference_path)
    ref = reference.loc[reference["Month"].eq(MONTH)]
    if len(ref) == 1:
        ref = ref.iloc[0]
        print("Order difference:", after - ref["Reference_Orders"])
        print("Distance difference:", round(distance - ref["Reference_Distance_km"], 2))

print("\nOutput:", OUTPUT)
print("Original extraction preserved.")
print("Completed successfully.")

