from pathlib import Path
from datetime import datetime
from PIL import Image, ImageOps, ImageEnhance
import pytesseract
import argparse

# ==========================================
# CONFIGURATION
# ==========================================

BASE = Path(__file__).resolve().parent.parent

pytesseract.pytesseract.tesseract_cmd = str(
    Path.home()
    / "AppData/Local/Tesseract-OCR/tesseract.exe"
)

EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}

# ==========================================
# COMMAND LINE ARGUMENTS
# ==========================================

parser = argparse.ArgumentParser()

parser.add_argument(
    "month",
    help="Month in YYYY-MM format"
)

parser.add_argument(
    "--type",
    choices=["deliveries", "shifts", "all"],
    default="all"
)

args = parser.parse_args()

MONTH = args.month

try:
    parsed_month = datetime.strptime(MONTH, "%Y-%m")

    if parsed_month.strftime("%Y-%m") != MONTH:
        raise ValueError

except ValueError:
    raise SystemExit("Invalid month. Use YYYY-MM.")

# ==========================================
# INPUT AND OUTPUT DIRECTORIES
# ==========================================

sources = {
    "deliveries": BASE / "screenshots" / MONTH,
    "shifts": BASE / "shift_screenshots" / MONTH
}

output_base = BASE / "output" / MONTH

# ==========================================
# IMAGE PROCESSING
# ==========================================

def preprocess(image):

    image = ImageOps.grayscale(image)

    image = image.resize(
        (image.width * 2, image.height * 2),
        Image.Resampling.LANCZOS
    )

    image = ImageEnhance.Contrast(image).enhance(1.5)

    return image


def process_images(category, input_dir):

    if not input_dir.exists():
        print(f"Folder not found: {input_dir}")
        return 0, 0

    images = sorted(
        p for p in input_dir.iterdir()
        if p.is_file()
        and p.suffix.lower() in EXTENSIONS
    )

    v1_dir = output_base / category / "v1"
    v2_dir = output_base / category / "v2"

    v1_dir.mkdir(parents=True, exist_ok=True)
    v2_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n--- {category.upper()} ---")
    print(f"Month: {MONTH}")
    print(f"Images found: {len(images)}")

    success = 0

    for index, image_path in enumerate(images, 1):

        try:

            with Image.open(image_path) as image:

                # OCR V1 - Original image

                text_v1 = pytesseract.image_to_string(
                    image,
                    lang="eng",
                    config="--psm 6"
                )

                # OCR V2 - Optimized image

                optimized = preprocess(image)

                text_v2 = pytesseract.image_to_string(
                    optimized,
                    lang="eng",
                    config="--psm 6"
                )

            filename = f"{image_path.name}.txt"

            (v1_dir / filename).write_text(
                text_v1,
                encoding="utf-8"
            )

            (v2_dir / filename).write_text(
                text_v2,
                encoding="utf-8"
            )

            success += 1

            print(
                f"[{index}/{len(images)}] "
                f"OK: {image_path.name}"
            )

        except Exception as error:

            print(
                f"[{index}/{len(images)}] "
                f"ERROR: {error}"
            )

    print(f"Completed: {success}/{len(images)}")

    return success, len(images)


# ==========================================
# EXECUTION
# ==========================================

total_success = 0
total_images = 0

start_time = datetime.now()

for category, input_dir in sources.items():

    if args.type != "all" and args.type != category:
        continue

    success, count = process_images(
        category,
        input_dir
    )

    total_success += success
    total_images += count

elapsed = datetime.now() - start_time

# ==========================================
# FINAL REPORT
# ==========================================

print("\n--- MONTHLY OCR REPORT ---")

print(f"Month: {MONTH}")
print(f"Total images: {total_images}")
print(f"Successful: {total_success}")
print(f"Failed: {total_images - total_success}")
print(f"Text files generated: {total_success * 2}")
print(f"Processing time: {elapsed.total_seconds():.2f} sec")
print(f"Output: {output_base}")

print("\nProcessing completed.")
