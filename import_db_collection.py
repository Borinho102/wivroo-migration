#!/usr/bin/env python3
"""
Script pour importer un fichier JSON exporté dans une base et une collection MongoDB.

Supporte :
- Fichier JSON tableau : [ { "_id": "...", ... }, ... ]
- Fichier JSONL : un objet JSON par ligne (recommandé pour gros volumes)

Gère les _id en string (conversion en ObjectId si format hex 24 caractères).
Import par lots avec retry en cas de NotPrimaryError (replica set).

Usage:
    python import_db_collection.py --file export.json --collection ma_collection [--database ma_db]
    python import_db_collection.py -f data.jsonl -c products -d wivroo-search-production --batch-size 500
    python import_db_collection.py -f backup.json -c users --drop --yes
"""

import os
import json
import argparse
import time

from bson import ObjectId
from pymongo import MongoClient
from pymongo.read_preferences import ReadPreference
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError, NotPrimaryError


def get_mongo_client(
    connection_string: str,
    timeout_ms: int = 30000,
    use_uri_read_preference: bool = False,
):
    """
    Crée un client MongoDB avec timeouts adaptés aux clusters.
    Si use_uri_read_preference=False (défaut), force PRIMARY pour les écritures (replica set).
    Si use_uri_read_preference=True, respecte la readPreference de l'URI (utile avec
    directConnection=true ou primaryPreferred fourni dans l'URI).
    """
    kwargs = dict(
        serverSelectionTimeoutMS=timeout_ms,
        connectTimeoutMS=10000,
        socketTimeoutMS=60000,
    )
    if not use_uri_read_preference:
        kwargs["read_preference"] = ReadPreference.PRIMARY
    return MongoClient(connection_string, **kwargs)


def _convert_id(doc: dict) -> dict:
    """
    Convertit _id string (24 caractères hex) en ObjectId si présent.
    Copie le document pour ne pas modifier l'original.
    """
    out = dict(doc)
    if "_id" in out and isinstance(out["_id"], str):
        s = out["_id"]
        if len(s) == 24 and all(c in "0123456789abcdefABCDEF" for c in s):
            out["_id"] = ObjectId(s)
    return out


def load_documents(filepath: str, jsonl: bool = False):
    """
    Charge les documents depuis un fichier.
    - jsonl=True : une ligne = un objet JSON (JSONL).
    - jsonl=False : fichier = un seul tableau JSON.
    """
    with open(filepath, "r", encoding="utf-8") as f:
        if jsonl:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                yield json.loads(line)
        else:
            data = json.load(f)
            if not isinstance(data, list):
                raise ValueError("Le fichier JSON doit être un tableau de documents.")
            for doc in data:
                yield doc


def _insert_many_with_retry(collection, docs: list, batch_num: int, ordered: bool = False, max_retries: int = 5):
    """
    Insère un lot de documents avec retry en cas de NotPrimaryError.
    ordered=False pour continuer après une erreur sur un document (duplicate key, etc.).
    """
    docs = [_convert_id(d) for d in docs]
    for attempt in range(max_retries):
        try:
            result = collection.insert_many(docs, ordered=ordered)
            return len(result.inserted_ids)
        except NotPrimaryError as e:
            if attempt < max_retries - 1:
                wait = 2 * (attempt + 1)
                print(f"   ⚠️  Not primary (replica set), nouvel essai dans {wait}s ({attempt + 1}/{max_retries})...")
                time.sleep(wait)
            else:
                raise
    return 0


def import_collection(
    client: MongoClient,
    database_name: str,
    collection_name: str,
    filepath: str,
    jsonl: bool = False,
    batch_size: int = 1000,
    drop: bool = False,
    dry_run: bool = False,
) -> int:
    """
    Importe les documents du fichier dans la collection.
    Si drop=True, vide la collection avant l'import.

    Returns:
        Nombre total de documents insérés.
    """
    db = client[database_name]
    collection = db[collection_name]

    if drop and not dry_run:
        collection.drop()
        print("   ✓ Collection vidée (--drop).")

    total_inserted = 0
    batch_num = 0
    batch = []

    for doc in load_documents(filepath, jsonl=jsonl):
        batch.append(doc)
        if len(batch) >= batch_size:
            batch_num += 1
            if dry_run:
                total_inserted += len(batch)
                print(f"   [DRY-RUN] Lot {batch_num}: {len(batch)} documents (total simulé: {total_inserted})")
            else:
                inserted = _insert_many_with_retry(collection, batch, batch_num)
                total_inserted += inserted
                print(f"   Lot {batch_num}: {inserted} documents insérés (total: {total_inserted})")
            batch = []

    if batch:
        batch_num += 1
        if dry_run:
            total_inserted += len(batch)
            print(f"   [DRY-RUN] Lot {batch_num}: {len(batch)} documents (total simulé: {total_inserted})")
        else:
            inserted = _insert_many_with_retry(collection, batch, batch_num)
            total_inserted += inserted
            print(f"   Lot {batch_num}: {inserted} documents insérés (total: {total_inserted})")

    return total_inserted


def main():
    parser = argparse.ArgumentParser(
        description="Importer un fichier JSON (ou JSONL) dans une collection MongoDB."
    )
    parser.add_argument(
        "-f", "--file",
        required=True,
        help="Chemin du fichier JSON ou JSONL à importer",
    )
    parser.add_argument(
        "-c", "--collection",
        required=True,
        help="Nom de la collection cible",
    )
    parser.add_argument(
        "-d", "--database",
        default=None,
        help="Nom de la base (défaut: variable d'environnement MONGO_DB ou wivroo-search-production)",
    )
    parser.add_argument(
        "--jsonl",
        action="store_true",
        help="Fichier au format JSONL (un objet JSON par ligne)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=1000,
        help="Nombre de documents par lot (défaut: 1000)",
    )
    parser.add_argument(
        "--drop",
        action="store_true",
        help="Vider la collection avant l'import",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Simuler l'import sans écrire (affiche les lots)",
    )
    parser.add_argument(
        "-y", "--yes",
        action="store_true",
        help="Ne pas demander de confirmation.",
    )
    parser.add_argument(
        "--mongo-uri",
        default=None,
        help="URI MongoDB (défaut: variable d'environnement MONGO_URI).",
    )
    args = parser.parse_args()

    if not os.path.isfile(args.file):
        print(f"✗ Fichier introuvable: {args.file}")
        return

    connection_string = args.mongo_uri or os.getenv(
        "MONGO_URI",
        "mongodb://root:wivroo-mongodb-admin@164.92.67.251:32017/?authSource=admin",
    )
    database_name = args.database or os.getenv("MONGO_DB", "wivroo-search-production")
    collection_name = args.collection

    print("\n" + "=" * 60)
    print("   IMPORT COLLECTION MONGODB")
    print("=" * 60)
    print(f"   Fichier   : {args.file}")
    print(f"   Base      : {database_name}")
    print(f"   Collection: {collection_name}")
    print(f"   Format    : {'JSONL' if args.jsonl else 'JSON (tableau)'}")
    print(f"   Taille lot: {args.batch_size}")
    if args.drop:
        print("   ⚠️  --drop : la collection sera vidée avant l'import")
    print(f"   Mode      : {'DRY-RUN (aucune écriture)' if args.dry_run else 'IMPORT RÉEL'}")
    print("=" * 60 + "\n")

    if not args.dry_run and not args.yes:
        confirm = input(f"Importer dans '{database_name}.{collection_name}' ? [y/N] ")
        if confirm.strip().lower() != "y":
            print("Annulé.")
            return

    try:
        client = get_mongo_client(
            connection_string,
            use_uri_read_preference=bool(args.mongo_uri),
        )
        client.admin.command("ping")
    except (ConnectionFailure, ServerSelectionTimeoutError) as e:
        print(f"✗ Échec de connexion à MongoDB: {e}")
        return

    try:
        total = import_collection(
            client,
            database_name,
            collection_name,
            args.file,
            jsonl=args.jsonl,
            batch_size=args.batch_size,
            drop=args.drop,
            dry_run=args.dry_run,
        )
        print()
        if args.dry_run:
            print(f"   [DRY-RUN] Aucune modification. Nombre de documents qui seraient insérés: {total}")
        else:
            print(f"   ✓ Import terminé. Total documents insérés: {total}")
        print("=" * 60 + "\n")
    except KeyboardInterrupt:
        print("\n\n⚠️  Interrompu par l'utilisateur. Une partie des documents a pu être importée.")
    except Exception as e:
        print(f"✗ Erreur: {e}")
        raise
    finally:
        client.close()


if __name__ == "__main__":
    main()
