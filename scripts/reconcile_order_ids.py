
from pathlib import Path
from collections import Counter, defaultdict
import argparse
import hashlib
import hmac
import re
import pandas as pd

BASE = Path(__file__).resolve().parent.parent

COORDINATE_TOLERANCE = 20
VERSIONS = ["V3A", "V3B", "V3C"]

parser = argparse.ArgumentParser()
parser.add_argument("month")
args = parser.parse_args()

MONTH = args.month

if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", MONTH):
    raise SystemExit("Invalid month.")

FOLDER = BASE / "output" / MONTH / "deliveries"
INPUT = FOLDER / f"deliveries_v3_raw_{MONTH}.csv"
OUTPUT = FOLDER / "id_reconciliation"
REFERENCE = BASE / "monthly_summary" / MONTH / "reference.csv"

KEY = (BASE / "database" / "order_id.key").read_bytes()

OUTPUT.mkdir(parents=True, exist_ok=True)

raw = pd.read_csv(INPUT)

raw["Screenshot"] = raw["Source_File"].str.replace(
    r"_V3[ABC]_lines\.csv$", "", regex=True
)

data = raw.copy()

data["Original_Order_ID"] = data["Order_ID"]
data["ID_Reconciliation"] = "Unprocessed"

stats = Counter()
blocks = []
audit = []

# ==========================================
# HELPER FUNCTIONS
# ==========================================

def valid_id(value):

    if pd.isna(value):
        return False

    return bool(
        re.fullmatch(r"ORD_[0-9a-f]{20}", str(value))
    )


def surrogate_id(screenshot, position):

    value = (
        f"SURROGATE|{MONTH}|"
        f"{screenshot}|{position}"
    )

    digest = hmac.new(
        KEY,
        value.encode("utf-8"),
        hashlib.sha256
    ).hexdigest()

    return "ORD_" + digest[:20]


def consensus(values):

    values = [
        value for value in values
        if pd.notna(value)
    ]

    if not values:
        return None

    counts = Counter(values)
    ranked = counts.most_common()

    if len(ranked) == 1:
        return ranked[0][0]

    if ranked[0][1] > ranked[1][1]:
        return ranked[0][0]

    return None


def get_signature(rows):

    distances = [
        round(float(row["Distance_km"]), 1)
        for row in rows
        if pd.notna(row["Distance_km"])
        and row["Distance_Quality"] == "Decimal"
    ]

    times = [
        (row["Start_Time"], row["End_Time"])
        for row in rows
        if pd.notna(row["Start_Time"])
        and pd.notna(row["End_Time"])
    ]

    distance = consensus(distances)
    pair = consensus(times)

    if distance is None or pair is None:
        return None

    return (distance, pair[0], pair[1])


# ==========================================
# ALIGN OCR BLOCKS
# ==========================================

for screenshot, group in raw.groupby(
    "Screenshot", sort=True
):

    variants = {
        version: group[
            group["OCR_Version"] == version
        ].sort_values("Block_Y")
        for version in VERSIONS
    }

    counts = [len(v) for v in variants.values()]

    if len(set(counts)) != 1:

        stats["Unaligned_Screenshots"] += 1

        data.loc[
            group.index, "ID_Reconciliation"
        ] = "Unaligned_Review"

        continue

    for position in range(counts[0]):

        rows = [
            variants[version].iloc[position]
            for version in VERSIONS
        ]

        indexes = [row.name for row in rows]

        coordinates = [
            row["Block_Y"] for row in rows
        ]

        offset = max(coordinates) - min(coordinates)

        if offset > COORDINATE_TOLERANCE:

            stats["Coordinate_Conflict"] += 1

            data.loc[
                indexes, "ID_Reconciliation"
            ] = "Coordinate_Review"

            continue

        ids = [
            row["Order_ID"] for row in rows
            if valid_id(row["Order_ID"])
        ]

        votes = Counter(ids)

        selected = None

        if not votes:

            method = "All_IDs_Missing"

        elif len(votes) == 1:

            selected = next(iter(votes))

            if len(ids) == 3:
                method = "Full_Agreement"
            elif len(ids) == 2:
                method = "Two_Source_Agreement"
            else:
                method = "Single_Source"

        else:

            order_id, count = votes.most_common(1)[0]

            if count >= 2:
                selected = order_id
                method = "Majority_Resolved"
            else:
                method = "Unresolved_ID_Conflict"

        signature = get_signature(rows)

        date_values = {
            str(row["Delivery_Date"])
            for row in rows
            if pd.notna(row["Delivery_Date"])
        }

        blocks.append({
            "Screenshot": screenshot,
            "Position": position,
            "Indexes": indexes,
            "Selected_ID": selected,
            "Observed_IDs": set(ids),
            "Method": method,
            "Signature": signature,
            "Dates": date_values,
            "Coordinate_Offset": offset
        })

        stats[method] += 1

# ==========================================
# DETECT QUESTIONABLE ID COLLISIONS
# ==========================================

by_id = defaultdict(list)

for block in blocks:

    if block["Selected_ID"]:
        by_id[block["Selected_ID"]].append(block)

for order_id, occurrences in by_id.items():

    screenshots = [
        block["Screenshot"] for block in occurrences
    ]

    signatures = {
        block["Signature"]
        for block in occurrences
        if block["Signature"] is not None
    }

    if (
        len(screenshots) != len(set(screenshots))
        or len(signatures) > 1
    ):

        stats["Questionable_ID_Collision"] += 1

        for block in occurrences:
            block["Selected_ID"] = None
            block["Method"] = "ID_Collision_Review"

# ==========================================
# INDEX SCREENSHOT SEQUENCES
# ==========================================

sequences = defaultdict(list)

for block in blocks:
    sequences[block["Screenshot"]].append(block)

for sequence in sequences.values():
    sequence.sort(key=lambda b: b["Position"])

screenshots = sorted(sequences)

# ==========================================
# RESOLVE ADJACENT SCREENSHOT OVERLAPS
# ==========================================

for previous, current in zip(
    screenshots, screenshots[1:]
):

    first = sequences[previous]
    second = sequences[current]

    # Only accept an overlap when its complete
    # signature sequence agrees and at least one
    # matching ID supports the alignment.

    possible = []

    for length in range(
        1, min(len(first), len(second)) + 1
    ):

        pairs = list(zip(
            first[-length:], second[:length]
        ))

        signature_match = all(
            a["Signature"] is not None
            and a["Signature"] == b["Signature"]
            for a, b in pairs
        )

        if not signature_match:
            continue

        id_support = any(
            a["Selected_ID"] is not None
            and a["Selected_ID"] == b["Selected_ID"]
            for a, b in pairs
        )

        contradictory = any(
            a["Selected_ID"] is not None
            and b["Selected_ID"] is not None
            and a["Selected_ID"] != b["Selected_ID"]
            for a, b in pairs
        )

        date_conflict = any(
            a["Dates"] and b["Dates"]
            and a["Dates"].isdisjoint(b["Dates"])
            for a, b in pairs
        )

        if (
            id_support
            and not contradictory
            and not date_conflict
        ):
            possible.append(pairs)

    if len(possible) != 1:
        continue

    for a, b in possible[0]:

        if (
            a["Selected_ID"]
            and not b["Selected_ID"]
        ):

            b["Selected_ID"] = a["Selected_ID"]
            b["Method"] = "Overlap_Resolved"

            stats["Overlap_Resolved"] += 1

        elif (
            b["Selected_ID"]
            and not a["Selected_ID"]
        ):

            a["Selected_ID"] = b["Selected_ID"]
            a["Method"] = "Overlap_Resolved"

            stats["Overlap_Resolved"] += 1

# ==========================================
# PRESERVE UNRESOLVED PHYSICAL BLOCKS
# ==========================================

for block in blocks:

    order_id = block["Selected_ID"]
    method = block["Method"]

    if order_id is None:

        # Preserve the observed block using a
        # provisional key. This does not establish
        # that the block is a distinct delivery
        # across different screenshots.

        order_id = surrogate_id(
            block["Screenshot"],
            block["Position"]
        )

        method = "Provisional_Surrogate"

        stats["Provisional_Surrogate"] += 1

    data.loc[
        block["Indexes"], "Order_ID"
    ] = order_id

    data.loc[
        block["Indexes"], "ID_Reconciliation"
    ] = method

    audit.append({
        "Screenshot": block["Screenshot"],
        "Block_Position": block["Position"],
        "Selected_Order_ID": order_id,
        "Method": method,
        "Observed_ID_Count": len(
            block["Observed_IDs"]
        ),
        "Observed_IDs": " | ".join(
            sorted(block["Observed_IDs"])
        ),
        "Coordinate_Offset": block[
            "Coordinate_Offset"
        ],
        "Signature": str(block["Signature"])
    })

# ==========================================
# QUALITY AND RECONCILIATION REPORT
# ==========================================

audit_df = pd.DataFrame(audit)

unique_before = raw["Order_ID"].nunique()
unique_after = data["Order_ID"].nunique()

reference_orders = None

if REFERENCE.exists():

    ref = pd.read_csv(REFERENCE)

    if not ref.empty:
        reference_orders = int(
            ref.iloc[0]["Total_Deliveries"]
        )

print("\n--- ORDER ID RECONCILIATION ---")
print(f"Month: {MONTH}")
print(f"Raw OCR observations: {len(raw)}")
print(f"Aligned physical blocks: {len(blocks)}")

print("\n--- BLOCK MATCHING STATISTICS ---")

for key, value in stats.items():
    print(f"{key}: {value}")

print("\n--- ID RECONCILIATION RESULTS ---")
print(f"Unique IDs before: {unique_before}")
print(f"Unique IDs after: {unique_after}")
print(f"Reference orders: {reference_orders}")

if reference_orders is not None:

    difference = unique_after - reference_orders

    print(f"Order difference: {difference}")

    print(
        f"Count deviation: "
        f"{abs(difference) / reference_orders * 100:.2f}%"
    )

print(
    "Missing ID observations:",
    int(data["Order_ID"].isna().sum())
)

print(
    "Provisional surrogate IDs:",
    stats["Provisional_Surrogate"]
)

# ==========================================
# EXPORT WITHOUT MODIFYING RAW INPUT
# ==========================================

output_file = (
    OUTPUT / f"deliveries_id_reconciled_{MONTH}.csv"
)

data.to_csv(
    output_file,
    index=False,
    encoding="utf-8-sig"
)

audit_df.to_csv(
    OUTPUT / f"id_audit_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

review = data[
    data["ID_Reconciliation"].isin([
        "Provisional_Surrogate",
        "Single_Source",
        "Unaligned_Review",
        "Coordinate_Review"
    ])
].copy()

review.to_csv(
    OUTPUT / f"id_review_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

print(f"\nOutput: {output_file}")
print("Original OCR extraction preserved.")
print("Completed successfully.")

