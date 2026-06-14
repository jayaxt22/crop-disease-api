"""
dataset.py  –  Scan an images-in-folders dataset and import metadata to MySQL.

Expected folder structure (PlantVillage-style):
  dataset/
    train/
      Wheat___Yellow_Rust/
        img001.jpg
        img002.jpg
      Wheat___Healthy/
        img003.jpg
    val/
      ...
    test/
      ...

If there is no train/val/test split, put everything in one root folder and
pass split="train" to import_dataset().
"""

import os
import re
from pathlib import Path
from database import db_cursor

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff"}


def _parse_label(folder_name: str) -> tuple[str, str, bool]:
    """
    Parse a folder name like  'Tomato___Early_Blight'  or  'Tomato___healthy'
    into  (crop_name, disease_label, is_healthy).
    Falls back gracefully if no '___' separator found.
    """
    folder_name = folder_name.strip()
    if "___" in folder_name:
        crop, disease = folder_name.split("___", 1)
    else:
        crop    = folder_name
        disease = folder_name

    crop    = crop.replace("_", " ").strip()
    disease = disease.replace("_", " ").strip()
    healthy = "healthy" in disease.lower()
    return crop, disease, healthy


def scan_dataset_folder(root: str) -> list[dict]:
    """
    Walk a dataset root and return a list of image metadata dicts.
    Handles both split-level (train/val/test) and flat layouts.
    """
    root_path = Path(root)
    records   = []

    SPLIT_NAMES = {"train", "val", "test", "valid", "validation"}

    for entry in root_path.rglob("*"):
        if entry.suffix.lower() not in IMAGE_EXTENSIONS:
            continue

        parts = entry.relative_to(root_path).parts  # e.g. ('train','Wheat___Rust','img.jpg')

        if len(parts) >= 3 and parts[0].lower() in SPLIT_NAMES:
            split        = parts[0].lower()
            label_folder = parts[1]
        elif len(parts) >= 2:
            split        = "train"
            label_folder = parts[0]
        else:
            continue  # file sitting directly in root — skip

        crop, disease, is_healthy = _parse_label(label_folder)

        records.append({
            "file_path"    : str(entry.relative_to(root_path)),
            "crop_name"    : crop,
            "disease_label": disease,
            "is_healthy"   : is_healthy,
            "split"        : split,
            "source"       : root_path.name,
        })

    return records


def import_dataset(root: str, batch_size: int = 500) -> dict:
    """
    Scan the dataset folder and bulk-insert metadata into dataset_images.
    Skips file paths that are already present in the DB.
    Returns a summary dict.
    """
    records = scan_dataset_folder(root)
    if not records:
        return {"scanned": 0, "inserted": 0, "skipped": 0}

    # fetch already-imported paths
    with db_cursor() as cur:
        cur.execute("SELECT file_path FROM dataset_images")
        existing = {row["file_path"] for row in cur.fetchall()}

    new_records = [r for r in records if r["file_path"] not in existing]
    inserted    = 0

    # batch insert
    for i in range(0, len(new_records), batch_size):
        batch = new_records[i : i + batch_size]
        rows  = [
            (r["file_path"], r["crop_name"], r["disease_label"],
             int(r["is_healthy"]), r["split"], r["source"])
            for r in batch
        ]
        with db_cursor(commit=True) as cur:
            cur.executemany(
                """INSERT INTO dataset_images
                     (file_path, crop_name, disease_label, is_healthy, split, source)
                   VALUES (%s, %s, %s, %s, %s, %s)""",
                rows
            )
        inserted += len(batch)

    return {
        "scanned" : len(records),
        "inserted": inserted,
        "skipped" : len(records) - inserted,
    }


def get_dataset_stats() -> dict:
    """Return counts grouped by crop and split."""
    with db_cursor() as cur:
        cur.execute(
            """SELECT crop_name, split,
                      COUNT(*) AS total,
                      SUM(is_healthy) AS healthy,
                      SUM(1 - is_healthy) AS diseased
               FROM dataset_images
               GROUP BY crop_name, split
               ORDER BY crop_name, split"""
        )
        rows = cur.fetchall()

    cur2_result = None
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS total FROM dataset_images")
        cur2_result = cur.fetchone()

    return {
        "total_images": cur2_result["total"] if cur2_result else 0,
        "by_crop_split": rows,
    }
