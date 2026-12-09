from pathlib import Path
import os
from datetime import datetime
import argparse
import time
import pandas as pd
import pytesseract

from PIL import Image, ImageOps, ImageEnhance
from pytesseract import Output

# ==========================================
# CONFIGURATION
# ==========================================

BASE = Path(__file__).resolve().parent.parent

pytesseract.pytesseract.tesseract_cmd = os.getenv("TESSERACT_CMD", "tesseract")

parser = argparse.ArgumentParser()
parser.add_argument("month")
args = parser.parse_args()

MONTH = args.month
datetime.strptime(MONTH, "%Y-%m")

INPUT_DIR = BASE / "screenshots" / MONTH

OUTPUT_DIR = (
    BASE / "output" / MONTH / "deliveries" / "v3"
)

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# ==========================================
# IMAGE PREPROCESSING
# ==========================================

def preprocess(image, variant):

    image = ImageOps.exif_transpose(image)
    image = image.convert("L")

    image = image.resize(
        (image.width * 2, image.height * 2),
        Image.Resampling.LANCZOS
    )

    if variant == "contrast":

        image = ImageEnhance.Contrast(
            image
        ).enhance(1.5)

    elif variant == "autocontrast":

        image = ImageOps.autocontrast(
            image
        )

    return image


# ==========================================
# COORDINATE-BASED OCR
# ==========================================

def extract_words(image, psm):

    result = pytesseract.image_to_data(
        image,
        lang="eng",
        config=f"--oem 3 --psm {psm}",
        output_type=Output.DATAFRAME
    )

    result = result[
        result["level"].eq(5)
    ].copy()

    result = result[
        result["text"].notna()
    ]

    result["text"] = (
        result["text"].astype(str).str.strip()
    )

    result = result[
        result["text"].ne("")
    ].copy()

    result["conf"] = pd.to_numeric(
        result["conf"],
        errors="coerce"
    )

    result["Right"] = (
        result["left"] + result["width"]
    )

    result["Bottom"] = (
        result["top"] + result["height"]
    )

    result["Center_X"] = (
        result["left"] + result["width"] / 2
    )

    result["Center_Y"] = (
        result["top"] + result["height"] / 2
    )

    # Normalize coordinates to image dimensions

    result["X_Normalized"] = (
        result["Center_X"] / image.width
    )

    result["Y_Normalized"] = (
        result["Center_Y"] / image.height
    )

    return result


# ==========================================
# RECONSTRUCT TEXT LINES
# ==========================================

def reconstruct_lines(words):

    rows = []

    group_columns = [
        "block_num",
        "par_num",
        "line_num"
    ]

    for _, group in words.groupby(
        group_columns,
        sort=False
    ):

        group = group.sort_values("left")

        text = " ".join(
            group["text"].astype(str)
        )

        rows.append({
            "Text": text,
            "Left": group["left"].min(),
            "Top": group["top"].min(),
            "Right": group["Right"].max(),
            "Bottom": group["Bottom"].max(),
            "Average_Confidence": round(
                group["conf"].mean(), 2
            ),
            "Minimum_Confidence": round(
                group["conf"].min(), 2
            ),
            "Word_Count": len(group)
        })

    columns = [
        "Text",
        "Left",
        "Top",
        "Right",
        "Bottom",
        "Average_Confidence",
        "Minimum_Confidence",
        "Word_Count"
    ]

    return pd.DataFrame(
        rows,
        columns=columns
    ).sort_values(
        ["Top", "Left"]
    ).reset_index(drop=True)


# ==========================================
# OCR CONFIGURATIONS
# ==========================================

variants = [
    ("V3A", "contrast", 6),
    ("V3B", "autocontrast", 11),
    ("V3C", "contrast", 3)
]

# ==========================================
# FIND SCREENSHOTS
# ==========================================

if not INPUT_DIR.exists():
    raise SystemExit(
        f"Input folder not found: {INPUT_DIR}"
    )

files = sorted([
    path for path in INPUT_DIR.iterdir()
    if path.suffix.lower() in [
        ".jpg", ".jpeg", ".png"
    ]
])

if not files:
    raise SystemExit("No screenshots found.")

print("\n--- OCR V3 ---")
print(f"Month: {MONTH}")
print(f"Screenshots: {len(files)}")
print(f"OCR variants: {len(variants)}")
print(f"Output: {OUTPUT_DIR}\n")

statistics = []
start_time = time.perf_counter()

# ==========================================
# PROCESS SCREENSHOTS
# ==========================================

for index, path in enumerate(files, start=1):

    print(f"[{index}/{len(files)}] {path.name}")

    for version, method, psm in variants:

        started = time.perf_counter()

        try:

            with Image.open(path) as original:
                image = preprocess(
                    original,
                    method
                )

            words = extract_words(
                image,
                psm
            )

            lines = reconstruct_lines(
                words
            )

            words["Source_File"] = path.name
            words["OCR_Version"] = version

            lines["Source_File"] = path.name
            lines["OCR_Version"] = version

            prefix = f"{path.stem}_{version}"

            words.to_csv(
                OUTPUT_DIR / f"{prefix}_words.csv",
                index=False,
                encoding="utf-8-sig"
            )

            lines.to_csv(
                OUTPUT_DIR / f"{prefix}_lines.csv",
                index=False,
                encoding="utf-8-sig"
            )

            text_output = "\n".join(
                lines["Text"].astype(str)
            )

            (
                OUTPUT_DIR / f"{prefix}.txt"
            ).write_text(
                text_output,
                encoding="utf-8"
            )

            confidence = words["conf"].mean()

            elapsed = (
                time.perf_counter() - started
            )

            statistics.append({
                "Source_File": path.name,
                "OCR_Version": version,
                "PSM": psm,
                "Words": len(words),
                "Lines": len(lines),
                "Average_Confidence": round(
                    confidence, 2
                ),
                "Low_Confidence_Words": int(
                    words["conf"].lt(60).sum()
                ),
                "Processing_Seconds": round(
                    elapsed, 2
                ),
                "Status": "Success",
                "Error": ""
            })

            print(
                f"  {version}: "
                f"{len(words)} words, "
                f"confidence={confidence:.2f}, "
                f"{elapsed:.2f}s"
            )

        except Exception as error:

            statistics.append({
                "Source_File": path.name,
                "OCR_Version": version,
                "PSM": psm,
                "Status": "Failed",
                "Error": str(error)
            })

            print(f"  {version}: FAILED")
            print(f"  {error}")

# ==========================================
# QUALITY REPORT
# ==========================================

report = pd.DataFrame(statistics)

report.to_csv(
    OUTPUT_DIR / f"ocr_v3_report_{MONTH}.csv",
    index=False,
    encoding="utf-8-sig"
)

successful = report[
    report["Status"].eq("Success")
]

failed = report[
    report["Status"].eq("Failed")
]

print("\n--- OCR V3 SUMMARY ---")

print(f"Screenshots: {len(files)}")
print(f"Successful OCR runs: {len(successful)}")
print(f"Failed OCR runs: {len(failed)}")

if not successful.empty:

    summary = successful.groupby(
        "OCR_Version"
    ).agg(
        Screenshots=("Source_File", "count"),
        Average_Confidence=(
            "Average_Confidence", "mean"
        ),
        Total_Words=("Words", "sum"),
        Low_Confidence_Words=(
            "Low_Confidence_Words", "sum"
        ),
        Processing_Seconds=(
            "Processing_Seconds", "sum"
        )
    ).round(2)

    print("\n--- VERSION COMPARISON ---")
    print(summary.to_string())

elapsed = time.perf_counter() - start_time

print(f"\nTotal processing time: {elapsed:.2f}s")
print(f"Output directory: {OUTPUT_DIR}")

if not failed.empty:
    raise SystemExit("Completed with OCR errors.")

print("Completed successfully.")
