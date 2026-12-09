
from pathlib import Path
from collections import defaultdict, deque
from datetime import datetime
from decimal import Decimal
import argparse
import re
import pandas as pd

# ==========================================
# CONFIGURATION
# ==========================================

BASE = Path(__file__).resolve().parent.parent
DISTANCE_TOLERANCE = 0.1

parser = argparse.ArgumentParser()
parser.add_argument("month")
parser.add_argument("--input", type=Path)
args = parser.parse_args()

MONTH = args.month
datetime.strptime(MONTH, "%Y-%m")

DELIVERY_DIR = BASE / "output" / MONTH / "deliveries"
INPUT = (
    args.input if args.input is not None
    else DELIVERY_DIR / f"deliveries_v3_raw_{MONTH}.csv"
)
OUTPUT = DELIVERY_DIR / "merged_v3"

REFERENCE = (
    BASE / "monthly_summary" / MONTH / "reference.csv"
)

OUTPUT.mkdir(parents=True, exist_ok=True)

if not INPUT.exists():
    raise SystemExit(f"Input not found: {INPUT}")

# ==========================================
# LOAD RAW OCR DATA
# ==========================================

raw = pd.read_csv(
    INPUT,
    dtype={
        "Order_ID": str,
        "Delivery_Date": str,
        "Start_Time": str,
        "End_Time": str
    }
)

required = {
    "Order_ID",
    "Delivery_Date",
    "Distance_km",
    "Distance_Quality",
    "Start_Time",
    "End_Time",
    "Time_Quality",
    "Block_Y",
    "Source_File",
    "OCR_Version"
}

if not required.issubset(raw.columns):
    raise SystemExit(
        f"Missing columns: {required - set(raw.columns)}"
    )

raw["Screenshot"] = raw["Source_File"].str.replace(
    r"_V3[ABC]_lines\.csv$",
    "",
    regex=True
)

valid_mask = raw["Order_ID"].fillna("").str.fullmatch(
    r"ORD_[0-9a-f]{20}"
)

unidentified = raw.loc[~valid_mask].copy()
valid = raw.loc[valid_mask].copy()

if valid.empty:
    raise SystemExit("No valid order IDs found.")

audit = []

def log(order_id, field, value, method, evidence=""):
    audit.append({
        "Order_ID": order_id,
        "Field": field,
        "Selected_Value": value,
        "Method": method,
        "Evidence": evidence
    })

# ==========================================
# CONSENSUS SELECTION
# ==========================================

def select_value(observations):

    if not observations:
        return None, "Missing", ""

    votes = defaultdict(set)

    for value, version in observations:
        votes[value].add(version)

    evidence = " | ".join(
        f"{value}: {','.join(sorted(versions))}"
        for value, versions in sorted(
            votes.items(),
            key=lambda item: str(item[0])
        )
    )

    if len(votes) == 1:

        value = next(iter(votes))
        versions = votes[value]

        if len(versions) >= 2:
            return value, "Cross_Validated", evidence

        if "V3B" in versions:
            return value, "Primary_Source", evidence

        return value, "Fallback_Source", evidence

    ranked = sorted(
        votes.items(),
        key=lambda item: len(item[1]),
        reverse=True
    )

    best_value, best_versions = ranked[0]

    if (
        len(best_versions) >= 2
        and len(best_versions) > len(ranked[1][1])
    ):
        return best_value, "Consensus_Conflict", evidence

    return None, "Unresolved_Conflict", evidence

# ==========================================
# DISTANCE CONSOLIDATION
# ==========================================

def merge_distance(group):

    manual = group.loc[
        group["Distance_Quality"].eq("Manual_Verified"),
        "Distance_km"
    ].dropna().unique()

    if len(manual) > 1:
        return None, "Manual_Conflict", str(manual)

    if len(manual) == 1:
        return (
            float(manual[0]),
            "Manual_Verified",
            "Source-verified correction"
        )


    direct = []
    inferred = []

    for _, row in group.iterrows():

        if pd.isna(row["Distance_km"]):
            continue

        value = float(row["Distance_km"])

        if value < 0:
            continue

        observation = (
            round(value, 1),
            row["OCR_Version"]
        )

        if row["Distance_Quality"] == "Decimal":
            direct.append(observation)

        elif row["Distance_Quality"] == "Inferred_Decimal":
            inferred.append(observation)

    if direct:

        value, quality, evidence = select_value(direct)

        if inferred:
            evidence += " | Inferred candidates: " + str(
                sorted(set(inferred))
            )

        return value, quality, evidence

    value, quality, evidence = select_value(inferred)

    if value is not None:
        quality = "Inferred_" + quality

    return value, quality, evidence

# ==========================================
# TIME CONSOLIDATION
# ==========================================

def merge_times(group):

    observations = []

    for _, row in group.iterrows():

        start = row["Start_Time"]
        end = row["End_Time"]

        if pd.isna(start) or pd.isna(end):
            continue

        try:
            start_dt = datetime.strptime(start, "%H:%M")
            end_dt = datetime.strptime(end, "%H:%M")
        except ValueError:
            continue

        duration = int(
            (end_dt - start_dt).total_seconds() / 60
        )

        if duration < 0:
            continue

        observations.append(
            ((start, end), row["OCR_Version"])
        )

    pair, quality, evidence = select_value(observations)

    if pair is None:
        return None, None, None, quality, evidence

    start, end = pair

    duration = int(
        (
            datetime.strptime(end, "%H:%M")
            - datetime.strptime(start, "%H:%M")
        ).total_seconds() / 60
    )

    if duration == 0:
        quality = "Zero_Duration_" + quality

    return start, end, duration, quality, evidence

# ==========================================
# DIRECT DATE CONSOLIDATION
# ==========================================

def merge_date(group):

    observations = []
    outside_month = []

    for _, row in group.iterrows():

        value = row["Delivery_Date"]

        if pd.isna(value):
            continue

        try:
            date = datetime.strptime(
                str(value),
                "%Y-%m-%d"
            ).strftime("%Y-%m-%d")
        except ValueError:
            continue

        if not date.startswith(MONTH + "-"):
            outside_month.append(date)
            continue

        observations.append(
            (date, row["OCR_Version"])
        )

    # Dates are handled conservatively.
    # Conflicting calendar dates remain unresolved.

    dates = {value for value, _ in observations}

    if outside_month:
        return None, "Date_Conflict", str(
            sorted(dates | set(outside_month))
        )

    if len(dates) > 1:
        return None, "Date_Conflict", str(sorted(dates))

    value, quality, evidence = select_value(observations)

    if value is not None:
        quality = "Header_" + quality

    return value, quality, evidence

# ==========================================
# MERGE BY UNIQUE ORDER ID
# ==========================================

records = []

for order_id, group in valid.groupby("Order_ID"):

    distance, distance_quality, distance_evidence = (
        merge_distance(group)
    )

    start, end, duration, time_quality, time_evidence = (
        merge_times(group)
    )

    date, date_quality, date_evidence = merge_date(group)

    screenshots = sorted(group["Screenshot"].unique())
    versions = sorted(group["OCR_Version"].unique())

    methods = set(
        group.get(
            "ID_Reconciliation",
            pd.Series(dtype=str)
        ).dropna()
    )

    id_review = bool(
        methods & {
            "Provisional_Surrogate",
            "Single_Source",
            "Unaligned_Review",
            "Coordinate_Review"
        }
    )

    records.append({
        "ID_Review_Required": id_review,
        "ID_Reconciliation_Methods": " | ".join(sorted(methods)),
        "Order_ID": order_id,
        "Delivery_Date": date,
        "Date_Quality": date_quality,
        "Distance_km": distance,
        "Distance_Quality": distance_quality,
        "Start_Time": start,
        "End_Time": end,
        "Duration_Minutes": duration,
        "Time_Quality": time_quality,
        "Screenshot_Count": len(screenshots),
        "OCR_Record_Count": len(group),
        "OCR_Versions": ",".join(versions),
        "Source_Files": " | ".join(screenshots)
    })

    log(
        order_id, "Distance_km", distance,
        distance_quality, distance_evidence
    )

    log(
        order_id, "Delivery_Time",
        f"{start} - {end}",
        time_quality, time_evidence
    )

    log(
        order_id, "Delivery_Date", date,
        date_quality, date_evidence
    )

data = pd.DataFrame(records).set_index("Order_ID")

direct_dates = int(
    data["Delivery_Date"].notna().sum()
)

# ==========================================
# BUILD SCREENSHOT SEQUENCES
# ==========================================

# OCR variants must agree on order position.
# Shared order IDs connect adjacent screenshots.

sequences = []
sequence_issues = []

for screenshot, group in valid.groupby("Screenshot"):

    variants = {}

    for version, rows in group.groupby("OCR_Version"):

        sequence = (
            rows.sort_values("Block_Y")["Order_ID"]
            .drop_duplicates()
            .tolist()
        )

        variants[version] = sequence

    if not variants:
        continue

    primary = variants.get("V3B")

    if primary is None:
        primary = max(variants.values(), key=len)

    # Use only adjacent relationships supported
    # by at least two OCR variants.

    edge_votes = defaultdict(set)

    for version, sequence in variants.items():

        for first, second in zip(
            sequence,
            sequence[1:]
        ):
            edge_votes[(first, second)].add(version)

    accepted_edges = []

    for edge, versions in edge_votes.items():

        if len(versions) >= 2:

            reverse = (edge[1], edge[0])

            if len(edge_votes.get(reverse, set())) >= 2:

                sequence_issues.append({
                    "Screenshot": screenshot,
                    "Issue": "Conflicting_Order_Sequence",
                    "Details": str(edge)
                })

                continue

            accepted_edges.append(edge)

    sequences.append({
        "Screenshot": screenshot,
        "Sequence": primary,
        "Edges": accepted_edges
    })

# ==========================================
# DETECT CHRONOLOGICAL DIRECTION V2
# ==========================================

sequences.sort(key=lambda item: item["Screenshot"])

ascending = 0
descending = 0
previous_date = None

for item in sequences:

    known_dates = [
        data.at[order_id, "Delivery_Date"]
        for order_id in item["Sequence"]
        if pd.notna(
            data.at[order_id, "Delivery_Date"]
        )
    ]

    for current_date in known_dates:

        if previous_date is not None:

            if current_date > previous_date:
                ascending += 1

            elif current_date < previous_date:
                descending += 1

        previous_date = current_date

direction = "Unknown"

if ascending > 0 and descending == 0:
    direction = "Ascending"

elif descending > 0 and ascending == 0:
    direction = "Descending"

# ==========================================
# BUILD DATE CONSTRAINT GRAPH V2
# ==========================================

successors = defaultdict(set)
predecessors = defaultdict(set)

def add_edge(first, second):

    if first == second:
        return

    if direction == "Descending":
        first, second = second, first

    successors[first].add(second)
    predecessors[second].add(first)

cross_screenshot_edges = 0
overlap_connections = 0

if direction != "Unknown":

    # Internal screenshot relationships

    for item in sequences:

        for first, second in item["Edges"]:
            add_edge(first, second)

    # Relationships between consecutive screenshots

    for previous, current in zip(
        sequences, sequences[1:]
    ):

        first_sequence = previous["Sequence"]
        second_sequence = current["Sequence"]

        if not first_sequence or not second_sequence:
            continue

        shared = (
            set(first_sequence)
            & set(second_sequence)
        )

        if shared:

            overlap_connections += 1

            # Shared IDs already connect the graphs.
            # No additional edge is necessary.

            continue

        # Connect non-overlapping chronological screenshots.
        # This creates ordering constraints, not equal dates.

        add_edge(
            first_sequence[-1],
            second_sequence[0]
        )

        cross_screenshot_edges += 1

print("\n--- CHRONOLOGY GRAPH V2 ---")
print(f"Overlap connections: {overlap_connections}")
print(f"Cross-screenshot edges: {cross_screenshot_edges}")

# ==========================================
# PROPAGATE DATE BOUNDS
# ==========================================

# An unknown order may receive a date only
# when both chronological bounds agree.
#
# Example:
# Known 12 Feb -> Unknown -> Known 12 Feb
# Result: Unknown = 12 Feb
#
# Known 12 Feb -> Unknown -> Known 14 Feb
# Result: remains unresolved.

lower_bounds = {}
upper_bounds = {}

for order_id, row in data.iterrows():

    date = row["Delivery_Date"]

    if pd.notna(date):
        lower_bounds[order_id] = date
        upper_bounds[order_id] = date

def propagate(bounds, graph, use_max):

    queue = deque(bounds.keys())

    while queue:

        current = queue.popleft()
        value = bounds[current]

        for target in graph.get(current, set()):

            old = bounds.get(target)

            if old is None:
                candidate = value

            elif use_max:
                candidate = max(old, value)

            else:
                candidate = min(old, value)

            if candidate != old:
                bounds[target] = candidate
                queue.append(target)

    return bounds

if direction != "Unknown":

    lower_bounds = propagate(
        lower_bounds,
        successors,
        use_max=True
    )

    upper_bounds = propagate(
        upper_bounds,
        predecessors,
        use_max=False
    )

# ==========================================
# APPLY SUPPORTED DATE INFERENCE
# ==========================================

propagated_dates = 0

for order_id in data.index:

    lower = lower_bounds.get(order_id)
    upper = upper_bounds.get(order_id)

    existing = data.at[order_id, "Delivery_Date"]
    quality = data.at[order_id, "Date_Quality"]

    if lower and upper and lower > upper:

        data.at[order_id, "Date_Quality"] = (
            "Chronology_Conflict"
        )

        log(
            order_id,
            "Delivery_Date",
            existing,
            "Chronology_Conflict",
            f"Lower={lower}; Upper={upper}"
        )

        continue

    if pd.notna(existing):
        continue

    if quality == "Date_Conflict":
        continue

    if lower and upper and lower == upper:

        data.at[order_id, "Delivery_Date"] = lower

        data.at[order_id, "Date_Quality"] = (
            "Chronology_Bounded"
        )

        propagated_dates += 1

        log(
            order_id,
            "Delivery_Date",
            lower,
            "Chronology_Bounded",
            f"Lower={lower}; Upper={upper}"
        )

    elif lower or upper:

        data.at[order_id, "Date_Quality"] = (
            "Partial_Date_Bounds"
        )

data["Date_Lower_Bound"] = [
    lower_bounds.get(order_id)
    for order_id in data.index
]

data["Date_Upper_Bound"] = [
    upper_bounds.get(order_id)
    for order_id in data.index
]

# ==========================================
# DERIVED CALENDAR FIELDS
# ==========================================

dates = pd.to_datetime(
    data["Delivery_Date"],
    errors="coerce"
)

iso = dates.dt.isocalendar()

data["Year"] = dates.dt.year.astype("Int64")
data["Month"] = dates.dt.month.astype("Int64")
data["ISO_Year"] = iso.year
data["ISO_Week"] = iso.week
data["Weekday"] = dates.dt.day_name()

data["Delivery_Hour"] = pd.to_numeric(
    data["Start_Time"].str.slice(0, 2),
    errors="coerce"
).astype("Int64")

# ==========================================
# QUALITY CLASSIFICATION
# ==========================================

def classify(row):

    issues = []

    if row.get("ID_Review_Required", False):
        issues.append("ID_Review_Required")

    if pd.isna(row["Delivery_Date"]):
        issues.append("Missing_Date")

    if pd.isna(row["Distance_km"]):
        issues.append("Missing_Distance")

    if pd.isna(row["Duration_Minutes"]):
        issues.append("Missing_Time")

    elif row["Duration_Minutes"] == 0:
        issues.append("Zero_Duration")

    for field in [
        "Date_Quality",
        "Distance_Quality",
        "Time_Quality"
    ]:

        if "Conflict" in str(row[field]):
            issues.append(field + "_Conflict")

    if str(row["Distance_Quality"]).startswith(
        "Inferred_"
    ):
        issues.append("Inferred_Distance")

    if issues:
        return "Review", "; ".join(issues)

    if row["Date_Quality"] == "Chronology_Bounded":
        return "Inferred_Date", ""

    return "Parsed", ""

quality_results = data.apply(classify, axis=1)

data["Data_Quality"] = [
    result[0] for result in quality_results
]

data["Issues"] = [
    result[1] for result in quality_results
]

data = data.reset_index()

data = data.sort_values(
    ["Delivery_Date", "Start_Time", "Order_ID"],
    na_position="last"
).reset_index(drop=True)

# ==========================================
# MONTHLY RECONCILIATION
# ==========================================

order_count = len(data)

distance_total = sum(
    (
        Decimal(str(value))
        for value in data["Distance_km"].dropna()
    ),
    Decimal("0")
)

missing_dates = int(
    data["Delivery_Date"].isna().sum()
)

missing_distances = int(
    data["Distance_km"].isna().sum()
)

missing_times = int(
    data["Duration_Minutes"].isna().sum()
)

zero_durations = int(
    data["Duration_Minutes"].eq(0).sum()
)

reference_orders = None
reference_distance = None
reference_tips = None

order_difference = None
distance_difference = None
distance_deviation = None

order_status = "NO_REFERENCE"
distance_status = "NO_REFERENCE"

if REFERENCE.exists():

    reference = pd.read_csv(REFERENCE)

    reference = reference.loc[
        reference["Month"].astype(str) == MONTH
    ]

    if not reference.empty:

        row = reference.iloc[0]

        if pd.notna(row.get("Total_Deliveries")):

            reference_orders = int(
                row["Total_Deliveries"]
            )

            order_difference = (
                order_count - reference_orders
            )

            order_status = (
                "PASS"
                if order_difference == 0
                else "REVIEW_REQUIRED"
            )

        if pd.notna(row.get("Total_Distance_km")):

            reference_distance = Decimal(
                str(row["Total_Distance_km"])
            )

            distance_difference = (
                distance_total - reference_distance
            )

            if reference_distance > 0:

                distance_deviation = float(
                    abs(distance_difference)
                    / reference_distance
                    * 100
                )

                if missing_distances > 0:
                    distance_status = "INCOMPLETE"

                elif distance_deviation <= DISTANCE_TOLERANCE:
                    distance_status = "PASS"

                elif distance_deviation <= 0.5:
                    distance_status = "WARNING"

                else:
                    distance_status = "REVIEW_REQUIRED"

        if pd.notna(row.get("Total_Tips_CHF")):

            reference_tips = float(
                row["Total_Tips_CHF"]
            )

# ==========================================
# SUMMARY
# ==========================================

summary = pd.DataFrame([{
    "Month": MONTH,
    "Raw_OCR_Blocks": len(raw),
    "Unique_Orders": order_count,
    "Reference_Orders": reference_orders,
    "Order_Difference": order_difference,
    "Order_Reconciliation": order_status,
    "Total_Distance_km": float(distance_total),
    "Reference_Distance_km": (
        float(reference_distance)
        if reference_distance is not None
        else None
    ),
    "Distance_Difference_km": (
        float(distance_difference)
        if distance_difference is not None
        else None
    ),
    "Distance_Deviation_Percent": distance_deviation,
    "Distance_Reconciliation": distance_status,
    "Reference_Tips_CHF": reference_tips,
    "Direct_Date_Orders": direct_dates,
    "Propagated_Date_Orders": propagated_dates,
    "Missing_Dates": missing_dates,
    "Missing_Distances": missing_distances,
    "Missing_Times": missing_times,
    "Zero_Durations": zero_durations,
    "Unidentified_Raw_Blocks": len(unidentified),
    "Chronological_Direction": direction,
    "Ascending_Evidence": ascending,
    "Descending_Evidence": descending
}])

review = data.loc[
    data["Data_Quality"] == "Review"
].copy()

audit_df = pd.DataFrame(audit)

sequence_df = pd.DataFrame(
    sequence_issues,
    columns=["Screenshot", "Issue", "Details"]
)

# ==========================================
# EXPORT CSV FILES
# ==========================================

data.to_csv(
    OUTPUT / f"deliveries_merged_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

summary.to_csv(
    OUTPUT / f"reconciliation_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

review.to_csv(
    OUTPUT / f"quality_review_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

audit_df.to_csv(
    OUTPUT / f"merge_audit_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

unidentified.to_csv(
    OUTPUT / f"unidentified_blocks_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

# ==========================================
# EXPORT EXCEL REPORT
# ==========================================

excel_path = (
    OUTPUT / f"deliveries_merged_{MONTH}.xlsx"
)

with pd.ExcelWriter(
    excel_path,
    engine="openpyxl"
) as writer:

    data.to_excel(
        writer,
        sheet_name="Deliveries",
        index=False
    )

    summary.to_excel(
        writer,
        sheet_name="Reconciliation",
        index=False
    )

    review.to_excel(
        writer,
        sheet_name="Quality_Review",
        index=False
    )

    audit_df.to_excel(
        writer,
        sheet_name="Merge_Audit",
        index=False
    )

    unidentified.to_excel(
        writer,
        sheet_name="Unidentified_Blocks",
        index=False
    )

    sequence_df.to_excel(
        writer,
        sheet_name="Sequence_Issues",
        index=False
    )

    for sheet in writer.book.worksheets:

        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions

        for column in sheet.columns:

            width = max(
                len(str(cell.value or ""))
                for cell in column
            )

            sheet.column_dimensions[
                column[0].column_letter
            ].width = min(width + 3, 60)

# ==========================================
# TERMINAL REPORT
# ==========================================

print("\n--- V3 MERGE REPORT ---")
print(f"Month: {MONTH}")
print(f"Raw OCR blocks: {len(raw)}")
print(f"Unique orders: {order_count}")
print(f"Unidentified raw blocks: {len(unidentified)}")

print("\n--- CHRONOLOGY ---")
print(f"Direction: {direction}")
print(f"Ascending evidence: {ascending}")
print(f"Descending evidence: {descending}")

print("\n--- DATE RESOLUTION ---")
print(f"Direct date orders: {direct_dates}")
print(f"Propagated dates: {propagated_dates}")
print(f"Missing dates: {missing_dates}")

print(
    f"Date completeness: "
    f"{(order_count - missing_dates) / order_count * 100:.2f}%"
)

print("\n--- DATE QUALITY ---")
print(data["Date_Quality"].value_counts().to_string())

print("\n--- DISTANCE QUALITY ---")
print(
    data["Distance_Quality"]
    .value_counts()
    .to_string()
)

print("\n--- TIME QUALITY ---")
print(
    data["Time_Quality"]
    .value_counts()
    .to_string()
)

print("\n--- MONTHLY RECONCILIATION ---")
print(f"Extracted orders: {order_count}")
print(f"Reference orders: {reference_orders}")
print(f"Order difference: {order_difference}")
print(f"Order status: {order_status}")

print(f"\nExtracted distance: {distance_total} km")
print(f"Reference distance: {reference_distance} km")
print(f"Distance difference: {distance_difference} km")

if distance_deviation is not None:
    print(f"Distance deviation: {distance_deviation:.4f}%")

print(f"Distance status: {distance_status}")

print("\n--- DATA QUALITY ---")
print(f"Missing dates: {missing_dates}")
print(f"Missing distances: {missing_distances}")
print(f"Missing times: {missing_times}")
print(f"Zero durations: {zero_durations}")
print(f"Orders requiring review: {len(review)}")

print("\n" + data["Data_Quality"].value_counts().to_string())

print(f"\nOutput: {OUTPUT}")
print("Completed successfully.")

