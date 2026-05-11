#!/usr/bin/env python3
"""
Script pour vider une collection MongoDB, y compris lorsqu'elle est répartie
sur plusieurs nœuds (cluster shardé) ou en replica set.

Utilise une suppression par lots (_id) pour éviter les timeouts et répartir
la charge sur tous les shards. En replica set, les écritures ciblent le primary
et des retries automatiques sont faits en cas de NotPrimaryError (bascule).

Replica set : l'URI doit lister plusieurs hôtes ou contenir replicaSet=...
pour que le driver découvre le primary (ex: mongodb://h1:27017,h2:27017/?replicaSet=rs0).

Usage:
    python empty_db_collection.py --collection ma_collection [--database ma_db] [--batch-size 1000] [--yes]
    python empty_db_collection.py -c products --dry-run
"""

import os
import argparse
import time

from pymongo import MongoClient
from pymongo.read_preferences import ReadPreference
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError, NotPrimaryError


def get_mongo_client(connection_string: str, timeout_ms: int = 30000):
    """
    Crée un client MongoDB avec timeouts adaptés aux clusters.
    Force la préférence de lecture sur le primary pour éviter les écritures vers un secondaire
    (replica set). Pour un replica set, l'URI doit contenir plusieurs hôtes ou replicaSet=...
    """
    return MongoClient(
        connection_string,
        serverSelectionTimeoutMS=timeout_ms,
        connectTimeoutMS=10000,
        socketTimeoutMS=60000,
        read_preference=ReadPreference.PRIMARY,
    )


def is_sharded(client, database_name: str, collection_name: str) -> bool:
    """Détecte si la collection est shardée."""
    try:
        db = client[database_name]
        col = db[collection_name]
        # Sur un cluster shardé, les collections ont des infos dans config.collections
        config = client.get_database("config")
        coll_info = config.collections.find_one({"_id": f"{database_name}.{collection_name}"})
        return coll_info is not None
    except Exception:
        return False


def _delete_many_with_retry(collection, filter_dict: dict, batch_num: int, max_retries: int = 5):
    """
    Exécute delete_many avec retry en cas de NotPrimaryError (replica set / bascule primary).
    """
    for attempt in range(max_retries):
        try:
            result = collection.delete_many(filter_dict)
            return result.deleted_count
        except NotPrimaryError as e:
            if attempt < max_retries - 1:
                wait = 2 * (attempt + 1)
                print(f"   ⚠️  Not primary (replica set), nouvel essai dans {wait}s ({attempt + 1}/{max_retries})...")
                time.sleep(wait)
            else:
                raise
    return 0


def empty_collection_batched(
    client: MongoClient,
    database_name: str,
    collection_name: str,
    batch_size: int = 1000,
    dry_run: bool = False,
) -> int:
    """
    Vide la collection par lots en s'appuyant sur _id.
    Compatible cluster shardé : chaque delete_many({ _id: { $in: [...] } })
    est routé vers les bons shards.

    Returns:
        Nombre total de documents supprimés.
    """
    db = client[database_name]
    collection = db[collection_name]

    total_deleted = 0
    batch_num = 0

    while True:
        # Récupérer un lot d'_id uniquement (léger en réseau et mémoire)
        cursor = collection.find({}, {"_id": 1}).limit(batch_size)
        ids = [doc["_id"] for doc in cursor]

        if not ids:
            break

        batch_num += 1
        if dry_run:
            total_deleted += len(ids)
            print(f"   [DRY-RUN] Lot {batch_num}: {len(ids)} documents (total simulé: {total_deleted})")
        else:
            deleted = _delete_many_with_retry(
                collection, {"_id": {"$in": ids}}, batch_num
            )
            total_deleted += deleted
            print(f"   Lot {batch_num}: {deleted} documents supprimés (total: {total_deleted})")

    return total_deleted


def empty_collection_one_shot(
    client: MongoClient,
    database_name: str,
    collection_name: str,
    dry_run: bool = False,
) -> int:
    """
    Vide la collection en une seule opération delete_many({}).
    MongoDB répartit automatiquement sur les shards. Peut timeout sur de très grosses collections.
    """
    db = client[database_name]
    collection = db[collection_name]

    if dry_run:
        count = collection.count_documents({})
        print(f"   [DRY-RUN] Un seul delete_many({{}}) supprimerait {count} documents.")
        return count

    return _delete_many_with_retry(collection, {}, 0)


def main():
    parser = argparse.ArgumentParser(
        description="Vider une collection MongoDB (compatible cluster shardé, suppression par lots)."
    )
    parser.add_argument(
        "-c", "--collection",
        required=True,
        help="Nom de la collection à vider",
    )
    parser.add_argument(
        "-d", "--database",
        default=None,
        help="Nom de la base (défaut: variable d'environnement MONGO_DB ou wivroo-search-production)",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=1000,
        help="Nombre de documents par lot pour la suppression (défaut: 1000). Ignoré si --method one-shot.",
    )
    parser.add_argument(
        "--method",
        choices=["batched", "one-shot"],
        default="batched",
        help="batched: suppression par lots (recommandé pour shardé/grosses collections). one-shot: un seul delete_many({}) (peut timeout).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Afficher le nombre de documents qui seraient supprimés sans rien supprimer.",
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

    connection_string = args.mongo_uri or os.getenv(
        "MONGO_URI",
        "mongodb://root:wivroo-mongodb-admin@164.92.67.251:32017/?authSource=admin",
    )
    database_name = args.database or os.getenv("MONGO_DB", "wivroo-search-production")
    collection_name = args.collection

    print("\n" + "=" * 60)
    print("   VIDAGE DE COLLECTION MONGODB (compatible multi-nœuds/shardé)")
    print("=" * 60)
    print(f"   Base      : {database_name}")
    print(f"   Collection: {collection_name}")
    print(f"   Méthode   : {args.method}")
    if args.method == "batched":
        print(f"   Taille lot: {args.batch_size}")
    print(f"   Mode      : {'DRY-RUN (aucune suppression)' if args.dry_run else 'SUPPRESSION RÉELLE'}")
    print("=" * 60 + "\n")

    if not args.dry_run and not args.yes:
        confirm = input(f"Vider la collection '{collection_name}' dans '{database_name}' ? [y/N] ")
        if confirm.strip().lower() != "y":
            print("Annulé.")
            return

    try:
        client = get_mongo_client(connection_string)
        client.admin.command("ping")
    except (ConnectionFailure, ServerSelectionTimeoutError) as e:
        print(f"✗ Échec de connexion à MongoDB: {e}")
        return

    try:
        sharded = is_sharded(client, database_name, collection_name)
        if sharded:
            print("   ℹ️  Collection détectée comme shardée (plusieurs nœuds).\n")
        else:
            print("   ℹ️  Collection non shardée (réplica set ou standalone).\n")

        if args.method == "one-shot":
            total = empty_collection_one_shot(
                client, database_name, collection_name, dry_run=args.dry_run
            )
        else:
            total = empty_collection_batched(
                client,
                database_name,
                collection_name,
                batch_size=args.batch_size,
                
                dry_run=args.dry_run,
            )

        print()
        if args.dry_run:
            print(f"   [DRY-RUN] Aucune modification. Nombre de documents qui seraient supprimés: {total}")
        else:
            print(f"   ✓ Collection vidée. Total documents supprimés: {total}")
        print("=" * 60 + "\n")
    except KeyboardInterrupt:
        print("\n\n⚠️  Interrompu par l'utilisateur. Une partie des documents a pu être supprimée.")
    except Exception as e:
        print(f"✗ Erreur: {e}")
        raise
    finally:
        client.close()


if __name__ == "__main__":
    main()
