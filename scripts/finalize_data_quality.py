from pathlib import Path
import pandas as pd

BASE = Path(__file__).resolve().parent.parent
OUTPUT = BASE / "output"
FINAL = OUTPUT / "analytics"

FINAL.mkdir(parents=True, exist_ok=True)

deliveries = []
shifts = []

# LOAD MONTHLY DATASETS

reference = pd.read_csv(BASE / "database" / "monthly_reference_master.csv")
months = sorted(reference["Month"].unique())
if not months:
    raise ValueError("No reference months found.")

for month in months:

    folder = (
        OUTPUT / month / "deliveries" / "resolved_v4"
    )

    source = folder / f"deliveries_final_{month}.csv"

    if not source.exists():
        source = folder / f"deliveries_resolved_{month}.csv"

    d = pd.read_csv(source, low_memory=False)

    s = pd.read_excel(
        OUTPUT / month / "shifts" / f"shifts_{month}.xlsx",
        sheet_name="All_Shifts"
    )

    d["Dataset_Month"] = month
    s["Dataset_Month"] = month

    deliveries.append(d)
    shifts.append(s)

    print(
        f"Loaded {month}: "
        f"{len(d)} deliveries, {len(s)} shifts"
    )

d = pd.concat(deliveries, ignore_index=True)
s = pd.concat(shifts, ignore_index=True)

day_off = pd.read_csv(
    BASE / "database" / "manual_day_off_confirmations.csv"
)

d["Delivery_Date"] = pd.to_datetime(
    d["Delivery_Date"], errors="raise"
).dt.strftime("%Y-%m-%d")

s["Shift_Date"] = pd.to_datetime(
    s["Shift_Date"], errors="raise"
).dt.strftime("%Y-%m-%d")

# VALIDATE CORE DATA

assert d["Order_ID"].notna().all()
assert d["Order_ID"].is_unique

assert s["Shift_ID"].notna().all()
assert s["Shift_ID"].is_unique

required = [
    "Delivery_Date",
    "Distance_km",
    "Start_Time",
    "End_Time",
    "Duration_Minutes"
]

assert d[required].notna().all().all()
assert d["Distance_km"].gt(0).all()
assert d["Duration_Minutes"].ge(0).all()

assert d["Delivery_Date"].str[:7].eq(
    d["Dataset_Month"]
).all()

assert s["Shift_Date"].str[:7].eq(
    s["Dataset_Month"]
).all()

assert not set(day_off["Shift_Date"]).intersection(
    s["Shift_Date"]
)

assert not set(day_off["Shift_Date"]).intersection(
    d["Delivery_Date"]
)

def minute(value):

    h, m = map(int, str(value).split(":")[:2])

    assert 0 <= h < 24
    assert 0 <= m < 60

    return h * 60 + m

# BUILD SHIFT INDEX

shift_map = {}

for date, group in s.groupby("Shift_Date"):

    intervals = []

    for _, row in group.iterrows():

        start = minute(row["Start_Time"])
        end = minute(row["End_Time"])

        assert end > start
        assert end - start == row["Working_Minutes"]

        intervals.append(
            (start, end, row["Shift_ID"])
        )

    intervals.sort()

    for i in range(1, len(intervals)):
        assert intervals[i][0] >= intervals[i-1][1]

    shift_map[date] = intervals

# PRESERVE PREVIOUS QUALITY INFORMATION

d["Previous_Data_Quality"] = d["Data_Quality"]
d["Previous_Issues"] = d["Issues"]

if "ID_Review_Required" not in d.columns:
    d["ID_Review_Required"] = False

d["ID_Review_Required"] = (
    d["ID_Review_Required"]
    .fillna(False)
    .astype(str)
    .str.lower()
    .isin(["true", "1", "yes"])
)

d["Shift_ID"] = pd.Series(
    pd.NA, index=d.index, dtype="object"
)

d["Shift_Alignment"] = ""
d["Quality_Flag"] = ""
d["Data_Quality"] = ""
d["Issues"] = ""

d["Include_Count_KPI"] = True
d["Include_Distance_KPI"] = True
d["Include_Duration_KPI"] = False
d["Include_Speed_KPI"] = False
d["Recorded_Duration_Speed_kmh"] = float("nan")

# FINAL QUALITY CLASSIFICATION

for idx, row in d.iterrows():

    start = minute(row["Start_Time"])
    end = minute(row["End_Time"])
    duration = row["Duration_Minutes"]

    assert end >= start
    assert end - start == duration

    intervals = shift_map.get(
        row["Delivery_Date"], []
    )

    flags = []
    issues = []

    full = [
        sid for a, b, sid in intervals
        if a <= start <= end <= b
    ]

    started = [
        sid for a, b, sid in intervals
        if a <= start < b
    ]

    if len(full) == 1:

        d.at[idx, "Shift_ID"] = full[0]
        alignment = "Within_Shift"

    elif len(full) > 1:

        alignment = "Ambiguous_Shift"
        issues.append("Shift_Assignment_Review")

    elif len(started) == 1:

        d.at[idx, "Shift_ID"] = started[0]
        alignment = "Ends_After_Shift"

        flags.append("Completed_After_Shift")

    else:

        alignment = "Unmatched_Shift"
        issues.append("Shift_Assignment_Review")

    d.at[idx, "Shift_Alignment"] = alignment

    if duration == 0:

        flags.append("Late_Pickup_Confirmation")

    else:

        d.at[idx, "Include_Duration_KPI"] = True
        d.at[idx, "Include_Speed_KPI"] = True

        d.at[idx, "Recorded_Duration_Speed_kmh"] = round(
            row["Distance_km"] * 60 / duration, 2
        )

    if row["ID_Review_Required"]:

        issues.append("ID_Confidence_Review")

    for col in [
        "Date_Quality",
        "Distance_Quality",
        "Time_Quality"
    ]:

        value = str(row.get(col, "")).lower()

        if any(
            x in value for x in [
                "conflict", "missing", "invalid"
            ]
        ):

            issues.append(col + "_Review")

    d.at[idx, "Quality_Flag"] = "; ".join(flags)
    d.at[idx, "Issues"] = "; ".join(issues)

    d.at[idx, "Data_Quality"] = (
        "Review" if issues else "Valid"
    )

# BUILD MONTHLY ANALYTICS

monthly = []

for month, group in d.groupby("Dataset_Month"):

    ms = s.loc[s["Dataset_Month"].eq(month)]

    ref = reference.loc[
        reference["Month"].eq(month)
    ]

    assert len(ref) == 1

    ref = ref.iloc[0]

    orders = len(group)
    distance = round(group["Distance_km"].sum(), 2)

    working_minutes = int(ms["Working_Minutes"].sum())
    working_hours = working_minutes / 60

    reference_orders = int(ref["Reference_Orders"])
    reference_distance = float(ref["Reference_Distance_km"])

    order_delta = orders - reference_orders
    km_delta = round(distance - reference_distance, 2)

    km_error = abs(km_delta) / reference_distance * 100

    eligible = group.loc[
        group["Include_Duration_KPI"]
    ]

    monthly.append({

        "Month": month,
        "Orders": orders,
        "Distance_km": distance,

        "Shifts": len(ms),
        "Working_Days": ms["Shift_Date"].nunique(),
        "Working_Minutes": working_minutes,
        "Working_Hours": round(working_hours, 4),

        "Tips_CHF": ref["Reference_Tips_CHF"],

        "Orders_Per_Hour": round(
            orders / working_hours, 4
        ),

        "Distance_Per_Hour": round(
            distance / working_hours, 4
        ),

        "Average_Delivery_Distance_km": round(
            distance / orders, 4
        ),

        "Average_Recorded_Duration_Minutes": round(
            eligible["Duration_Minutes"].mean(), 4
        ),

        "Duration_KPI_Orders": len(eligible),

        "Zero_Duration_Orders": int(
            group["Duration_Minutes"].eq(0).sum()
        ),

        "ID_Review_Orders": int(
            group["ID_Review_Required"].sum()
        ),

        "Reference_Orders": reference_orders,
        "Reference_Distance_km": reference_distance,

        "Order_Delta": order_delta,
        "Distance_Delta_km": km_delta,
        "Distance_Error_Percent": round(km_error, 4),

        "Reconciliation_Status": (
            "PASS"
            if order_delta == 0 and km_error <= 0.1
            else "REVIEW"
        )
    })

m = pd.DataFrame(monthly)

# VALIDATE FINAL DATASET

assert len(d) > 0 and len(s) > 0
assert d["Include_Duration_KPI"].sum() == d["Duration_Minutes"].gt(0).sum()
assert d["Shift_Alignment"].isin(["Within_Shift", "Ends_After_Shift"]).all()

assert d["Shift_ID"].notna().all()

assert d["Shift_ID"].isin(s["Shift_ID"]).all()

assert m["Orders"].sum() == len(d)
assert m["Working_Minutes"].sum() == s["Working_Minutes"].sum()

# EXPORT ANALYTICS TABLES

# Use allowlists so raw OCR, addresses and original
# source filenames are not exported.

delivery_columns = [
    "Order_ID",
    "Delivery_Date",
    "Dataset_Month",
    "Shift_ID",
    "Distance_km",
    "Start_Time",
    "End_Time",
    "Duration_Minutes",
    "Date_Quality",
    "Distance_Quality",
    "Time_Quality",
    "Shift_Alignment",
    "ID_Review_Required",
    "Quality_Flag",
    "Data_Quality",
    "Issues",
    "Include_Count_KPI",
    "Include_Distance_KPI",
    "Include_Duration_KPI",
    "Include_Speed_KPI",
    "Recorded_Duration_Speed_kmh"
]

shift_columns = [
    "Shift_ID",
    "Shift_Date",
    "Dataset_Month",
    "Start_Time",
    "End_Time",
    "Working_Minutes",
    "Working_Hours",
    "Data_Quality"
]

tables = {
    "fact_deliveries.csv": d[delivery_columns],
    "fact_shifts.csv": s[shift_columns],
    "monthly_performance.csv": m,
    "monthly_reference.csv": reference,
    "verified_days_off.csv": day_off
}

for filename, table in tables.items():

    path = FINAL / filename

    table.to_csv(
        path,
        index=False,
        encoding="utf-8-sig"
    )

    print(f"Saved: {filename} ({len(table)} rows)")

print("\n--- FINAL DATA QUALITY REPORT ---")

print("Deliveries:", len(d))
print("Unique order IDs:", d["Order_ID"].nunique())
print("Shifts:", len(s))
print("Working days:", s["Shift_Date"].nunique())
print("Distance:", round(d["Distance_km"].sum(), 2))
print("Working minutes:", s["Working_Minutes"].sum())
print("Tips:", round(m["Tips_CHF"].sum(), 2))
print("Valid duration KPI orders:", d["Include_Duration_KPI"].sum())
print("Zero duration operational records:", d["Duration_Minutes"].eq(0).sum())
print("ID confidence reviews:", d["ID_Review_Required"].sum())

print("\n--- SHIFT ALIGNMENT ---")
print(d["Shift_Alignment"].value_counts().to_string())

print("\n--- QUALITY CLASSIFICATION ---")
print(d["Data_Quality"].value_counts().to_string())

print("\n--- MONTHLY PERFORMANCE ---")

print(m[[
    "Month",
    "Orders",
    "Working_Hours",
    "Orders_Per_Hour",
    "Distance_Per_Hour",
    "Average_Recorded_Duration_Minutes",
    "Reconciliation_Status"
]].to_string(index=False))

print("\nAll final validations: PASS")
print("Output directory:", FINAL)
print("Completed successfully.")


