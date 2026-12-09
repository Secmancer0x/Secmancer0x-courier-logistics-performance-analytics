
from pathlib import Path
from collections import defaultdict, Counter
from calendar import monthrange
from datetime import datetime
import argparse
import pandas as pd

# ==========================================
# CONFIGURATION
# ==========================================

BASE = Path(__file__).resolve().parent.parent

parser = argparse.ArgumentParser()
parser.add_argument("month")
parser.add_argument("--input", type=Path)
args = parser.parse_args()

MONTH = args.month
month_dt = datetime.strptime(MONTH, "%Y-%m")

MONTH_START = MONTH + "-01"
MONTH_END = (
    MONTH + "-"
    + str(monthrange(month_dt.year, month_dt.month)[1])
)

DELIVERY_DIR = BASE / "output" / MONTH / "deliveries"
SHIFT_DIR = BASE / "output" / MONTH / "shifts"

MERGED_PATH = (
    DELIVERY_DIR / "merged_v3" /
    f"deliveries_merged_{MONTH}.csv"
)

RAW_PATH = (
    args.input if args.input is not None
    else DELIVERY_DIR / f"deliveries_v3_raw_{MONTH}.csv"
)

SHIFT_PATH = (
    SHIFT_DIR / f"shifts_all_{MONTH}.csv"
)

OUTPUT = DELIVERY_DIR / "resolved_v4"

for path in [MERGED_PATH, RAW_PATH, SHIFT_PATH]:
    if not path.exists():
        raise SystemExit(f"Missing input: {path}")

OUTPUT.mkdir(parents=True, exist_ok=True)

# ==========================================
# LOAD DATA
# ==========================================

data = pd.read_csv(MERGED_PATH)
data = data.set_index("Order_ID")

raw = pd.read_csv(RAW_PATH)

shifts = pd.read_csv(SHIFT_PATH)

shifts["Shift_Date"] = pd.to_datetime(
    shifts["Shift_Date"],
    errors="coerce"
).dt.strftime("%Y-%m-%d")

shifts = shifts.dropna(
    subset=["Shift_Date"]
)

shifts = shifts[
    shifts["Shift_Date"].str.startswith(MONTH)
].copy()

raw["Screenshot"] = raw["Source_File"].str.replace(
    r"_V3[ABC]_lines\.csv$",
    "",
    regex=True
)

raw = raw[
    raw["Order_ID"].isin(data.index)
].copy()

calendar_days = pd.date_range(
    MONTH_START,
    MONTH_END
).strftime("%Y-%m-%d").tolist()

working_days = set(shifts["Shift_Date"])

original_dates = data["Delivery_Date"].copy()

initial_missing = int(
    original_dates.isna().sum()
)

audit = []
domains = {}
candidate_methods = {}

# ==========================================
# TIME CONVERSION
# ==========================================

def minutes(value):

    if pd.isna(value):
        return None

    try:
        parts = str(value).split(":")
        hour = int(parts[0])
        minute = int(parts[1])

        if not 0 <= hour <= 23:
            return None

        if not 0 <= minute <= 59:
            return None

        return hour * 60 + minute

    except (ValueError, IndexError):
        return None

# ==========================================
# INDEX SHIFT INTERVALS
# ==========================================

shift_intervals = defaultdict(list)

for _, row in shifts.iterrows():

    start = minutes(row["Start_Time"])
    end = minutes(row["End_Time"])

    if start is None or end is None:
        continue

    if end < start:
        continue

    shift_intervals[row["Shift_Date"]].append(
        (start, end)
    )

# ==========================================
# BUILD INITIAL DATE DOMAINS
# ==========================================

initial_stats = Counter()

for order_id, row in data.iterrows():

    known_date = row["Delivery_Date"]

    # Preserve existing dates.

    if pd.notna(known_date):

        domains[order_id] = {str(known_date)}
        candidate_methods[order_id] = "Existing_Date"

        continue

    lower = row.get("Date_Lower_Bound")
    upper = row.get("Date_Upper_Bound")

    lower = (
        str(lower)
        if pd.notna(lower)
        else MONTH_START
    )

    upper = (
        str(upper)
        if pd.notna(upper)
        else MONTH_END
    )

    allowed = {
        day for day in calendar_days
        if lower <= day <= upper
    }

    if not allowed:

        domains[order_id] = set()
        candidate_methods[order_id] = "Invalid_Bounds"

        initial_stats["Invalid_Bounds"] += 1

        continue

    # Dates matching the recorded delivery time.

    start = minutes(row["Start_Time"])
    end = minutes(row["End_Time"])

    matches = set()

    if (
        start is not None
        and end is not None
        and end >= start
    ):

        for day in allowed:

            for shift_start, shift_end in (
                shift_intervals.get(day, [])
            ):

                if (
                    start >= shift_start
                    and end <= shift_end
                ):
                    matches.add(day)
                    break

    if matches:

        domains[order_id] = matches
        candidate_methods[order_id] = "Shift_Time"

        if len(matches) == 1:
            initial_stats["Unique_Shift_Date"] += 1
        else:
            initial_stats["Multiple_Shift_Dates"] += 1

    else:

        # Do not force a working-day assignment when
        # the recorded times match no available shift.

        domains[order_id] = allowed
        candidate_methods[order_id] = "Calendar_Bounds"

        initial_stats["No_Shift_Match"] += 1

initial_domains = {
    order_id: dates.copy()
    for order_id, dates in domains.items()
}

# ==========================================
# BUILD CHRONOLOGICAL RELATIONSHIPS
# ==========================================

sequences = []
edges = set()

for screenshot, group in raw.groupby(
    "Screenshot", sort=True
):

    variants = {}

    for version, rows in group.groupby(
        "OCR_Version"
    ):

        variants[version] = (
            rows.sort_values("Block_Y")["Order_ID"]
            .drop_duplicates()
            .tolist()
        )

    if not variants:
        continue

    primary = variants.get("V3B")

    if primary is None:
        primary = max(variants.values(), key=len)

    edge_votes = defaultdict(set)

    for version, sequence in variants.items():

        for first, second in zip(
            sequence,
            sequence[1:]
        ):

            if first != second:
                edge_votes[(first, second)].add(
                    version
                )

    for edge, votes in edge_votes.items():

        reverse = (edge[1], edge[0])

        if (
            len(votes) >= 2
            and len(edge_votes.get(reverse, set())) < 2
        ):

            edges.add(edge)

    sequences.append(
        (screenshot, primary)
    )

# ==========================================
# VERIFY CHRONOLOGICAL DIRECTION
# ==========================================

ascending = 0
descending = 0
previous_date = None

for _, sequence in sequences:

    for order_id in sequence:

        date = original_dates.at[order_id]

        if pd.isna(date):
            continue

        if previous_date is not None:

            if date > previous_date:
                ascending += 1

            elif date < previous_date:
                descending += 1

        previous_date = date

direction = "Unknown"

if ascending > 0 and descending == 0:
    direction = "Ascending"

elif descending > 0 and ascending == 0:
    direction = "Descending"

print("\n--- DATE RESOLUTION ENGINE V4 ---")
print(f"Month: {MONTH}")
print(f"Chronological direction: {direction}")

if direction == "Unknown":
    raise SystemExit(
        "Chronology not established. No dates changed."
    )

# ==========================================
# CONNECT ADJACENT SCREENSHOTS
# ==========================================

overlaps = 0
cross_edges = 0

for previous, current in zip(
    sequences,
    sequences[1:]
):

    first = previous[1]
    second = current[1]

    if not first or not second:
        continue

    shared = set(first) & set(second)

    if shared:

        overlaps += 1

    elif first[-1] != second[0]:

        edges.add((first[-1], second[0]))
        cross_edges += 1

if direction == "Descending":

    edges = {
        (second, first)
        for first, second in edges
    }

edges = sorted(edges)

# ==========================================
# DAY BOUNDARY DETECTION V4
# ==========================================

DAY_BOUNDARY_THRESHOLD = 120

strict_edges = set()
boundary_audit = []

for first, second in edges:

    start_a = minutes(data.at[first, "Start_Time"])
    start_b = minutes(data.at[second, "Start_Time"])

    if start_a is None or start_b is None:
        continue

    drop = start_a - start_b

    if drop < DAY_BOUNDARY_THRESHOLD:
        continue

    strict_edges.add((first, second))

    boundary_audit.append({
        "Previous_Order": first,
        "Next_Order": second,
        "Previous_Time": data.at[first, "Start_Time"],
        "Next_Time": data.at[second, "Start_Time"],
        "Drop_Minutes": drop,
        "Previous_Candidates": " | ".join(
            sorted(domains[first])
        ),
        "Next_Candidates": " | ".join(
            sorted(domains[second])
        )
    })

print("\n--- DAY BOUNDARY DETECTION V4 ---")
print(f"Threshold: {DAY_BOUNDARY_THRESHOLD} minutes")
print(f"Potential day boundaries: {len(strict_edges)}")

boundary_df = pd.DataFrame(boundary_audit)

boundary_df.to_csv(
    OUTPUT / f"day_boundaries_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

# ==========================================
# ITERATIVE CONSTRAINT PROPAGATION
# ==========================================

# For chronological neighbours A and B:
#
# Date(A) <= Date(B)
#
# Remove dates that cannot satisfy this constraint.
# Repeat until candidate sets stop changing.

iterations = 0
removed_candidates = 0
conflicts = []

while True:

    iterations += 1
    changed = False

    for first, second in edges:

        first_dates = domains[first]
        second_dates = domains[second]

        if not first_dates or not second_dates:

            conflicts.append({
                "First_Order": first,
                "Second_Order": second,
                "Issue": "Empty_Date_Domain"
            })

            break

        new_first = {
            date for date in first_dates
            if (
                date < max(second_dates)
                if (first, second) in strict_edges
                else date <= max(second_dates)
            )
        }

        new_second = {
            date for date in second_dates
            if (
                date > min(first_dates)
                if (first, second) in strict_edges
                else date >= min(first_dates)
            )
        }

        if not new_first or not new_second:

            conflicts.append({
                "First_Order": first,
                "Second_Order": second,
                "Issue": "Chronology_Shift_Conflict"
            })

            break

        if new_first != first_dates:

            removed_candidates += (
                len(first_dates) - len(new_first)
            )

            domains[first] = new_first
            changed = True

        if new_second != second_dates:

            removed_candidates += (
                len(second_dates) - len(new_second)
            )

            domains[second] = new_second
            changed = True

    if conflicts or not changed:
        break

# ==========================================
# SAFETY CHECK
# ==========================================

# If the shift-constrained chronology is inconsistent,
# do not publish any new inferred dates from this run.

safe_to_apply = (
    not conflicts
    and all(domains.values())
)

if not safe_to_apply:

    print(
        "WARNING: Date constraints are inconsistent."
    )

    print(
        "Existing dates preserved. "
        "Automatic assignments blocked."
    )

# ==========================================
# APPLY SUPPORTED DATE INFERENCE
# ==========================================

resolved = 0
resolution_stats = Counter()

data["Initial_Date_Candidates"] = ""
data["Final_Date_Candidates"] = ""
data["Candidate_Count"] = 0
data["Date_Resolution_Method"] = ""

for order_id, row in data.iterrows():

    initial = initial_domains[order_id]
    final = domains[order_id]

    method = candidate_methods[order_id]

    data.at[
        order_id, "Initial_Date_Candidates"
    ] = " | ".join(sorted(initial))

    data.at[
        order_id, "Final_Date_Candidates"
    ] = " | ".join(sorted(final))

    data.at[
        order_id, "Candidate_Count"
    ] = len(final)

    data.at[
        order_id, "Date_Resolution_Method"
    ] = method

    if pd.notna(original_dates.at[order_id]):
        continue

    if not safe_to_apply:

        resolution_stats["Blocked_By_Conflict"] += 1
        continue

    if len(final) != 1:

        resolution_stats["Ambiguous_Date"] += 1
        continue

    if "Conflict" in str(row["Date_Quality"]):

        resolution_stats["Existing_Date_Conflict"] += 1
        continue

    selected = next(iter(final))

    if method == "Shift_Time":

        if len(initial) == 1:
            quality = "Inferred_Unique_Shift"
        else:
            quality = "Inferred_Shift_Chronology_V4"

    else:

        quality = "Inferred_Chronology_V4"

    data.at[order_id, "Delivery_Date"] = selected

    data.at[order_id, "Date_Quality"] = quality

    resolved += 1
    resolution_stats[quality] += 1

    audit.append({
        "Order_ID": order_id,
        "Selected_Date": selected,
        "Method": quality,
        "Initial_Candidates": " | ".join(
            sorted(initial)
        ),
        "Final_Candidates": " | ".join(
            sorted(final)
        )
    })

# ==========================================
# REFRESH DERIVED CALENDAR FIELDS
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

# ==========================================
# REFRESH QUALITY FLAGS
# ==========================================

for order_id, row in data.iterrows():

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

        data.at[
            order_id, "Data_Quality"
        ] = "Review"

    elif str(row["Date_Quality"]).startswith(
        "Inferred_"
    ):

        data.at[
            order_id, "Data_Quality"
        ] = "Inferred_Date"

    else:

        data.at[
            order_id, "Data_Quality"
        ] = "Parsed"

    data.at[
        order_id, "Issues"
    ] = "; ".join(issues)

# ==========================================
# EXPORT RESULTS
# ==========================================

data = data.reset_index()

data = data.sort_values(
    ["Delivery_Date", "Start_Time", "Order_ID"],
    na_position="last"
)

missing = data[
    data["Delivery_Date"].isna()
].copy()

review = data[
    data["Data_Quality"] == "Review"
].copy()

audit_df = pd.DataFrame(
    audit,
    columns=[
        "Order_ID",
        "Selected_Date",
        "Method",
        "Initial_Candidates",
        "Final_Candidates"
    ]
)

conflict_df = pd.DataFrame(
    conflicts,
    columns=[
        "First_Order",
        "Second_Order",
        "Issue"
    ]
)

data.to_csv(
    OUTPUT / f"deliveries_resolved_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

missing.to_csv(
    OUTPUT / f"unresolved_dates_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

audit_df.to_csv(
    OUTPUT / f"date_audit_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

with pd.ExcelWriter(
    OUTPUT / f"deliveries_resolved_{MONTH}.xlsx",
    engine="openpyxl"
) as writer:

    data.to_excel(
        writer,
        sheet_name="Deliveries",
        index=False
    )

    missing.to_excel(
        writer,
        sheet_name="Unresolved_Dates",
        index=False
    )

    review.to_excel(
        writer,
        sheet_name="Quality_Review",
        index=False
    )

    audit_df.to_excel(
        writer,
        sheet_name="Date_Audit",
        index=False
    )

    conflict_df.to_excel(
        writer,
        sheet_name="Constraint_Conflicts",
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
            ].width = min(width + 3, 65)

# ==========================================
# FINAL REPORT
# ==========================================

print("\n--- SHIFT INPUT ---")
print(f"All shifts: {len(shifts)}")
print(f"Working days: {len(working_days)}")

print("\n--- INITIAL CANDIDATES ---")

for key, value in initial_stats.items():
    print(f"{key}: {value}")

print("\n--- CONSTRAINT PROPAGATION ---")
print(f"Overlap connections: {overlaps}")
print(f"Cross-screenshot edges: {cross_edges}")
print(f"Chronological constraints: {len(edges)}")
print(f"Iterations: {iterations}")
print(f"Removed candidates: {removed_candidates}")
print(f"Conflicts: {len(conflicts)}")
print(f"Safe to apply: {safe_to_apply}")

print("\n--- DATE RESOLUTION RESULTS ---")
print(f"Total orders: {len(data)}")
print(f"Initial missing dates: {initial_missing}")
print(f"New inferred dates: {resolved}")
print(f"Remaining missing dates: {len(missing)}")

print(
    f"Date completeness: "
    f"{data['Delivery_Date'].notna().mean()*100:.2f}%"
)

print("\n--- RESOLUTION METHODS ---")

for key, value in resolution_stats.items():
    print(f"{key}: {value}")

print("\n--- DATE QUALITY ---")
print(data["Date_Quality"].value_counts().to_string())

print("\n--- DATA INTEGRITY ---")
print(f"Unique orders: {data.Order_ID.nunique()}")
print(
    f"Total distance: "
    f"{data.Distance_km.sum():.2f} km"
)

print(f"Missing times: {data.Duration_Minutes.isna().sum()}")
print(f"Orders requiring review: {len(review)}")

if conflicts:

    print("\n--- CONFLICT DETAILS ---")
    print(conflict_df.to_string(index=False))

print(f"\nOutput: {OUTPUT}")
print("Completed successfully.")

