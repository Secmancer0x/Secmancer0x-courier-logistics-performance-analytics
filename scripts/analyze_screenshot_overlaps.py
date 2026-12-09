
from pathlib import Path
from collections import Counter
import argparse
import pandas as pd

BASE = Path(__file__).resolve().parent.parent

parser = argparse.ArgumentParser()
parser.add_argument("month")
args = parser.parse_args()

MONTH = args.month

FOLDER = (
    BASE / "output" / MONTH /
    "deliveries" / "id_reconciliation"
)

INPUT = FOLDER / f"deliveries_id_reconciled_{MONTH}.csv"

d = pd.read_csv(INPUT)

VERSIONS = ["V3A", "V3B", "V3C"]

if "Screenshot" not in d.columns:
    d["Screenshot"] = d["Source_File"].str.replace(
        r"_V3[ABC]_lines\.csv$", "", regex=True
    )


def majority(values):

    values = [v for v in values if pd.notna(v)]

    if not values:
        return None

    ranked = Counter(values).most_common()

    if len(ranked) == 1:
        return ranked[0][0]

    if ranked[0][1] > ranked[1][1]:
        return ranked[0][0]

    return None


def build_block(rows, screenshot, position):

    distances = [
        round(float(r["Distance_km"]), 1)
        for r in rows
        if pd.notna(r["Distance_km"])
        and r["Distance_Quality"] == "Decimal"
    ]

    times = [
        (str(r["Start_Time"]), str(r["End_Time"]))
        for r in rows
        if pd.notna(r["Start_Time"])
        and pd.notna(r["End_Time"])
    ]

    dates = {
        str(r["Delivery_Date"])
        for r in rows
        if pd.notna(r["Delivery_Date"])
    }

    observed_ids = {
        str(r["Original_Order_ID"])
        for r in rows
        if pd.notna(r["Original_Order_ID"])
    }

    return {
        "Screenshot": screenshot,
        "Position": position,
        "ID": majority([r["Order_ID"] for r in rows]),
        "Method": majority([
            r["ID_Reconciliation"] for r in rows
        ]),
        "Distance": majority(distances),
        "Time": majority(times),
        "Dates": dates,
        "Observed_IDs": observed_ids,
        "Distance_Votes": len(distances),
        "Time_Votes": len(times)
    }


sequences = {}
stats = Counter()
candidates = []

for screenshot, group in d.groupby(
    "Screenshot", sort=True
):

    variants = [
        group[group.OCR_Version == v]
        .sort_values("Block_Y")
        .reset_index(drop=True)
        for v in VERSIONS
    ]

    counts = [len(v) for v in variants]

    if len(set(counts)) != 1 or not counts[0]:
        sequences[screenshot] = []
        stats["Unaligned_Screenshot"] += 1
        continue

    sequence = []

    for i in range(counts[0]):

        rows = [v.iloc[i] for v in variants]

        coords = [r["Block_Y"] for r in rows]

        if max(coords) - min(coords) > 20:
            sequence = []
            stats["Coordinate_Conflict"] += 1
            break

        sequence.append(
            build_block(rows, screenshot, i)
        )

    sequences[screenshot] = sequence


def compare(a, b):

    if not a["ID"] or not b["ID"]:
        return "Missing_Analytical_ID"

    if a["ID"] == b["ID"]:
        return "Already_Matched"

    if (
        a["Dates"] and b["Dates"]
        and a["Dates"].isdisjoint(b["Dates"])
    ):
        return "Date_Conflict"

    if (
        a["Distance"] is None
        or b["Distance"] is None
        or a["Time"] is None
        or b["Time"] is None
    ):
        return "Incomplete_Signature"

    if a["Distance"] != b["Distance"]:
        return "Distance_Mismatch"

    if a["Time"] != b["Time"]:
        return "Time_Mismatch"

    shared_ids = (
        a["Observed_IDs"] & b["Observed_IDs"]
    )

    uncertain_methods = {
        "Provisional_Surrogate",
        "Single_Source"
    }

    uncertain = (
        a["Method"] in uncertain_methods
        or b["Method"] in uncertain_methods
    )

    if shared_ids:
        return "Shared_OCR_ID_Candidate"

    if uncertain:
        return "Uncertain_ID_Overlap_Candidate"

    return "Distinct_ID_Same_Signature_Review"


screenshots = sorted(sequences)

for previous, current in zip(
    screenshots, screenshots[1:]
):

    first = sequences[previous]
    second = sequences[current]

    if not first or not second:
        stats["Skipped_Boundary"] += 1
        continue

    a = first[-1]
    b = second[0]

    result = compare(a, b)

    stats[result] += 1

    candidates.append({
        "Previous_Screenshot": previous,
        "Current_Screenshot": current,
        "Previous_Position": a["Position"],
        "Current_Position": b["Position"],
        "Previous_ID": a["ID"],
        "Current_ID": b["ID"],
        "Previous_Method": a["Method"],
        "Current_Method": b["Method"],
        "Previous_Distance": a["Distance"],
        "Current_Distance": b["Distance"],
        "Previous_Time": str(a["Time"]),
        "Current_Time": str(b["Time"]),
        "Previous_Dates": " | ".join(
            sorted(a["Dates"])
        ),
        "Current_Dates": " | ".join(
            sorted(b["Dates"])
        ),
        "Shared_Observed_IDs": len(
            a["Observed_IDs"] &
            b["Observed_IDs"]
        ),
        "Previous_Distance_Votes":
            a["Distance_Votes"],
        "Current_Distance_Votes":
            b["Distance_Votes"],
        "Previous_Time_Votes": a["Time_Votes"],
        "Current_Time_Votes": b["Time_Votes"],
        "Result": result
    })

audit = pd.DataFrame(candidates)

audit_path = (
    FOLDER / f"screenshot_overlap_audit_{MONTH}.csv"
)

audit.to_csv(
    audit_path,
    index=False,
    encoding="utf-8-sig"
)

print("\n--- SCREENSHOT OVERLAP ANALYSIS ---")
print("Month:", MONTH)
print("Screenshots:", len(screenshots))
print("Boundaries:", max(0, len(screenshots)-1))

print("\n--- OVERLAP STATISTICS ---")

for key, value in stats.items():
    print(f"{key}: {value}")

review_types = [
    "Shared_OCR_ID_Candidate",
    "Uncertain_ID_Overlap_Candidate",
    "Distinct_ID_Same_Signature_Review"
]

review = audit[
    audit["Result"].isin(review_types)
].copy()

review.to_csv(
    FOLDER / f"screenshot_overlap_review_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

print("\n--- POTENTIAL DUPLICATES ---")

columns = [
    "Previous_Method",
    "Current_Method",
    "Previous_Distance",
    "Previous_Time",
    "Shared_Observed_IDs",
    "Result"
]

if review.empty:
    print("No candidates found.")
else:
    print(review[columns].to_string(index=False))

print("\nCandidate boundaries:", len(review))
print("Audit saved:", audit_path)
print("No source records modified.")
print("Completed successfully.")

