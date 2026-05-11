#!/usr/bin/env python3
"""
À partir de assets.json (tableau product_images.errors), pour chaque image_url :
- extraire le chemin après "store/" dans l'URL
- chercher le fichier image dans bucket/ (structure plate, nom de fichier)
- copier (ne pas déplacer) vers store/<chemin_après_store> en recréant l'arborescence

Usage:
    python copy_errors_from_bucket_to_store.py
"""
import json
import os
import shutil
from pathlib import Path
from urllib.parse import urlparse

# Chemins relatifs au répertoire du script
SCRIPT_DIR = Path(__file__).resolve().parent
ASSETS_JSON = SCRIPT_DIR / "assets.json"
BUCKET_DIR = SCRIPT_DIR / "bucket"
STORE_DIR = SCRIPT_DIR / "store"


def extract_path_after_store(image_url: str) -> str | None:
    """
    Extrait le chemin à placer sous store/ à partir de l'URL.
    - Si URL contient /store/ : chemin = tout ce qui suit "store/" (ex: 68d14.../products/.../images/xxx.jpg).
    - Sinon si URL contient /products/images/ : chemin = products/images/<filename> (ancien format sans store).
    """
    if "/store/" in image_url:
        after = image_url.split("/store/", 1)[1]
        return after.strip("/") if after else None
    # Ancien format: .../wivroo-search/products/images/<filename>
    if "/products/images/" in image_url:
        after = image_url.split("/products/images/", 1)[1]
        if after and after.strip("/"):
            return "products/images/" + after.strip("/")
    return None


def main() -> None:
    if not ASSETS_JSON.exists():
        print(f"Fichier introuvable: {ASSETS_JSON}")
        return
    if not BUCKET_DIR.is_dir():
        print(f"Dossier bucket introuvable: {BUCKET_DIR}")
        return

    with open(ASSETS_JSON, "r", encoding="utf-8") as f:
        data = json.load(f)

    errors = data.get("product_images", {}).get("errors", [])
    if not errors:
        print("Aucune entrée dans product_images.errors.")
        return

    # Index des fichiers présents dans bucket (nom de fichier -> chemin absolu)
    bucket_files: dict[str, Path] = {}
    for p in BUCKET_DIR.iterdir():
        if p.is_file() and not p.name.startswith("."):
            bucket_files[p.name] = p

    print(f"Bucket: {len(bucket_files)} fichiers. Erreurs à traiter: {len(errors)}.")

    copied = 0
    skipped_no_path = 0
    skipped_not_in_bucket = 0
    failed = []

    for i, item in enumerate(errors):
        image_url = item.get("image_url")
        if not image_url:
            skipped_no_path += 1
            continue

        path_after_store = extract_path_after_store(image_url)
        if not path_after_store:
            skipped_no_path += 1
            failed.append((image_url, "pas de /store/ dans l'URL"))
            continue

        filename = path_after_store.split("/")[-1]
        source_path = bucket_files.get(filename)
        if not source_path or not source_path.is_file():
            skipped_not_in_bucket += 1
            failed.append((image_url, f"fichier non trouvé dans bucket: {filename}"))
            continue

        dest_full = STORE_DIR / path_after_store
        dest_full.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copy2(source_path, dest_full)
            copied += 1
            if (copied % 50) == 0:
                print(f"  Copié {copied}...")
        except Exception as e:
            failed.append((image_url, str(e)))

    print(f"\nRésumé:")
    print(f"  Copiés:     {copied}")
    print(f"  Ignorés (pas de chemin /store/): {skipped_no_path}")
    print(f"  Non trouvés dans bucket: {skipped_not_in_bucket}")
    print(f"  Échecs:     {len(failed)}")
    if failed:
        log_path = SCRIPT_DIR / "copy_errors_failed.log"
        with open(log_path, "w", encoding="utf-8") as f:
            for url, reason in failed:
                f.write(f"{reason}\t{url}\n")
        print(f"  Détails des échecs écrits dans: {log_path}")


if __name__ == "__main__":
    main()
