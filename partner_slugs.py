#!/usr/bin/env python3
"""
Remplit le champ **slug** pour les comptes **partenaires** (`user_type = partenaire`).

- Connexion : `MONGO_URI` ou `MONGODB_URI` (ou `--mongo-uri`), base `MONGO_DB` (défaut depuis l’URI ou `wivroo-search`).
- Identifiant dans le slug : **`user_id`** si le document contient un ObjectId (ou string 24 hex) valide dans
  ce champ, sinon **`_id`** du document (comportement aligné sur une éventuelle dénormalisation).
- Texte slugifié : **`shop_name`** (ASCII, minuscules, tirets).
- Format du slug : **`<user_id_hex>-<slug(shop_name)>`** — l’id garantit l’unicité.
- Mode par défaut : ne met à jour que les partenaires **sans** `slug` ou avec `slug` vide.
- `--regenerate-all` : recalcule tous les slugs partenaires.

Exemples :

    export MONGO_URI="mongodb://..."
    python partner_slugs.py --dry-run
    python partner_slugs.py --limit 20
    python partner_slugs.py
    python partner_slugs.py --regenerate-all --yes

À la fin d’un run **sans** `--dry-run`, le script crée (idempotent) l’index
**`partner_slug_unique`** : `{ slug: 1 }` avec **unique** + **sparse**.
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

USERS_COLLECTION = "users"
PARTNER_USER_TYPE = "partenaire"
SLUG_INDEX_NAME = "partner_slug_unique"
MAX_SHOP_SLUG_LEN = 96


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


def slugify_shop_name(name: Any) -> str:
    raw = (name if name is not None else "") or ""
    raw = str(raw).strip()
    if not raw:
        return "boutique"
    s = unicodedata.normalize("NFKD", raw)
    s = "".join(c for c in s if unicodedata.category(c) != "Mn")
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    if not s:
        return "boutique"
    return s[:MAX_SHOP_SLUG_LEN].rstrip("-")


def _to_object_id(value: Any) -> ObjectId | None:
    if value is None:
        return None
    if isinstance(value, ObjectId):
        return value
    if isinstance(value, str):
        s = value.strip()
        if len(s) == 24 and re.match(r"^[0-9a-fA-F]{24}$", s):
            try:
                return ObjectId(s)
            except Exception:
                return None
    return None


def resolve_slug_user_id(doc: dict[str, Any]) -> ObjectId | None:
    """
    Préfère `user_id` du document s’il est un ObjectId valide, sinon `_id`.
    """
    uid = _to_object_id(doc.get("user_id"))
    if uid is not None:
        return uid
    oid = doc.get("_id")
    if isinstance(oid, ObjectId):
        return oid
    return _to_object_id(oid)


def build_partner_slug(user_oid: ObjectId, shop_name: Any) -> str:
    return f"{str(user_oid)}-{slugify_shop_name(shop_name)}"


def parse_object_id(s: str) -> ObjectId:
    s = s.strip()
    if len(s) != 24 or not re.match(r"^[0-9a-fA-F]{24}$", s):
        raise ValueError(f"ObjectId invalide: {s!r}")
    return ObjectId(s)


def ensure_partner_slug_index(coll) -> bool:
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
        description="Génère et enregistre un slug URL pour chaque partenaire MongoDB (users.user_type=partenaire)."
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
        default=USERS_COLLECTION,
        help=f"Collection utilisateurs (défaut: {USERS_COLLECTION}).",
    )
    parser.add_argument(
        "--user-type",
        default=PARTNER_USER_TYPE,
        help=f"Valeur exacte du champ user_type (défaut: {PARTNER_USER_TYPE!r}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Afficher les mises à jour sans les écrire.",
    )
    parser.add_argument(
        "--regenerate-all",
        action="store_true",
        help="Recalculer le slug pour tous les partenaires (sinon seulement si slug absent/vide).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Traiter au plus N partenaires (0 = pas de limite).",
    )
    parser.add_argument(
        "--partner-id",
        default=None,
        help="Un seul ObjectId hex 24 du document user partenaire (_id) (ignore --limit pour ce mode).",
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
    print("   SLUGS PARTENAIRES (MongoDB)")
    print("=" * 60)
    print(f"   Base       : {db_name}")
    print(f"   Collection : {args.collection}")
    print(f"   user_type  : {args.user_type!r}")
    print(f"   Mode       : {'regenerate-all' if args.regenerate_all else 'fill-missing'}")
    print(f"   Dry-run    : {args.dry_run}")
    print(f"   Index slug : {'non (skip)' if args.skip_index else 'oui (après écriture)'}")
    print("=" * 60 + "\n")

    if args.regenerate_all and not args.dry_run and not args.yes:
        confirm = input(
            "⚠️  --regenerate-all va réécrire tous les slugs partenaires. Continuer ? [y/N] "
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

    query: dict[str, Any] = {"user_type": args.user_type}
    if args.partner_id:
        try:
            query["_id"] = parse_object_id(args.partner_id)
        except ValueError as e:
            print(f"✗ {e}", file=sys.stderr)
            return 1

    cursor = coll.find(
        query,
        projection={"user_id": 1, "shop_name": 1, "slug": 1, "user_type": 1},
    ).sort("_id", 1)
    partners = list(cursor)
    if args.limit and not args.partner_id:
        partners = partners[: args.limit]

    if not partners:
        print("Aucun document partenaire à traiter.")
        if not args.dry_run and not args.skip_index:
            if not ensure_partner_slug_index(coll):
                return 1
        elif args.dry_run and not args.skip_index:
            print("(dry-run : index slug non créé)")
        return 0

    updates: list[UpdateOne] = []
    skipped = 0

    for doc in partners:
        oid = doc["_id"]
        slug_uid = resolve_slug_user_id(doc)
        if slug_uid is None:
            print(f"   ⊘ {oid} : impossible de déterminer user_id / _id pour le slug, ignoré.", file=sys.stderr)
            skipped += 1
            continue

        current = doc.get("slug")
        has_slug = isinstance(current, str) and current.strip()

        if not args.regenerate_all and has_slug:
            skipped += 1
            continue

        new_slug = build_partner_slug(slug_uid, doc.get("shop_name"))

        if has_slug and current.strip() == new_slug:
            skipped += 1
            continue

        updates.append(
            UpdateOne(
                {"_id": oid},
                {"$set": {"slug": new_slug}},
            )
        )
        print(f"   {oid}  user_id(slug)={slug_uid}  {current!r} → {new_slug!r}")

    print(
        f"\n→ {len(partners)} partenaire(s) lu(s), {skipped} ignoré(s), {len(updates)} mise(s) à jour."
    )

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
        if not ensure_partner_slug_index(coll):
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
