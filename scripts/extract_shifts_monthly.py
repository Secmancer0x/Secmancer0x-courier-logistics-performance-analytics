from pathlib import Path
from datetime import date, datetime
import argparse
import re
import unicodedata
import calendar
import pandas as pd

# ==========================================
# CONFIGURATION
# ==========================================

BASE = Path(__file__).resolve().parent.parent

parser = argparse.ArgumentParser()
parser.add_argument("month", help="YYYY-MM")
args = parser.parse_args()

MONTH = args.month
TARGET = datetime.strptime(MONTH, "%Y-%m")
YEAR = TARGET.year

OUTPUT = BASE / "output" / MONTH / "shifts"

MONTHS = {
    "janv": 1,
    "fevr": 2,
    "mars": 3,
    "avr": 4,
    "mai": 5,
    "mali": 5,
    "mal": 5,
    "juin": 6,
    "juil": 7,
    "aout": 8,
    "aodt": 8,
    "aoat": 8,
    "aoadt": 8,
    "aot": 8,
    "aott": 8,
    "aoait": 8,
    "aoit": 8,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12
}

WEEKDAYS = {
    "lun": 0,
    "mar": 1,
    "mer": 2,
    "jeu": 3,
    "ven": 4,
    "sam": 5,
    "dim": 6
}

records = []
date_errors = []

# ==========================================
# NORMALIZATION
# ==========================================

def normalize(text):

    text = unicodedata.normalize("NFKD", text)

    return "".join(
        c for c in text
        if not unicodedata.combining(c)
    ).lower().strip()


# ==========================================
# DATE PARSING
# ==========================================

DATE_PATTERN = re.compile(
    r"^(lun|mar|mer|jeu|ven|sam|dim)"
    r"\.?\s*,?\s*"
    r"([a-z]+)\.?\s+"
    r"((?:[0o][0-9osilbz]{2}|[0-9osilbz]{1,2}))\b"
)


def parse_date(line):

    match = DATE_PATTERN.match(
        normalize(line)
    )

    if not match:
        return None

    weekday, month, day = match.groups()

    # Correct OCR month errors

    month = {
        "jjanv": "janv",
        "anv": "janv",
        "ffevr": "fevr"
    }.get(month, month)

    if month not in MONTHS:
        return None

    # Correct OCR day errors

    day = (
        day.replace("o", "0")
        .replace("s", "5")
        .replace("i", "1")
        .replace("l", "1")
        .replace("b", "8")
        .replace("z", "2")
    )

    try:

        value = date(
            YEAR,
            MONTHS[month],
            int(day)
        )

        if value.weekday() != WEEKDAYS[weekday]:
            return None

        return value

    except ValueError:
        return None


def get_minutes(start, end):

    t1 = datetime.strptime(start, "%H:%M")
    t2 = datetime.strptime(end, "%H:%M")

    return int(
        (t2 - t1).total_seconds() / 60
    )


# ==========================================
# EXTRACT SHIFT RECORDS
# ==========================================

for version in ["v1", "v2"]:

    folder = OUTPUT / version

    for file in sorted(folder.glob("*.txt")):

        text = file.read_text(
            encoding="utf-8"
        )

        current = None

        for line in text.splitlines():

            line = line.strip()
            normalized = normalize(line)

            # Ignore weekly headers

            if normalized.startswith("<"):
                continue

            # Detect daily date headers

            if re.match(
                r"^(lun|mar|mer|jeu|ven|sam|dim)\b",
                normalized
            ):

                if current:
                    records.append(current)

                current = None

                detected_date = parse_date(line)

                if detected_date is None:

                    date_errors.append({
                        "Source_File": file.name,
                        "OCR_Version": version,
                        "Date_Raw": line
                    })

                    continue

                current = {
                    "Shift_Date": detected_date,
                    "Expected_Minutes": None,
                    "Workday_Marker": (
                        "jour de travail" in normalized
                    ),
                    "Intervals": [],
                    "Source_File": file.name,
                    "OCR_Version": version
                }

                continue

            if current is None:
                continue

            # Daily duration displayed by app

            if "shift normal" in normalized:

                current["Workday_Marker"] = True

                total_match = re.search(
                    r"shift normal\s*[\)=:\-]*\s*"
                    r"(\d+)\s*h"
                    r"\s*(?:([0-9oil]{1,2})\s*m)?"
                    r"\s*$",
                    normalized
                )

                if total_match:

                    hours = int(
                        total_match.group(1)
                    )

                    minutes = int(
                        (total_match.group(2) or "0").translate(
                            str.maketrans({
                                "o": "0",
                                "i": "1",
                                "l": "1"
                            })
                        )
                    )

                    if minutes < 60:

                        current["Expected_Minutes"] = (
                            hours * 60 + minutes
                        )

            # Individual shift intervals

            time_match = re.search(
                r"(\d{1,2}:\d{2})"
                r"\s*[-â€“â€”]\s*"
                r"(\d{1,2}:\d{2})",
                normalized
            )

            if time_match:

                start, end = time_match.groups()

                try:

                    start = datetime.strptime(
                        start, "%H:%M"
                    ).strftime("%H:%M")

                    end = datetime.strptime(
                        end, "%H:%M"
                    ).strftime("%H:%M")

                    current["Intervals"].append(
                        (start, end)
                    )

                except ValueError:
                    pass

        if current:
            records.append(current)


if not records:
    raise SystemExit("No shift records found.")

raw = pd.DataFrame(records)

# ==========================================
# FILTER SELECTED MONTH
# ==========================================

raw = raw[
    raw["Shift_Date"].apply(
        lambda d: d.strftime("%Y-%m") == MONTH
    )
].copy()

if raw.empty:
    raise SystemExit(
        "No records for selected month."
    )

# ==========================================
# MERGE DUPLICATES
# ==========================================

shifts = []
daily = []
review = []
covered_dates = set()

for shift_date, group in raw.groupby("Shift_Date"):

    covered_dates.add(shift_date)

    issues = []

    expected_values = {
        int(value)
        for value in
        group["Expected_Minutes"].dropna()
    }

    intervals = sorted({
        interval
        for values in group["Intervals"]
        for interval in values
    })

    expected = None

    if len(expected_values) == 1:

        expected = next(iter(expected_values))

    elif len(expected_values) > 1:

        issues.append("Conflicting_Daily_Total")

    calculated = 0
    valid_intervals = []

    for start, end in intervals:

        minutes = get_minutes(start, end)

        if minutes == 0:

            issues.append("Zero_Duration")
            continue

        if minutes < 0:

            issues.append("Overnight_Review")
            continue

        valid_intervals.append(
            (start, end, minutes)
        )

        calculated += minutes

    # Detect overlapping shifts

    previous_end = None

    for start, end, minutes in valid_intervals:

        if previous_end and start < previous_end:

            issues.append("Overlapping_Shifts")

        previous_end = max(
            previous_end or end, end
        )

    workday = bool(
        group["Workday_Marker"].any()
    )

    if workday or intervals:

        if expected is None:

            issues.append("Missing_Daily_Total")

        if not valid_intervals:

            issues.append("Missing_Shift_Times")

        if expected is not None:

            if calculated != expected:

                issues.append("Duration_Mismatch")

    else:

        issues.append("No_Shift_Visible")

    issues = sorted(set(issues))

    quality = (
        "Review" if issues else "Parsed_OK"
    )

    iso = shift_date.isocalendar()

    for start, end, minutes in valid_intervals:

        shift_id = (
            f"SH{shift_date:%Y%m%d}"
            f"_{start.replace(':', '')}"
            f"_{end.replace(':', '')}"
        )

        shifts.append({
            "Shift_ID": shift_id,
            "Shift_Date": shift_date,
            "ISO_Year": iso.year,
            "ISO_Week": iso.week,
            "Weekday": shift_date.strftime("%A"),
            "Start_Time": start,
            "End_Time": end,
            "Working_Minutes": minutes,
            "Working_Hours": round(minutes / 60, 4),
            "Data_Quality": quality,
            "Issues": "; ".join(issues)
        })

    daily_record = {

        "Shift_Date": shift_date,

        "ISO_Year": iso.year,

        "ISO_Week": iso.week,

        "Shift_Count": len(valid_intervals),

        "App_Reported_Minutes": expected,

        "Calculated_Minutes": (
            calculated if intervals else None
        ),

        "Working_Hours": (
            round(calculated / 60, 4)
            if intervals else None
        ),

        "Screenshot_Count": (
            group["Source_File"].nunique()
        ),

        "Data_Quality": quality,

        "Issues": "; ".join(issues)
    }

    daily.append(daily_record)

    if issues and issues != ["No_Shift_Visible"]:

        review.append(daily_record)

# ==========================================
# MISSING CALENDAR DAYS
# ==========================================

days_in_month = calendar.monthrange(
    YEAR, TARGET.month
)[1]

missing_days = []

for day in range(1, days_in_month + 1):

    value = date(
        YEAR, TARGET.month, day
    )

    if value not in covered_dates:

        missing_days.append({
            "Shift_Date": value,
            "Issues": "Missing_Date_Coverage"
        })

# ==========================================
# CREATE DATAFRAMES
# ==========================================

shift_df = pd.DataFrame(shifts)

daily_df = pd.DataFrame(daily)

review_df = pd.DataFrame(
    review,
    columns=daily_df.columns
)

missing_df = pd.DataFrame(
    missing_days,
    columns=["Shift_Date", "Issues"]
)

date_error_df = pd.DataFrame(
    date_errors,
    columns=[
        "Source_File",
        "OCR_Version",
        "Date_Raw"
    ]
)

if shift_df.empty:
    raise SystemExit("No shift intervals found.")

clean_df = shift_df[
    shift_df["Data_Quality"] == "Parsed_OK"
].copy()

# ==========================================
# WEEKLY SUMMARY
# ==========================================

weekly_df = (
    clean_df.groupby(
        ["ISO_Year", "ISO_Week"],
        as_index=False
    )
    .agg(
        Shift_Count=("Shift_ID", "count"),
        Working_Days=("Shift_Date", "nunique"),
        Working_Minutes=("Working_Minutes", "sum")
    )
)

weekly_df["Working_Hours"] = (
    weekly_df["Working_Minutes"] / 60
).round(4)

# ==========================================
# EXPORT EXCEL
# ==========================================

excel_path = OUTPUT / f"shifts_{MONTH}.xlsx"

raw_export = raw.copy()

raw_export["Intervals"] = raw_export[
    "Intervals"
].apply(
    lambda values: "; ".join(
        f"{start}-{end}"
        for start, end in values
    )
)

sheets = {
    "All_Shifts": shift_df,
    "Clean_Shifts": clean_df,
    "Daily_Summary": daily_df,
    "Weekly_Summary": weekly_df,
    "Review_Required": review_df,
    "Missing_Days": missing_df,
    "Date_Errors": date_error_df,
    "Raw_Data": raw_export
}

with pd.ExcelWriter(
    excel_path,
    engine="openpyxl"
) as writer:

    for sheet_name, dataframe in sheets.items():

        dataframe.to_excel(
            writer,
            sheet_name=sheet_name,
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
            ].width = min(width + 4, 60)

# ==========================================
# EXPORT CSV
# ==========================================

shift_df.to_csv(
    OUTPUT / f"shifts_all_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

clean_df.to_csv(
    OUTPUT / f"shifts_clean_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

weekly_df.to_csv(
    OUTPUT / f"shifts_weekly_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

# ==========================================
# FINAL REPORT
# ==========================================

total_minutes = int(
    clean_df["Working_Minutes"].sum()
)

hours, minutes = divmod(
    total_minutes, 60
)

print("\n--- SHIFT PROCESSING REPORT ---")

print(f"Month: {MONTH}")
print(f"Raw daily records: {len(raw)}")
print(f"Unique shifts: {len(shift_df)}")
print(f"Clean shifts: {len(clean_df)}")
print(f"Days requiring review: {len(review_df)}")
print(f"Missing calendar days: {len(missing_df)}")
print(f"Date parsing errors: {len(date_error_df)}")

print(
    f"Validated shift hours: "
    f"{hours}h {minutes}m"
)

print("\n--- WEEKLY SUMMARY ---")
print(weekly_df.to_string(index=False))

print("\n--- REVIEW REQUIRED ---")
print(review_df.to_string(index=False))

print("\n--- MISSING DAYS ---")
print(missing_df.to_string(index=False))

print("\n--- DATE ERRORS ---")
print(date_error_df.to_string(index=False))

print(f"\nExcel saved: {excel_path}")
print("Completed successfully.")
