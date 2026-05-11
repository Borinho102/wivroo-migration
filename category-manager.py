#!/usr/bin/env python3
"""
Category Manager — Export et remplacement des catégories MongoDB.

Menu1: Exporter toutes les catégories de la base MongoDB vers un fichier JSON.
Menu2: Remplacer les catégories par les 8 fusionnées (categories-merge.json).
       Supprime toutes les catégories existantes, insère les 8 fusionnées,
       et met à jour les références dans products et acheteurs.
Menu3: Quitter.

Usage:
    python category-manager.py

Variables d'environnement (optionnel):
    MONGO_URI    — URI de connexion MongoDB (défaut: voir ci-dessous)
    MONGO_DB     — Nom de la base (défaut: wivroo-search)
"""

import os
import json
from datetime import datetime
from pathlib import Path
from bson import ObjectId
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError

# Chemin par défaut du fichier merge (même répertoire que le script)
DEFAULT_MERGE_FILE = Path(__file__).resolve().parent / "categories-merge.json"


# Collections (noms Mongoose par défaut)
CATEGORIES_COLLECTION = "categories"
PRODUCTS_COLLECTION = "products"
USERS_COLLECTION = "users"
ACHETEURS_COLLECTION = "acheteurs"
DEFAULT_DB = os.getenv("MONGO_DB", "wivroo-search")
DEFAULT_URI = os.getenv(
    "MONGO_URI",
    # "mongodb://root:wivroo-mongodb-admin@164.92.67.251:32017/wivroo?authSource=admin"
    "mongodb://root:24kioWBwHpMd4szqrX07wbMgu1MAExSr@144.126.222.167:32017/wivroo-search?authSource=admin&directConnection=true&readPreference=primaryPreferred",
)


def json_serial(obj):
    """Sérialise ObjectId et datetime pour JSON."""
    if isinstance(obj, ObjectId):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError(f"Type non sérialisable: {type(obj)}")


def get_client():
    """Crée et retourne un client MongoDB."""
    return MongoClient(
        DEFAULT_URI,
        serverSelectionTimeoutMS=5000,
        connectTimeoutMS=10000,
    )


def export_categories_to_file(filepath: str) -> bool:
    """
    Exporte toutes les catégories de MongoDB vers un fichier JSON.
    Retourne True en cas de succès, False sinon.
    """
    client = None
    try:
        client = get_client()
        client.admin.command("ping")
        db = client[DEFAULT_DB]
        coll = db[CATEGORIES_COLLECTION]
        cursor = coll.find({})
        docs = list(cursor)
        # Convertir les documents pour JSON (_id et dates)
        out = []
        for d in docs:
            doc = dict(d)
            if "_id" in doc:
                doc["_id"] = str(doc["_id"])
            for k, v in doc.items():
                if isinstance(v, datetime):
                    doc[k] = v.isoformat()
                elif isinstance(v, ObjectId):
                    doc[k] = str(v)
            out.append(doc)
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=2, default=json_serial)
        print(f"✓ {len(out)} catégorie(s) exportée(s) vers: {filepath}")
        return True
    except (ConnectionFailure, ServerSelectionTimeoutError) as e:
        print(f"✗ Erreur de connexion MongoDB: {e}")
        return False
    except Exception as e:
        print(f"✗ Erreur: {e}")
        return False
    finally:
        if client:
            client.close()


def _to_oid(v):
    """Convertit une valeur en ObjectId si possible."""
    if v is None:
        return None
    if isinstance(v, ObjectId):
        return v
    try:
        return ObjectId(str(v))
    except Exception:
        return None


def update_categories_from_merge(merge_filepath: str | Path | None = None) -> bool:
    """
    Remplace toutes les catégories par les 8 fusionnées (categories-merge.json).
    - Supprime tous les documents de la collection categories.
    - Insère les 8 catégories fusionnées (name, name_fr, merged_id, icon, etc.).
    - Met à jour products.categories, users.interested_categories et
      acheteurs.interested_categories pour pointer vers les nouveaux IDs fusionnés
      (ancien id → groupe merge → nouveau _id).
    - Ne remplace jamais par un tableau vide : si aucune catégorie ne peut être
      mappée pour un document, il est laissé inchangé (évite la perte de données).
    - Le mapping inclut les catégories déjà en base (merged_id) pour supporter
      un second passage du script sans perdre les références.
    Retourne True en cas de succès, False sinon.
    """
    path = Path(merge_filepath or DEFAULT_MERGE_FILE)
    if not path.is_file():
        print(f"✗ Fichier introuvable: {path}")
        return False
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except json.JSONDecodeError as e:
        print(f"✗ Fichier JSON invalide: {e}")
        return False
    merged_list = data.get("merged_categories")
    if not isinstance(merged_list, list):
        print("✗ Le fichier doit contenir un tableau 'merged_categories'.")
        return False

    # Ancien _id (string) → merge_id
    old_id_to_merge_id = {}
    for merge in merged_list:
        merge_id = merge.get("id")
        if not merge_id:
            continue
        for sid in merge.get("source_category_ids") or []:
            old_id_to_merge_id[str(sid)] = merge_id

    print("⚠  Cette action va SUPPRIMER toutes les catégories et les remplacer par les 8 fusionnées.")
    print("   products.categories, users.interested_categories et acheteurs.interested_categories")
    print("   seront mis à jour pour référencer les nouveaux IDs fusionnés.")
    try:
        confirm = input("Continuer ? (oui/non): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    if confirm != "oui":
        print("Annulé.")
        return False

    client = None
    try:
        client = get_client()
        client.admin.command("ping")
        db = client[DEFAULT_DB]
        coll_cat = db[CATEGORIES_COLLECTION]
        coll_prod = db[PRODUCTS_COLLECTION]
        coll_users = db[USERS_COLLECTION]
        coll_ach = db[ACHETEURS_COLLECTION]

        # 0. Enrichir le mapping avec les catégories actuelles en base (pour ne pas perdre
        #    les refs si on relance le script alors que les produits pointent déjà vers les 8 fusionnées)
        for doc in coll_cat.find({}):
            mid = doc.get("merged_id")
            if mid:
                old_id_to_merge_id[str(doc["_id"])] = mid

        # 1. Supprimer toutes les catégories
        deleted = coll_cat.delete_many({})
        print(f"  Supprimé {deleted.deleted_count} catégorie(s) existante(s).")

        # 2. Insérer les 8 catégories fusionnées et mémoriser merge_id → nouveau _id
        now = datetime.utcnow()
        merge_id_to_new_id = {}
        for merge in merged_list:
            merge_id = merge.get("id")
            name = merge.get("name", "")
            name_fr = merge.get("name_fr", "")
            label = merge.get("label", "")
            icon = merge.get("icon", "")
            if not merge_id:
                continue
            doc = {
                "name": name or merge_id,
                "name_fr": name_fr or name or merge_id,
                "merged_id": merge_id,
                "merged_label": label,
                "icon": icon,
                "is_active": True,
                "product_count": 0,
                "createdAt": now,
                "updatedAt": now,
            }
            result = coll_cat.insert_one(doc)
            merge_id_to_new_id[merge_id] = result.inserted_id
            print(f"  Inséré: {label} ({merge_id})")

        # 3. Mettre à jour products.categories (array Id → nouveaux merge ids)
        # Ne jamais écraser par [] : on met à jour seulement si au moins une catégorie est mappée
        products_updated = 0
        products_skipped = 0
        for product in coll_prod.find({"categories": {"$exists": True, "$ne": []}}):
            old_cats = product.get("categories") or []
            new_ids = set()
            for oid in old_cats:
                sid = str(_to_oid(oid)) if _to_oid(oid) else None
                if sid and sid in old_id_to_merge_id:
                    mid = old_id_to_merge_id[sid]
                    if mid in merge_id_to_new_id:
                        new_ids.add(merge_id_to_new_id[mid])
            if not new_ids:
                products_skipped += 1
                continue
            coll_prod.update_one(
                {"_id": product["_id"]},
                {"$set": {"categories": list(new_ids), "updatedAt": datetime.utcnow()}},
            )
            products_updated += 1
        print(f"  Produits mis à jour: {products_updated}, ignorés (aucune catégorie mappée): {products_skipped}.")

        # 4. Mettre à jour users.interested_categories (array Id → nouveaux merge ids)
        users_updated = 0
        users_skipped = 0
        for user in coll_users.find(
            {"interested_categories": {"$exists": True, "$ne": []}}
        ):
            old_cats = user.get("interested_categories") or []
            new_ids = set()
            for oid in old_cats:
                sid = str(_to_oid(oid)) if _to_oid(oid) else None
                if sid and sid in old_id_to_merge_id:
                    mid = old_id_to_merge_id[sid]
                    if mid in merge_id_to_new_id:
                        new_ids.add(merge_id_to_new_id[mid])
            if not new_ids:
                users_skipped += 1
                continue
            coll_users.update_one(
                {"_id": user["_id"]},
                {
                    "$set": {
                        "interested_categories": list(new_ids),
                        "updatedAt": datetime.utcnow(),
                    }
                },
            )
            users_updated += 1
        print(f"  Users (interested_categories) mis à jour: {users_updated}, ignorés: {users_skipped}.")

        # 5. Mettre à jour acheteurs.interested_categories (array Id → nouveaux merge ids)
        acheteurs_updated = 0
        acheteurs_skipped = 0
        for acheteur in coll_ach.find(
            {"interested_categories": {"$exists": True, "$ne": []}}
        ):
            old_cats = acheteur.get("interested_categories") or []
            new_ids = set()
            for oid in old_cats:
                sid = str(_to_oid(oid)) if _to_oid(oid) else None
                if sid and sid in old_id_to_merge_id:
                    mid = old_id_to_merge_id[sid]
                    if mid in merge_id_to_new_id:
                        new_ids.add(merge_id_to_new_id[mid])
            if not new_ids:
                acheteurs_skipped += 1
                continue
            coll_ach.update_one(
                {"_id": acheteur["_id"]},
                {
                    "$set": {
                        "interested_categories": list(new_ids),
                        "updatedAt": datetime.utcnow(),
                    }
                },
            )
            acheteurs_updated += 1
        print(f"  Acheteurs (interested_categories) mis à jour: {acheteurs_updated}, ignorés: {acheteurs_skipped}.")

        print(f"✓ Catégories remplacées par les 8 fusionnées depuis {path.name}")
        return True
    except (ConnectionFailure, ServerSelectionTimeoutError) as e:
        print(f"✗ Erreur de connexion MongoDB: {e}")
        return False
    except Exception as e:
        print(f"✗ Erreur: {e}")
        return False
    finally:
        if client:
            client.close()


def main():
    while True:
        print()
        print("--- Category Manager ---")
        print("  1. Exporter toutes les catégories (MongoDB → fichier JSON)")
        print("  2. Remplacer les catégories par les 8 fusionnées (categories-merge.json)")
        print("  3. Quitter")
        print()
        try:
            choice = input("Choix (1, 2 ou 3): ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nAu revoir.")
            break
        if choice == "3":
            print("Au revoir.")
            break
        if choice == "1":
            default_path = "categories_export.json"
            path_prompt = f"Fichier de sortie [{default_path}]: "
            try:
                filepath = input(path_prompt).strip() or default_path
            except (EOFError, KeyboardInterrupt):
                break
            if not filepath:
                filepath = default_path
            export_categories_to_file(filepath)
        elif choice == "2":
            path_prompt = f"Fichier merge [{DEFAULT_MERGE_FILE}]: "
            try:
                merge_path = input(path_prompt).strip() or str(DEFAULT_MERGE_FILE)
            except (EOFError, KeyboardInterrupt):
                break
            update_categories_from_merge(merge_path or None)
        else:
            print("Choix invalide. Entrez 1, 2 ou 3.")


if __name__ == "__main__":
    main()
