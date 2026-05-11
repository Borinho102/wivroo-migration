#!/usr/bin/env python3
"""
Remplit le champ **slug** pour les documents de la collection **products**.

- Connexion : `MONGO_URI` ou `MONGODB_URI` (ou `--mongo-uri`), base `MONGO_DB` (défaut depuis l’URI ou `wivroo-search`).
- Format du slug : **`<product_id>-<slug(nom)>`** où `product_id` est l’ObjectId hex (24 caractères)
  et `slug(nom)` le nom normalisé (ASCII, minuscules, tirets).
- Mode par défaut : ne met à jour que les produits **sans** `slug` ou avec `slug` vide.
- `--regenerate-all` : recalcule tous les slugs (à utiliser avec prudence si des URLs publiques s’appuient déjà sur l’ancien slug).

Exemples :

    export MONGO_URI="mongodb://..."
    python product_slugs.py --dry-run
    python product_slugs.py --limit 20
    python product_slugs.py
    python product_slugs.py --regenerate-all --yes

À la fin d’un run **sans** `--dry-run`, le script crée (idempotent) l’index
**`product_slug_unique`** : `{ slug: 1 }` avec **unique** + **sparse** (aligné sur `Product.ts`).
Utilise **`--skip-index`** pour ne pas toucher aux index.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

from bson import ObjectId
from pymongo import MongoClient, UpdateOne
from pymongo.errors import (
    BulkWriteError,
    ConnectionFailure,
    OperationFailure,
    ServerSelectionTimeoutError,
)
from pymongo.read_preferences import ReadPreference

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # type: ignore

PRODUCTS_COLLECTION = "products"
SLUG_INDEX_NAME = "product_slug_unique"
MAX_NAME_SLUG_LEN = 96


def get_mongo_client(connection_string: str, timeout_ms: int = 30000) -> MongoClient:
    return MongoClient(
        connection_string,
        serverSelectionTimeoutMS=timeout_ms,
        connectTimeoutMS=10000,
        socketTimeoutMS=120000,
        read_preference=ReadPreference.PRIMARY,
    )


def _migration_dir() -> Path:
    return Path(__file__).resolve().parent


def load_local_env() -> None:
    env_path = _migration_dir() / ".env"
    if not env_path.is_file():
        return
    if load_dotenv:
        load_dotenv(env_path, override=False)
    else:
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k, v = k.strip(), v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v


def slugify_name(name: Any) -> str:
    raw = (name if name is not None else "") or ""
    raw = str(raw).strip()
    if not raw:
        return "product"
    s = unicodedata.normalize("NFKD", raw)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    if not s:
        return "product"
    return s[:MAX_NAME_SLUG_LEN].rstrip("-")


def build_product_slug(oid: ObjectId, name: Any) -> str:
    """`<objectId_hex>-<slug(name)>` — l’id garantit l’unicité."""
    return f"{str(oid)}-{slugify_name(name)}"


def parse_object_id(s: str) -> ObjectId:
    s = s.strip()
    if len(s) != 24 or not re.match(r"^[0-9a-fA-F]{24}$", s):
        raise ValueError(f"ObjectId invalide: {s!r}")
    return ObjectId(s)


def ensure_product_slug_index(coll) -> bool:
    """
    Index unique sparse sur `slug` (même nom / options que Mongoose côté backend).
    Idempotent si l’index existe déjà avec les mêmes clés.
    """
    try:
        coll.create_index(
            [("slug", 1)],
            unique=True,
            sparse=True,
            name=SLUG_INDEX_NAME,
        )
        print(f"✓ Index « {SLUG_INDEX_NAME} » : slug (unique, sparse)")
        return True
    except OperationFailure as e:
        details = getattr(e, "details", None) or str(e)
        print(
            f"✗ Impossible de créer l’index slug (doublons slug, index conflictuel, ou droits) : {details}",
            file=sys.stderr,
        )
        return False


def main() -> int:
    load_local_env()

    parser = argparse.ArgumentParser(
        description="Génère et enregistre un slug URL pour chaque produit MongoDB."
    )
    parser.add_argument(
        "--mongo-uri",
        default=None,
        help="URI MongoDB (défaut: MONGO_URI ou MONGODB_URI).",
    )
    parser.add_argument(
        "--database",
        "-d",
        default=None,
        help="Nom de la base (défaut: MONGO_DB ou extrait de l’URI).",
    )
    parser.add_argument(
        "--collection",
        "-c",
        default=PRODUCTS_COLLECTION,
        help=f"Collection produits (défaut: {PRODUCTS_COLLECTION}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Afficher les mises à jour sans les écrire.",
    )
    parser.add_argument(
        "--regenerate-all",
        action="store_true",
        help="Recalculer le slug pour tous les produits (sinon seulement si slug absent/vide).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Traiter au plus N produits (0 = pas de limite).",
    )
    parser.add_argument(
        "--product-id",
        default=None,
        help="Un seul ObjectId hex 24 (ignore --limit pour ce mode ciblé).",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        help="Avec --regenerate-all, ne pas demander confirmation.",
    )
    parser.add_argument(
        "--skip-index",
        action="store_true",
        help="Ne pas créer / mettre à jour l’index unique sparse sur slug.",
    )

    args = parser.parse_args()

    uri = (args.mongo_uri or os.getenv("MONGO_URI") or os.getenv("MONGODB_URI") or "").strip()
    if not uri:
        print(
            "✗ Définis MONGO_URI ou MONGODB_URI (ou --mongo-uri).",
            file=sys.stderr,
        )
        return 1

    db_name = (args.database or os.getenv("MONGO_DB") or "").strip()
    if not db_name and "/" in uri.rsplit("@", 1)[-1]:
        path = uri.rsplit("/", 1)[-1]
        path = path.split("?")[0]
        if path:
            db_name = path
    if not db_name:
        db_name = "wivroo-search"

    print("\n" + "=" * 60)
    print("   SLUGS PRODUITS (MongoDB)")
    print("=" * 60)
    print(f"   Base       : {db_name}")
    print(f"   Collection : {args.collection}")
    print(f"   Mode       : {'regenerate-all' if args.regenerate_all else 'fill-missing'}")
    print(f"   Dry-run    : {args.dry_run}")
    print(f"   Index slug : {'non (skip)' if args.skip_index else 'oui (après écriture)'}")
    print("=" * 60 + "\n")

    if args.regenerate_all and not args.dry_run and not args.yes:
        confirm = input(
            "⚠️  --regenerate-all va réécrire tous les slugs. Continuer ? [y/N] "
        )
        if confirm.strip().lower() != "y":
            print("Annulé.")
            return 0

    try:
        client = get_mongo_client(uri)
        client.admin.command("ping")
    except (ConnectionFailure, ServerSelectionTimeoutError) as e:
        print(f"✗ Connexion MongoDB impossible: {e}", file=sys.stderr)
        return 1

    coll = client[db_name][args.collection]

    query: dict[str, Any] = {}
    if args.product_id:
        try:
            query["_id"] = parse_object_id(args.product_id)
        except ValueError as e:
            print(f"✗ {e}", file=sys.stderr)
            return 1

    cursor = coll.find(query, projection={"name": 1, "slug": 1}).sort("_id", 1)
    products = list(cursor)
    if args.limit and not args.product_id:
        products = products[: args.limit]

    if not products:
        print("Aucun document à traiter.")
        if not args.dry_run and not args.skip_index:
            if not ensure_product_slug_index(coll):
                return 1
        elif args.dry_run and not args.skip_index:
            print("(dry-run : index slug non créé)")
        return 0

    updates: list[UpdateOne] = []
    skipped = 0

    for doc in products:
        oid = doc["_id"]
        current = doc.get("slug")
        has_slug = isinstance(current, str) and current.strip()

        if not args.regenerate_all and has_slug:
            skipped += 1
            continue

        new_slug = build_product_slug(oid, doc.get("name"))

        if has_slug and current.strip() == new_slug:
            skipped += 1
            continue

        updates.append(
            UpdateOne(
                {"_id": oid},
                {"$set": {"slug": new_slug}},
            )
        )
        print(f"   {oid}  {current!r} → {new_slug!r}")

    print(f"\n→ {len(products)} document(s) lu(s), {skipped} ignoré(s), {len(updates)} mise(s) à jour.")

    if args.dry_run:
        print("Dry-run : aucune écriture.")
        if not args.skip_index:
            print("(dry-run : index slug non créé — enlever --dry-run pour créer l’index)")
        return 0

    if updates:
        try:
            result = coll.bulk_write(updates, ordered=False)
            print(
                f"✓ bulk_write : matched={result.matched_count}, modified={result.modified_count}"
            )
        except BulkWriteError as e:
            print(f"✗ Erreur bulk_write: {e.details}", file=sys.stderr)
            return 1

    if not args.skip_index:
        if not ensure_product_slug_index(coll):
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
