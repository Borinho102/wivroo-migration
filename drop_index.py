#!/usr/bin/env python3
"""
Script pour lister ou supprimer un ou plusieurs index sur une collection MongoDB.

Usage:
    # Lister les index de la collection
    python drop_index.py --collection products [--database wivroo-search] --list

    # Supprimer un index par son nom
    python drop_index.py --collection products --index index_name [--database wivroo-search] [--yes]

    # Supprimer tous les index (sauf _id_)
    python drop_index.py --collection products --drop-all [--database wivroo-search] [--yes]

Connexion: variable d'environnement MONGO_URI ou --mongo-uri.
Replica set: l'URI doit lister plusieurs hôtes ou contenir replicaSet=...
pour que les écritures (suppression d'index) aillent au primary.
"""

import os
import argparse
import time

from pymongo import MongoClient
from pymongo.read_preferences import ReadPreference
from pymongo.errors import (
    ConnectionFailure,
    ServerSelectionTimeoutError,
    OperationFailure,
    NotPrimaryError,
)


def get_mongo_client(connection_string: str, timeout_ms: int = 30000):
    """
    Crée un client MongoDB.
    Pour un replica set, l'URI doit lister plusieurs hôtes ou contenir replicaSet=...
    pour que le driver découvre le primary (écritures = suppression d'index).
    """
    return MongoClient(
        connection_string,
        serverSelectionTimeoutMS=timeout_ms,
        connectTimeoutMS=10000,
        socketTimeoutMS=60000,
        read_preference=ReadPreference.PRIMARY,
    )


def list_indexes(collection):
    """Liste les index de la collection. Retourne une liste de dict avec name, key."""
    indexes = list(collection.list_indexes())
    return [{"name": idx.get("name"), "key": idx.get("key", {})} for idx in indexes]


def drop_index_by_name(collection, index_name: str, max_retries: int = 5) -> bool:
    """
    Supprime un index par son nom.
    Retourne True si supprimé, False si l'index n'existe pas.
    Réessaie en cas de NotPrimaryError (bascule primary dans un replica set).
    """
    if index_name == "_id_":
        print("   ⚠️  L'index _id_ ne peut pas être supprimé.")
        return False
    for attempt in range(max_retries):
        try:
            collection.drop_index(index_name)
            return True
        except NotPrimaryError:
            if attempt < max_retries - 1:
                wait = 2 * (attempt + 1)
                print(f"   ⚠️  Not primary (replica set), nouvel essai dans {wait}s ({attempt + 1}/{max_retries})...")
                time.sleep(wait)
            else:
                raise
        except OperationFailure as e:
            if "index not found" in str(e).lower() or "ns not found" in str(e).lower():
                return False
            raise
    return False


def main():
    parser = argparse.ArgumentParser(
        description="Lister ou supprimer des index sur une collection MongoDB.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "-c", "--collection",
        required=True,
        help="Nom de la collection.",
    )
    parser.add_argument(
        "-d", "--database",
        default=None,
        help="Nom de la base (défaut: MONGO_DB ou wivroo-search).",
    )
    parser.add_argument(
        "-i", "--index",
        default=None,
        help="Nom de l'index à supprimer (ex: name_1, whatsapp_number_1).",
    )
    parser.add_argument(
        "--drop-all",
        action="store_true",
        help="Supprimer tous les index de la collection sauf _id_.",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        dest="list_indexes",
        help="Lister les index de la collection (aucune suppression).",
    )
    parser.add_argument(
        "-y", "--yes",
        action="store_true",
        help="Confirmer la suppression sans demander de confirmation.",
    )
    parser.add_argument(
        "--mongo-uri",
        default=None,
        help="URI MongoDB (défaut: variable d'environnement MONGO_URI).",
    )
    args = parser.parse_args()

    if not args.list_indexes and not args.index and not args.drop_all:
        parser.error("Indiquer --list, --index NAME ou --drop-all.")

    if args.index and args.drop_all:
        parser.error("Utiliser soit --index soit --drop-all, pas les deux.")

    connection_string = args.mongo_uri or os.getenv(
        "MONGO_URI",
        "mongodb://root:24kioWBwHpMd4szqrX07wbMgu1MAExSr@144.126.222.167:32017/wivroo-search?authSource=admin&directConnection=true&readPreference=primaryPreferred",
    )
    database_name = args.database or os.getenv("MONGO_DB", "wivroo-search")
    collection_name = args.collection

    print("\n" + "=" * 60)
    print("   GESTION DES INDEX MONGODB")
    print("=" * 60)
    print(f"   Base      : {database_name}")
    print(f"   Collection: {collection_name}")
    print("=" * 60 + "\n")

    try:
        client = get_mongo_client(connection_string)
        client.admin.command("ping")
    except (ConnectionFailure, ServerSelectionTimeoutError) as e:
        print(f"✗ Échec de connexion à MongoDB: {e}")
        return

    try:
        db = client[database_name]
        collection = db[collection_name]
        indexes = list_indexes(collection)

        if args.list_indexes:
            print("   Index présents:")
            for idx in indexes:
                print(f"      - {idx['name']!r}  key: {idx['key']}")
            print("=" * 60 + "\n")
            return

        if args.index:
            found = any(idx["name"] == args.index for idx in indexes)
            if not found:
                print(f"✗ Index {args.index!r} introuvable. Index existants: {[i['name'] for i in indexes]}")
                return
            if not args.yes:
                confirm = input(f"Supprimer l'index {args.index!r} ? [y/N] ")
                if confirm.strip().lower() != "y":
                    print("Annulé.")
                    return
            if drop_index_by_name(collection, args.index):
                print(f"   ✓ Index {args.index!r} supprimé.")
            else:
                print(f"   ✗ Échec ou index déjà absent: {args.index!r}")
            print("=" * 60 + "\n")
            return

        if args.drop_all:
            to_drop = [idx["name"] for idx in indexes if idx["name"] != "_id_"]
            if not to_drop:
                print("   Aucun index à supprimer (seul _id_ est présent).")
                print("=" * 60 + "\n")
                return
            print(f"   Index à supprimer: {to_drop}")
            if not args.yes:
                confirm = input(f"Supprimer {len(to_drop)} index ? [y/N] ")
                if confirm.strip().lower() != "y":
                    print("Annulé.")
                    return
            for name in to_drop:
                if drop_index_by_name(collection, name):
                    print(f"   ✓ Index {name!r} supprimé.")
                else:
                    print(f"   ⚠️  Index {name!r} non trouvé ou déjà supprimé.")
            print("=" * 60 + "\n")
    except KeyboardInterrupt:
        print("\n\n⚠️  Interrompu par l'utilisateur.")
    except NotPrimaryError as e:
        print(f"✗ Échec: le nœud contacté n'est pas le primary (replica set).")
        print("  Pour les suppressions d'index, utilisez une URI qui liste plusieurs")
        print("  hôtes ou contient ?replicaSet=... pour que le driver cible le primary.")
        print(f"  Détail: {e}")
    except Exception as e:
        print(f"✗ Erreur: {e}")
        raise
    finally:
        client.close()


if __name__ == "__main__":
    main()
