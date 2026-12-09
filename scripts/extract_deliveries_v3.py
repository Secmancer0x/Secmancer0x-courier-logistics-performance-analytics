from pathlib import Path
from datetime import datetime
from statistics import median
import argparse
import hashlib
import hmac
import re
import unicodedata
import pandas as pd

# ==========================================
# CONFIGURATION
# ==========================================

BASE = Path(__file__).resolve().parent.parent

parser = argparse.ArgumentParser()
parser.add_argument("month")
args = parser.parse_args()

MONTH = args.month
month_date = datetime.strptime(MONTH, "%Y-%m")

DELIVERY_DIR = BASE / "output" / MONTH / "deliveries"
INPUT = DELIVERY_DIR / "v3"

KEY_PATH = BASE / "database" / "order_id.key"

if not KEY_PATH.exists():
    raise SystemExit("Existing order ID key not found.")

KEY = KEY_PATH.read_bytes()

# ==========================================
# PATTERNS
# ==========================================

ID_PATTERN = re.compile(
    r"\bID\s*[:;]?\s*(\d{9})\b",
    re.I
)

ID_LABEL = re.compile(
    r"^\s*ID\b",
    re.I
)

TIME_PATTERN = re.compile(
    r"^\s*((?:[01]\d|2[0-3]):[0-5]\d)\b"
)

DISTANCE_PATTERN = re.compile(
    r"(?<!\w)([0-9OoIi.,]+)\s*km\b",
    re.I
)

MONTH_NAMES = {
    "janv": 1,
    "fevr": 2,
    "mars": 3,
    "avr": 4,
    "mai": 5,
    "juin": 6,
    "juil": 7,
    "aout": 8,
    "sept": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12
}

# ==========================================
# ORDER ID PSEUDONYMIZATION
# ==========================================

def pseudonym(value):

    digest = hmac.new(
        KEY,
        value.upper().encode("utf-8"),
        hashlib.sha256
    ).hexdigest()

    return "ORD_" + digest[:20]


# ==========================================
# ORDER ID EXTRACTION
# ==========================================

def extract_order_id(header):

    header = header.sort_values("Left")

    texts = header["Text"].fillna("").astype(str).tolist()

    combined = " ".join(texts).upper()

    # Legacy numeric ID or new alphanumeric ID

    pattern = re.compile(
        r"\bID\s*[:;]?\s*"
        r"([0-9]{9}|[A-Z0-9]{6})"
        r"(?![A-Z0-9])"
    )

    def valid_id(value):

        if re.fullmatch(r"[0-9]{9}", value):
            return True

        if re.fullmatch(r"[A-Z0-9]{6}", value):
            return any(c.isalpha() for c in value)

        return False

    match = pattern.search(combined)

    if match:

        value = match.group(1)

        if valid_id(value):
            return pseudonym(value), "Direct_ID"

    # Handle IDs split across OCR lines

    for length in (9, 6):

        split_pattern = re.compile(
            r"\bID\s*[:;]?\s*"
            + r"((?:[A-Z0-9]\s*){"
            + str(length)
            + r"})(?![A-Z0-9])"
        )

        match = split_pattern.search(combined)

        if match:

            value = re.sub(
                r"\s+", "", match.group(1)
            )

            if valid_id(value):
                return pseudonym(value), "Joined_ID"

    # Coordinate-based fallback

    labels = header[
        header["Text"].str.match(ID_LABEL)
    ]

    candidates = set()

    for _, label in labels.iterrows():

        nearby = header[
            header["Left"] >= label["Right"]
        ]

        for _, row in nearby.iterrows():

            value = str(row["Text"]).strip().upper()

            if valid_id(value):
                candidates.add(value)

    if len(candidates) == 1:
        return pseudonym(next(iter(candidates))), "Coordinate_ID"

    if len(candidates) > 1:
        return None, "Conflicting_ID"

    return None, "Missing_ID"


# ==========================================
# DISTANCE NORMALIZATION
# ==========================================

def normalize_distance(value):

    text = str(value).lower()

    text = text.replace(",", ".")
    text = text.replace("o", "0")
    text = text.replace("i", ".")

    if re.fullmatch(r"\d+\.\d", text):

        return float(text), "Decimal"

    if re.fullmatch(r"\.\d", text):

        return float("0" + text), "Inferred_Decimal"

    if re.fullmatch(r"\d{2,3}", text):

        return int(text) / 10, "Inferred_Decimal"

    return None, "Invalid"


# ==========================================
# DATE EXTRACTION
# ==========================================

def parse_date(text):

    text = unicodedata.normalize(
        "NFKD", str(text).lower()
    )

    text = "".join(
        c for c in text
        if not unicodedata.combining(c)
    ).strip()

    weekdays = {
        "lun": 0,
        "mar": 1,
        "mer": 2,
        "jeu": 3,
        "ven": 4,
        "sam": 5,
        "dim": 6
    }

    months = {
        "janv": 1,
        "janvier": 1,
        "fevr": 2,
        "fevrier": 2,
        "mars": 3,
        "avr": 4,
        "avril": 4,
        "mai": 5,
        "juin": 6,
        "juil": 7,
        "juillet": 7,
        "aout": 8,
        "aodt": 8,
        "aoat": 8,
        "aoadt": 8,
        "aot": 8,
        "aott": 8,
        "aoait": 8,
        "aoit": 8,
        "sept": 9,
        "septembre": 9,
        "oct": 10,
        "octobre": 10,
        "nov": 11,
        "novembre": 11,
        "dec": 12,
        "decembre": 12
    }

    pattern = (
        r"^(lun|mar|mer|jeu|ven|sam|dim)"
        r"\s*[.,]?\s*,?\s*"
        r"([a-z]+)\.?\s+"
        r"((?:[0o][0-9oilsbz]{2}|[0-9oilsbz]{1,2}))\s*$"
    )

    match = re.fullmatch(pattern, text)

    if not match:
        return None

    weekday, month_name, raw_day = match.groups()

    month_number = months.get(month_name)

    if month_number is None:
        return None

    translation = str.maketrans({
        "o": "0",
        "i": "1",
        "l": "1",
        "s": "5",
        "b": "8",
        "z": "2"
    })

    corrected_day = raw_day.translate(translation)

    if not corrected_day.isdigit():
        return None

    try:

        value = datetime(
            month_date.year,
            month_number,
            int(corrected_day)
        )

    except ValueError:
        return None

    if value.weekday() != weekdays[weekday]:
        return None

    return value.strftime("%Y-%m-%d")

# ==========================================
# PROCESS OCR FILE
# ==========================================

def extract_file(path):

    lines = pd.read_csv(path)

    required_columns = {
        "Text",
        "Left",
        "Top",
        "Right",
        "Bottom"
    }

    if not required_columns.issubset(lines.columns):

        raise ValueError(
            f"Missing columns in {path.name}"
        )

    lines = lines.sort_values(
        ["Top", "Left"]
    ).reset_index(drop=True)

    lines["Text"] = (
        lines["Text"]
        .fillna("")
        .astype(str)
    )

    lines["Center_Y"] = (
        lines["Top"] + lines["Bottom"]
    ) / 2

    # ======================================
    # DETECT ORDER BLOCKS
    # ======================================

    anchors = lines[
        lines["Text"].str.match(ID_LABEL)
    ].copy()

    if anchors.empty:
        return []

    positions = anchors["Center_Y"].tolist()

    gaps = [
        b - a
        for a, b in zip(
            positions,
            positions[1:]
        )
        if b > a
    ]

    typical_gap = (
        median(gaps)
        if gaps else None
    )

    # ======================================
    # DETECT DATE HEADERS
    # ======================================

    date_headers = []

    for _, row in lines.iterrows():

        date = parse_date(row["Text"])

        if date:

            date_headers.append(
                (row["Center_Y"], date)
            )

    records = []

    # ======================================
    # EXTRACT INDIVIDUAL ORDER BLOCKS
    # ======================================

    for i, (_, anchor) in enumerate(
        anchors.iterrows()
    ):

        y = anchor["Center_Y"]

        height = (
            anchor["Bottom"] - anchor["Top"]
        )

        tolerance = max(
            height * 0.6,
            10
        )

        upper = y - tolerance

        if i + 1 < len(positions):

            lower = (
                positions[i + 1] - tolerance
            )

        elif typical_gap:

            lower = y + typical_gap

        else:

            lower = float("inf")

        # A new date header ends the block

        following_headers = [
            position
            for position, _ in date_headers
            if y < position < lower
        ]

        if following_headers:

            lower = min(following_headers)

        block = lines[
            (lines["Center_Y"] >= upper)
            & (lines["Center_Y"] < lower)
        ].copy()

        header = block[
            (block["Center_Y"] - y).abs()
            <= tolerance
        ].sort_values("Left")

        header_text = " ".join(
            header["Text"].tolist()
        )

        # ==================================
        # ORDER ID
        # ==================================

        order_id, id_quality = (
            extract_order_id(header)
        )

        # ==================================
        # DISTANCE
        # ==================================

        distances = []

        for _, row in header.iterrows():

            matches = DISTANCE_PATTERN.findall(
                row["Text"]
            )

            for raw_value in matches:

                value, quality = (
                    normalize_distance(raw_value)
                )

                if value is not None:

                    distances.append(
                        (value, quality)
                    )

        if not distances:

            matches = DISTANCE_PATTERN.findall(
                header_text
            )

            for raw_value in matches:

                value, quality = (
                    normalize_distance(raw_value)
                )

                if value is not None:

                    distances.append(
                        (value, quality)
                    )

        unique_distances = {
            item[0]
            for item in distances
        }

        distance = (
            next(iter(unique_distances))
            if len(unique_distances) == 1
            else None
        )

        distance_quality = "Missing"

        if distance is not None:

            distance_quality = (
                "Decimal"
                if any(
                    quality == "Decimal"
                    for _, quality in distances
                )
                else "Inferred_Decimal"
            )

        elif len(unique_distances) > 1:

            distance_quality = "Conflict"

        # ==================================
        # DELIVERY TIMES
        # ==================================

        times = []

        for _, row in block.iterrows():

            match = TIME_PATTERN.match(
                row["Text"]
            )

            if match:

                times.append(
                    match.group(1)
                )

        start = None
        end = None
        duration = None

        time_quality = "Missing"

        if len(times) == 2:

            start, end = times

            start_dt = datetime.strptime(
                start, "%H:%M"
            )

            end_dt = datetime.strptime(
                end, "%H:%M"
            )

            minutes = (
                end_dt - start_dt
            ).total_seconds() / 60

            if minutes > 0:

                duration = int(minutes)
                time_quality = "Parsed"

            elif minutes == 0:

                duration = 0
                time_quality = "Zero_Duration"

            else:

                time_quality = "Negative_Duration"

        elif len(times) > 2:

            time_quality = "Multiple_Time_Values"

        elif len(times) == 1:

            time_quality = "Incomplete_Time"

        # ==================================
        # DELIVERY DATE
        # ==================================

        date = None

        previous_headers = [
            value
            for position, value in date_headers
            if position < y
        ]

        if previous_headers:

            date = previous_headers[-1]

        date_quality = (
            "Header_Date"
            if date is not None
            else "Missing"
        )

        # ==================================
        # STORE ORDER BLOCK
        # ==================================

        records.append({
            "Order_ID": order_id,
            "ID_Quality": id_quality,
            "Delivery_Date": date,
            "Date_Quality": date_quality,
            "Distance_km": distance,
            "Distance_Quality": distance_quality,
            "Start_Time": start,
            "End_Time": end,
            "Duration_Minutes": duration,
            "Time_Quality": time_quality,
            "Time_Count": len(times),
            "Block_Y": round(y, 2),
            "Source_File": path.name,
            "OCR_Version": path.name.split("_")[-2]
        })

    return records


# ==========================================
# PROCESS ALL V3 OUTPUTS
# ==========================================

records = []

files = sorted(
    INPUT.glob("*_lines.csv")
)

if not files:

    raise SystemExit(
        "No V3 files found."
    )

for path in files:

    records.extend(
        extract_file(path)
    )

data = pd.DataFrame(records)

if data.empty:

    raise SystemExit(
        "No delivery blocks found."
    )

# ==========================================
# QUALITY STATISTICS
# ==========================================

data["Has_ID"] = (
    data["Order_ID"].notna()
)

data["Has_Date"] = (
    data["Delivery_Date"].notna()
)

data["Has_Distance"] = (
    data["Distance_km"].notna()
)

data["Has_Times"] = (
    data["Start_Time"].notna()
    & data["End_Time"].notna()
)

data["Complete_Block"] = (
    data["Has_ID"]
    & data["Has_Date"]
    & data["Has_Distance"]
    & data["Has_Times"]
)

summary = data.groupby(
    "OCR_Version"
).agg(
    Blocks=("Source_File", "count"),
    Valid_IDs=("Has_ID", "sum"),
    Dates=("Has_Date", "sum"),
    Distances=("Has_Distance", "sum"),
    Times=("Has_Times", "sum"),
    Complete_Blocks=("Complete_Block", "sum")
)

id_quality_summary = pd.crosstab(
    data["OCR_Version"],
    data["ID_Quality"]
)

# ==========================================
# COMPARE WITH EXISTING V1/V2 DATASET
# ==========================================

old_path = DELIVERY_DIR / f"deliveries_all_{MONTH}.csv"

legacy_available = old_path.exists()

if legacy_available:
    old = pd.read_csv(old_path)
else:
    old = pd.DataFrame(columns=["Order_ID"])
    print("Legacy V1/V2 dataset not available. Running standalone.")

old_ids = set(
    old["Order_ID"].dropna()
)

new_ids = set(
    data["Order_ID"].dropna()
)

matching_ids = old_ids & new_ids

new_only_ids = new_ids - old_ids if legacy_available else set()

missing_ids = old_ids - new_ids

id_comparison = pd.DataFrame([
    {
        "Metric": "Existing unique IDs",
        "Count": len(old_ids)
    },
    {
        "Metric": "V3 unique IDs",
        "Count": len(new_ids)
    },
    {
        "Metric": "Matching IDs",
        "Count": len(matching_ids)
    },
    {
        "Metric": "New V3 IDs",
        "Count": len(new_only_ids)
    },
    {
        "Metric": "Missing V3 IDs",
        "Count": len(missing_ids)
    }
])

new_only = data[
    data["Order_ID"].isin(new_only_ids)
].copy()

missing = old[
    old["Order_ID"].isin(missing_ids)
].copy()

# ==========================================
# EXPORT CSV
# ==========================================

csv_path = (
    DELIVERY_DIR /
    f"deliveries_v3_raw_{MONTH}.csv"
)

data.to_csv(
    csv_path,
    index=False,
    encoding="utf-8-sig"
)

# ==========================================
# EXPORT EXCEL
# ==========================================

excel_path = (
    DELIVERY_DIR /
    f"deliveries_v3_analysis_{MONTH}.xlsx"
)

with pd.ExcelWriter(
    excel_path,
    engine="openpyxl"
) as writer:

    summary.to_excel(
        writer,
        sheet_name="OCR_Comparison"
    )

    id_quality_summary.to_excel(
        writer,
        sheet_name="ID_Quality"
    )

    id_comparison.to_excel(
        writer,
        sheet_name="ID_Comparison",
        index=False
    )

    data.to_excel(
        writer,
        sheet_name="Raw_Blocks",
        index=False
    )

    data.loc[
        ~data["Complete_Block"]
    ].to_excel(
        writer,
        sheet_name="Incomplete_Blocks",
        index=False
    )

    new_only.to_excel(
        writer,
        sheet_name="New_V3_IDs",
        index=False
    )

    missing.to_excel(
        writer,
        sheet_name="Missing_V3_IDs",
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
            ].width = min(width + 4, 65)

# ==========================================
# FINAL REPORT
# ==========================================

print("\n--- V3 EXTRACTION REPORT ---")

print(f"Input files: {len(files)}")
print(f"Raw delivery blocks: {len(data)}")

print("\n--- OCR COMPARISON ---")

print(summary.to_string())

print("\n--- ID QUALITY ---")

print(id_quality_summary.to_string())

print("\n--- ID COMPARISON ---" if legacy_available else "\n--- STANDALONE MODE: NO LEGACY COMPARISON ---")

print(f"Existing unique IDs: {len(old_ids)}")
print(f"V3 unique IDs: {len(new_ids)}")
print(f"Matching IDs: {len(matching_ids)}")
print(f"New V3 IDs: {len(new_only_ids)}")
print(f"Missing V3 IDs: {len(missing_ids)}")

print("\n--- TIME QUALITY ---")

print(
    pd.crosstab(
        data["OCR_Version"],
        data["Time_Quality"]
    ).to_string()
)

print("\n--- DISTANCE QUALITY ---")

print(
    pd.crosstab(
        data["OCR_Version"],
        data["Distance_Quality"]
    ).to_string()
)

print(f"\nCSV saved: {csv_path}")
print(f"Excel saved: {excel_path}")

print("Completed successfully.")
