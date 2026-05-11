#!/usr/bin/env python3
"""
Script pour mettre à jour un champ d'un ou plusieurs documents MongoDB.

Réutilise la même architecture de connexion que import_db_collection.py.
Supporte la valeur en ObjectId via --as-object-id.

Mise à jour d'un seul document (par _id):
    python update_db_document.py --collection products --document-id 507f... --field name --value "Nouveau nom"
    python update_db_document.py -c users -i 507f... -f partenaire -v 674abc... --as-object-id

Mise à jour de tous les documents respectant un critère (ex: partenaire=ObjectId):
    python update_db_document.py -c products --where-field partenaire --where-value 69907b5682ad98a7161d179f --where-as-object-id -f partenaire -v 6994687fec306dc2d2093e20 --as-object-id
    python update_db_document.py -c products --where-field partenaire --where-value 69907b56... --where-as-object-id -f partenaire -v 6994687f... --as-object-id --dry-run
"""

import os
import argparse
import re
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
    """Crée un client MongoDB (même logique que import_db_collection)."""
    kwargs = dict(
        serverSelectionTimeoutMS=timeout_ms,
        connectTimeoutMS=10000,
        socketTimeoutMS=60000,
    )
    if not use_uri_read_preference:
        kwargs["read_preference"] = ReadPreference.PRIMARY
    return MongoClient(connection_string, **kwargs)


def parse_document_id(doc_id: str):
    """
    Convertit l'identifiant document en ObjectId si c'est une chaîne hex 24 caractères.
    """
    if not doc_id or not isinstance(doc_id, str):
        return doc_id
    s = doc_id.strip()
    if len(s) == 24 and re.match(r"^[0-9a-fA-F]{24}$", s):
        return ObjectId(s)
    return doc_id


def parse_value(raw_value: str, as_object_id: bool = False):
    """
    Parse la valeur CLI en type Python/MongoDB.
    - as_object_id=True : valeur = 24 caractères hex -> ObjectId
    - Sinon : true/false -> bool, nombre -> int/float, sinon str
    """
    if raw_value is None:
        return None
    s = str(raw_value).strip()

    if as_object_id:
        if len(s) == 24 and re.match(r"^[0-9a-fA-F]{24}$", s):
            return ObjectId(s)
        raise ValueError(f"Pour --as-object-id, la valeur doit être un ObjectId hex 24 caractères: {s!r}")

    if s.lower() == "true":
        return True
    if s.lower() == "false":
        return False
    if s.lower() in ("null", "none"):
        return None

    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


def update_document(
    client: MongoClient,
    database_name: str,
    collection_name: str,
    document_id: str,
    field: str,
    value,
    dry_run: bool = False,
) -> bool:
    """
    Met à jour un champ d'un document par _id.
    field peut être en notation pointée (ex: "partenaire" ou "metadata.count").
    """
    doc_id = parse_document_id(document_id)
    db = client[database_name]
    collection = db[collection_name]

    if not field or not field.strip():
        raise ValueError("Le champ (--field) ne peut pas être vide.")

    field_clean = field.strip()
    if field_clean == "_id" or field_clean.split(".")[0] == "_id":
        raise ValueError(
            "Le champ '_id' est immuable en MongoDB et ne peut pas être modifié par update. "
            "Pour changer l'_id d'un document : insérer un nouveau document avec le nouvel _id puis supprimer l'ancien."
        )

    # $set avec notation pointée pour champs imbriqués
    update_op = {"$set": {field_clean: value}}

    if dry_run:
        doc = collection.find_one({"_id": doc_id})
        if doc is None:
            print(f"   ✗ Aucun document avec _id={document_id!r}")
            return False
        print(f"   [DRY-RUN] Document trouvé. Mise à jour qui serait appliquée: {update_op}")
        return True

    max_retries = 5
    for attempt in range(max_retries):
        try:
            result = collection.update_one({"_id": doc_id}, update_op)
            break
        except NotPrimaryError:
            if attempt < max_retries - 1:
                wait = 2 * (attempt + 1)
                print(f"   ⚠️  Not primary (replica set), nouvel essai dans {wait}s ({attempt + 1}/{max_retries})...")
                time.sleep(wait)
            else:
                raise

    if result.matched_count == 0:
        print(f"   ✗ Aucun document avec _id={document_id!r}")
        return False
    if result.modified_count == 0:
        print(f"   ℹ️  Document trouvé mais aucune modification (valeur identique?).")
        return True
    print(f"   ✓ Document mis à jour (1 document modifié).")
    return True


def update_documents_by_criterion(
    client: MongoClient,
    database_name: str,
    collection_name: str,
    where_field: str,
    where_value,
    field: str,
    value,
    dry_run: bool = False,
) -> bool:
    """
    Met à jour un champ pour tous les documents dont le critère (where_field = where_value) est vérifié.
    Utilise update_many avec retry sur NotPrimaryError.
    """
    db = client[database_name]
    collection = db[collection_name]

    if not field or not field.strip():
        raise ValueError("Le champ (--field) ne peut pas être vide.")
    if not where_field or not where_field.strip():
        raise ValueError("Le champ critère (--where-field) ne peut pas être vide.")

    field_clean = field.strip()
    where_field_clean = where_field.strip()
    if field_clean == "_id" or field_clean.split(".")[0] == "_id":
        raise ValueError(
            "Le champ '_id' est immuable en MongoDB et ne peut pas être modifié par update."
        )

    filter_query = {where_field_clean: where_value}
    update_op = {"$set": {field_clean: value}}

    if dry_run:
        count = collection.count_documents(filter_query)
        print(f"   [DRY-RUN] {count} document(s) correspondent au critère {filter_query!r}")
        print(f"   [DRY-RUN] Mise à jour qui serait appliquée: {update_op}")
        return count > 0

    max_retries = 5
    for attempt in range(max_retries):
        try:
            result = collection.update_many(filter_query, update_op)
            break
        except NotPrimaryError:
            if attempt < max_retries - 1:
                wait = 2 * (attempt + 1)
                print(f"   ⚠️  Not primary (replica set), nouvel essai dans {wait}s ({attempt + 1}/{max_retries})...")
                time.sleep(wait)
            else:
                raise

    matched = result.matched_count
    modified = result.modified_count
    if matched == 0:
        print(f"   ✗ Aucun document ne correspond au critère {where_field_clean}={where_value!r}")
        return False
    print(f"   ✓ {modified} document(s) modifié(s) sur {matched} correspondant(s) au critère.")
    return True


def main():
    parser = argparse.ArgumentParser(
        description="Mettre à jour un champ d'un document (par _id) ou de tous les documents respectant un critère."
    )
    parser.add_argument(
        "-c", "--collection",
        required=True,
        help="Nom de la collection",
    )
    parser.add_argument(
        "-i", "--document-id",
        default=None,
        dest="document_id",
        help="_id du document à modifier (mode 1 document). Incompatible avec --where-field.",
    )
    parser.add_argument(
        "--where-field",
        default=None,
        dest="where_field",
        help="Champ du critère de filtrage (ex: partenaire). À utiliser avec --where-value pour mettre à jour tous les documents correspondants.",
    )
    parser.add_argument(
        "--where-value",
        default=None,
        dest="where_value",
        help="Valeur du critère (ex: ObjectId en hex 24 car.). Avec --where-as-object-id pour une référence ObjectId.",
    )
    parser.add_argument(
        "--where-as-object-id",
        action="store_true",
        dest="where_as_object_id",
        help="Interpréter --where-value comme un ObjectId (24 caractères hex)",
    )
    parser.add_argument(
        "-f", "--field",
        required=True,
        help="Champ à modifier (notation pointée supportée, ex: partenaire ou metadata.count)",
    )
    parser.add_argument(
        "-v", "--value",
        required=True,
        help="Nouvelle valeur (string, nombre, true/false). Pour une référence ObjectId, utiliser --as-object-id",
    )
    parser.add_argument(
        "--as-object-id",
        action="store_true",
        help="Interpréter --value comme un ObjectId (24 caractères hex)",
    )
    parser.add_argument(
        "-d", "--database",
        default=None,
        help="Nom de la base (défaut: MONGO_DB ou wivroo-search)",
    )
    parser.add_argument(
        "--mongo-uri",
        default=None,
        help="URI MongoDB (défaut: variable d'environnement MONGO_URI)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Afficher la mise à jour sans l'appliquer",
    )
    args = parser.parse_args()

    by_criterion = args.where_field is not None and args.where_value is not None
    by_id = args.document_id is not None
    if by_criterion and by_id:
        parser.error("Indiquez soit --document-id (un document), soit --where-field + --where-value (tous les documents correspondants), pas les deux.")
    if not by_criterion and not by_id:
        parser.error("Indiquez soit --document-id, soit --where-field et --where-value.")

    connection_string = args.mongo_uri or os.getenv(
        "MONGO_URI",
        "mongodb://root:24kioWBwHpMd4szqrX07wbMgu1MAExSr@144.126.222.167:32017/wivroo-search?authSource=admin&directConnection=true&readPreference=primaryPreferred",
    )
    database_name = args.database or os.getenv("MONGO_DB", "wivroo-search")
    collection_name = args.collection

    try:
        parsed_value = parse_value(args.value, as_object_id=args.as_object_id)
    except ValueError as e:
        print(f"✗ {e}")
        return

    if by_criterion:
        try:
            parsed_where_value = parse_value(args.where_value, as_object_id=args.where_as_object_id)
        except ValueError as e:
            print(f"✗ where-value: {e}")
            return

    print("\n" + "=" * 60)
    print("   MISE À JOUR DOCUMENT(S) MONGODB")
    print("=" * 60)
    print(f"   Base      : {database_name}")
    print(f"   Collection: {collection_name}")
    if by_criterion:
        print(f"   Critère   : {args.where_field} = {parsed_where_value!r}" + (" (ObjectId)" if args.where_as_object_id else ""))
    else:
        print(f"   Document  : _id = {args.document_id!r}")
    print(f"   Champ     : {args.field}")
    print(f"   Valeur    : {parsed_value!r}" + (" (ObjectId)" if args.as_object_id else ""))
    print(f"   Mode      : {'DRY-RUN (aucune écriture)' if args.dry_run else 'MISE À JOUR RÉELLE'}")
    print("=" * 60 + "\n")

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
        if by_criterion:
            success = update_documents_by_criterion(
                client,
                database_name,
                collection_name,
                args.where_field,
                parsed_where_value,
                args.field,
                parsed_value,
                dry_run=args.dry_run,
            )
        else:
            success = update_document(
                client,
                database_name,
                collection_name,
                args.document_id,
                args.field,
                parsed_value,
                dry_run=args.dry_run,
            )
        print("=" * 60 + "\n")
        if not success and not args.dry_run:
            exit(1)
    except ValueError as e:
        print(f"✗ Erreur: {e}")
        exit(1)
    except Exception as e:
        print(f"✗ Erreur: {e}")
        raise
    finally:
        client.close()


if __name__ == "__main__":
    main()
