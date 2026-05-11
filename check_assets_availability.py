#!/usr/bin/env python3
"""
Script pour vérifier l'accessibilité des images de produits et des logos d'utilisateurs.

Base de données: wivroo-search

Remplacement d'URLs en base (--replace-http [--apply]) :
  - cdn.wivroo.com → dvcdn.wivroo.com
  - /wivroo-search-pr/ → /wivroo-search/ dans les chemins d'images

Usage:
    python check_assets_availability.py [--batch-size N] [--timeout N] [--export-json]
    python check_assets_availability.py --store-id <ID>   # vérifier uniquement un store spécifique
    python check_assets_availability.py --group [--export-json FILE]   # erreurs groupées par store puis produit
    python check_assets_availability.py --replace-http [--apply]
"""

import os
import re
import json
import argparse
from datetime import datetime
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError
from bson import ObjectId
from typing import List, Dict, Any, Optional, Tuple
import time
import urllib.request
import urllib.error
from urllib.parse import urlparse


class MongoDBManager:
    """
    A helper class to connect to MongoDB and perform read/write operations.
    """

    def __init__(self, connection_string: str = None, database_name: str = None):
        """
        Initialize MongoDB connection.

        Args:
            connection_string: MongoDB connection URI
                             (defaults to env var MONGO_URI or local)
            database_name: Name of the database to use
        """
        if connection_string is None:
            connection_string = os.getenv('MONGO_URI',
                                        #   'mongodb://root:wivroo-mongodb-admin@164.92.67.251:32017/wivroo-search?authSource=admin'
                                          'mongodb://root:24kioWBwHpMd4szqrX07wbMgu1MAExSr@144.126.222.167:32017/wivroo-search?authSource=admin&directConnection=true&readPreference=primaryPreferred'
                                          )

        if database_name is None:
            database_name = os.getenv('MONGO_DB', 'wivroo-search')

        self.connection_string = connection_string
        self.database_name = database_name
        self.client = None
        self.db = None

    def connect(self) -> bool:
        """
        Establish connection to MongoDB.

        Returns:
            bool: True if connection successful, False otherwise
        """
        try:
            self.client = MongoClient(
                self.connection_string,
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=10000
            )
            # Verify connection
            self.client.admin.command('ping')
            self.db = self.client[self.database_name]
            print(f"✓ Connecté à MongoDB: {self.database_name}")
            return True
        except (ConnectionFailure, ServerSelectionTimeoutError) as e:
            print(f"✗ Échec de connexion à MongoDB: {e}")
            return False

    def disconnect(self):
        """Close the MongoDB connection."""
        if self.client:
            self.client.close()
            print(f"✓ Déconnecté de MongoDB: {self.database_name}")

    def fetch_all(self, collection_name: str, query: Dict = None, limit: int = None) -> List[Dict]:
        """
        Fetch multiple documents.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter (defaults to {})
            limit: Maximum number of documents to return

        Returns:
            list: List of matching documents
        """
        if query is None:
            query = {}

        collection = self.db[collection_name]
        cursor = collection.find(query)

        if limit:
            cursor = cursor.limit(limit)

        results = list(cursor)
        return results

    def count_documents(self, collection_name: str, query: Dict = None) -> int:
        """
        Count documents matching a query.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter

        Returns:
            int: Number of matching documents
        """
        if query is None:
            query = {}

        collection = self.db[collection_name]
        return collection.count_documents(query)

    def update_one(self, collection_name: str, query: Dict, update: Dict) -> bool:
        """
        Update a single document.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter to find the document
            update: Update operations to apply

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            collection = self.db[collection_name]
            result = collection.update_one(query, update)
            return result.modified_count > 0 or result.matched_count > 0
        except Exception as e:
            print(f"✗ Erreur lors de la mise à jour: {e}")
            return False


def check_url_availability(url: str, timeout: int = 5) -> Tuple[bool, Optional[str]]:
    """
    Vérifie si une URL est accessible.

    Args:
        url: URL à vérifier
        timeout: Timeout en secondes pour la requête (défaut: 5)

    Returns:
        Tuple[bool, Optional[str]]: (is_available, error_message)
        - is_available: True si l'URL est accessible, False sinon
        - error_message: Message d'erreur si non accessible, None sinon
    """
    if not url or not isinstance(url, str):
        return False, "URL invalide"
    
    try:
        # Essayer d'abord avec HEAD (plus rapide)
        req = urllib.request.Request(url, method='HEAD')
        req.add_header('User-Agent', 'Mozilla/5.0 (compatible; WivrooAssetChecker/1.0)')
        
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                status_code = response.getcode()
                if 200 <= status_code < 400:
                    return True, None
                else:
                    return False, f"Code HTTP {status_code}"
        except urllib.error.HTTPError as e:
            # Si HEAD n'est pas supporté (405), essayer avec GET
            if e.code == 405:
                req_get = urllib.request.Request(url, method='GET')
                req_get.add_header('User-Agent', 'Mozilla/5.0 (compatible; WivrooAssetChecker/1.0)')
                try:
                    with urllib.request.urlopen(req_get, timeout=timeout) as response:
                        status_code = response.getcode()
                        if 200 <= status_code < 400:
                            return True, None
                        else:
                            return False, f"Code HTTP {status_code}"
                except Exception:
                    return False, f"Erreur HTTP {e.code}: {e.reason}"
            else:
                return False, f"Erreur HTTP {e.code}: {e.reason}"
                
    except urllib.error.URLError as e:
        return False, f"Erreur URL: {str(e.reason)}"
    except Exception as e:
        return False, f"Erreur: {str(e)}"


def check_product_images(manager: MongoDBManager, timeout: int = 5, batch_size: int = 50, store_id: Optional[str] = None) -> Dict[str, Any]:
    """
    Vérifie l'accessibilité de toutes les images de produits.

    Args:
        manager: MongoDBManager instance
        timeout: Timeout pour chaque requête
        batch_size: Nombre de produits à traiter avant d'afficher la progression
        store_id: ID du store (partenaire) pour filtrer les produits (optionnel)

    Returns:
        dict: Statistiques sur les images de produits
    """
    print("\n" + "="*80)
    print("   🖼️  VÉRIFICATION DES IMAGES DE PRODUITS")
    print("="*80 + "\n")
    
    # Construire la requête de filtrage
    query = {}
    if store_id:
        # Essayer de convertir en ObjectId si c'est un ID MongoDB valide
        try:
            store_object_id = ObjectId(store_id)
            query = {
                '$or': [
                    {'partenaire': store_object_id},
                    {'user': store_object_id},
                    {'user_id': store_object_id},
                    {'partenaire': store_id},
                    {'user': store_id},
                    {'user_id': store_id}
                ]
            }
        except Exception:
            query = {
                '$or': [
                    {'partenaire': store_id},
                    {'user': store_id},
                    {'user_id': store_id}
                ]
            }
        print(f"🏪 Filtrage par store: {store_id}\n")
    
    # Récupérer les produits (filtrés ou tous)
    products = manager.fetch_all('products', query=query)
    print(f"📦 Total produits à vérifier: {len(products)}\n")
    
    stats = {
        'total_products': len(products),
        'products_with_images': 0,
        'products_without_images': 0,
        'total_images': 0,
        'images_accessible': 0,
        'images_inaccessible': 0,
        'images_errors': [],
        'products_with_all_images_ok': 0,
        'products_with_some_images_failed': 0,
        'products_with_all_images_failed': 0
    }
    
    for index, product in enumerate(products, 1):
        product_id = str(product.get('_id', 'unknown'))
        product_name = product.get('name', 'N/A')
        images = product.get('images', [])
        
        if not images:
            stats['products_without_images'] += 1
            continue
        
        stats['products_with_images'] += 1
        stats['total_images'] += len(images)
        
        product_images_ok = 0
        product_images_failed = 0
        
        for image_url in images:
            if not image_url:
                continue
            
            is_available, error_msg = check_url_availability(image_url, timeout)
            
            if is_available:
                stats['images_accessible'] += 1
                product_images_ok += 1
            else:
                stats['images_inaccessible'] += 1
                product_images_failed += 1
                store_id = str(product.get('partenaire') or product.get('user') or product.get('user_id') or 'unknown')
                stats['images_errors'].append({
                    'product_id': product_id,
                    'product_name': product_name,
                    'store_id': store_id,
                    'image_url': image_url,
                    'error': error_msg
                })
        
        # Classifier le produit selon l'état de ses images
        if product_images_failed == 0:
            stats['products_with_all_images_ok'] += 1
        elif product_images_ok == 0:
            stats['products_with_all_images_failed'] += 1
        else:
            stats['products_with_some_images_failed'] += 1
        
        # Afficher la progression
        if index % batch_size == 0:
            progress = (index / len(products)) * 100
            print(f"   ⏳ Progression: {index}/{len(products)} ({progress:.1f}%)")
            print(f"      Images accessibles: {stats['images_accessible']}")
            print(f"      Images non accessibles: {stats['images_inaccessible']}\n")
            time.sleep(0.1)  # Petite pause pour ne pas surcharger
    
    return stats


def check_user_logos(manager: MongoDBManager, timeout: int = 5, batch_size: int = 50) -> Dict[str, Any]:
    """
    Vérifie l'accessibilité de tous les logos d'utilisateurs.

    Args:
        manager: MongoDBManager instance
        timeout: Timeout pour chaque requête
        batch_size: Nombre d'utilisateurs à traiter avant d'afficher la progression

    Returns:
        dict: Statistiques sur les logos d'utilisateurs
    """
    print("\n" + "="*80)
    print("   🎨 VÉRIFICATION DES LOGOS D'UTILISATEURS")
    print("="*80 + "\n")
    
    # Récupérer tous les utilisateurs
    users = manager.fetch_all('users')
    print(f"👥 Total utilisateurs à vérifier: {len(users)}\n")
    
    # Construire users_map pour le regroupement par store
    users_map = {}
    for user in users:
        uid = str(user.get('_id', ''))
        if uid:
            users_map[uid] = {
                'name': user.get('name', 'N/A'),
                'whatsapp': user.get('whatsapp_number', 'N/A'),
            }
    
    stats = {
        'total_users': len(users),
        'users_with_logo': 0,
        'users_without_logo': 0,
        'logos_accessible': 0,
        'logos_inaccessible': 0,
        'logos_errors': [],
        'users_map': users_map,
    }
    
    for index, user in enumerate(users, 1):
        user_id = str(user.get('_id', 'unknown'))
        whatsapp = user.get('whatsapp_number', 'N/A')
        user_type = user.get('user_type', 'N/A')
        logo = user.get('logo')
        
        if not logo:
            stats['users_without_logo'] += 1
            continue
        
        stats['users_with_logo'] += 1
        
        is_available, error_msg = check_url_availability(logo, timeout)
        
        if is_available:
            stats['logos_accessible'] += 1
        else:
            stats['logos_inaccessible'] += 1
            stats['logos_errors'].append({
                'user_id': user_id,
                'whatsapp': whatsapp,
                'user_type': user_type,
                'logo_url': logo,
                'error': error_msg
            })
        
        # Afficher la progression
        if index % batch_size == 0:
            progress = (index / len(users)) * 100
            print(f"   ⏳ Progression: {index}/{len(users)} ({progress:.1f}%)")
            print(f"      Logos accessibles: {stats['logos_accessible']}")
            print(f"      Logos non accessibles: {stats['logos_inaccessible']}\n")
            time.sleep(0.1)  # Petite pause pour ne pas surcharger
    
    return stats


def group_images_errors_by_product(images_errors: List[Dict], only_404: bool = False) -> List[Dict[str, Any]]:
    """
    Regroupe les erreurs d'images inaccessibles par produit.

    Args:
        images_errors: Liste plate des erreurs (product_id, product_name, image_url, error)
        only_404: Si True, ne garder que les erreurs contenant "404" (Not Found)

    Returns:
        Liste de dicts: [ { product_id, product_name, failed_count, images: [ { image_url, error } ] }, ... ]
    """
    by_product: Dict[str, Dict[str, Any]] = {}
    for err in images_errors:
        if only_404 and "404" not in str(err.get("error", "")):
            continue
        pid = err.get("product_id", "unknown")
        if pid not in by_product:
            by_product[pid] = {
                "product_id": pid,
                "product_name": err.get("product_name", "N/A"),
                "failed_count": 0,
                "images": [],
            }
        by_product[pid]["failed_count"] += 1
        by_product[pid]["images"].append({
            "image_url": err.get("image_url", ""),
            "error": err.get("error", ""),
        })
    return list(by_product.values())


def group_images_errors_by_store_by_product(
    images_errors: List[Dict],
    only_404: bool = False,
    users_map: Optional[Dict[str, Dict[str, str]]] = None
) -> List[Dict[str, Any]]:
    """
    Regroupe les erreurs d'images inaccessibles par store (partenaire), puis par produit.

    Args:
        images_errors: Liste plate des erreurs (store_id, product_id, product_name, image_url, error)
        only_404: Si True, ne garder que les erreurs contenant "404" (Not Found)
        users_map: Dict store_id -> { name, whatsapp } pour enrichir les infos du store

    Returns:
        Liste de dicts: [ { store_id, store_name, store_whatsapp, products: [...], failed_count }, ... ]
    """
    if users_map is None:
        users_map = {}
    by_store: Dict[str, Dict[str, Any]] = {}
    for err in images_errors:
        if only_404 and "404" not in str(err.get("error", "")):
            continue
        store_id = err.get("store_id", "unknown")
        product_id = err.get("product_id", "unknown")
        if store_id not in by_store:
            store_info = users_map.get(store_id, {})
            by_store[store_id] = {
                "store_id": store_id,
                "store_name": store_info.get("name", "N/A"),
                "store_whatsapp": store_info.get("whatsapp", "N/A"),
                "failed_count": 0,
                "products": {},
            }
        store = by_store[store_id]
        if product_id not in store["products"]:
            store["products"][product_id] = {
                "product_id": product_id,
                "product_name": err.get("product_name", "N/A"),
                "failed_count": 0,
                "images": [],
            }
        store["products"][product_id]["failed_count"] += 1
        store["products"][product_id]["images"].append({
            "image_url": err.get("image_url", ""),
            "error": err.get("error", ""),
        })
        store["failed_count"] += 1
    # Convertir products dict en liste pour chaque store
    result = []
    for store_id, data in by_store.items():
        result.append({
            "store_id": data["store_id"],
            "store_name": data["store_name"],
            "store_whatsapp": data["store_whatsapp"],
            "failed_count": data["failed_count"],
            "products": list(data["products"].values()),
        })
    return result


def display_stats(product_stats: Dict[str, Any], logo_stats: Dict[str, Any], group: bool = False, users_map: Optional[Dict] = None):
    """
    Affiche un rapport détaillé des statistiques.

    Args:
        product_stats: Statistiques sur les images de produits
        logo_stats: Statistiques sur les logos d'utilisateurs
        group: Si True, afficher les images inaccessibles groupées par store puis par produit (dont 404)
        users_map: Dict store_id -> { name, whatsapp } pour enrichir les infos du store
    """
    print("\n" + "="*80)
    print("   📊 RAPPORT DÉTAILLÉ DE VÉRIFICATION")
    print("="*80 + "\n")
    
    # Statistiques sur les images de produits
    print("🖼️  STATISTIQUES DES IMAGES DE PRODUITS")
    print("-" * 80)
    print(f"   Total produits: {product_stats.get('total_products', 0)}")
    print(f"   Produits avec images: {product_stats.get('products_with_images', 0)}")
    print(f"   Produits sans images: {product_stats.get('products_without_images', 0)}")
    print(f"   Total images: {product_stats.get('total_images', 0)}")
    print(f"   Images accessibles: {product_stats.get('images_accessible', 0)}")
    print(f"   Images non accessibles: {product_stats.get('images_inaccessible', 0)}")
    
    total_images = product_stats.get('total_images', 0)
    if total_images > 0:
        accessible_pct = (product_stats.get('images_accessible', 0) / total_images) * 100
        inaccessible_pct = (product_stats.get('images_inaccessible', 0) / total_images) * 100
        print(f"   Taux d'accessibilité: {accessible_pct:.1f}%")
        print(f"   Taux d'échec: {inaccessible_pct:.1f}%")
    
    print(f"\n   Produits avec toutes les images OK: {product_stats.get('products_with_all_images_ok', 0)}")
    print(f"   Produits avec certaines images échouées: {product_stats.get('products_with_some_images_failed', 0)}")
    print(f"   Produits avec toutes les images échouées: {product_stats.get('products_with_all_images_failed', 0)}")
    
    # Afficher les erreurs : groupées par store puis par produit (--group) ou liste plate
    images_errors = product_stats.get('images_errors', [])
    if images_errors:
        if group:
            by_store = group_images_errors_by_store_by_product(images_errors, only_404=False, users_map=users_map)
            by_store_404 = group_images_errors_by_store_by_product(images_errors, only_404=True, users_map=users_map)
            total_products_affected = sum(len(s["products"]) for s in by_store)
            print(f"\n   ⚠️  Images non accessibles groupées par store puis par produit ({len(by_store)} store(s), {total_products_affected} produit(s))")
            if by_store_404:
                total_404 = sum(len(s["products"]) for s in by_store_404)
                print(f"      Dont {total_404} produit(s) avec au moins une image 404 Not Found")
            max_stores_display = 25
            max_products_per_store = 15
            for sidx, store in enumerate(by_store[:max_stores_display], 1):
                store_label = f"{store['store_name']} ({store['store_whatsapp']})" if store['store_name'] != 'N/A' else store['store_id']
                print(f"\n      📁 Store: {store_label} — ID: {store['store_id']}")
                print(f"         {store['failed_count']} image(s) inaccessible(s), {len(store['products'])} produit(s)")
                for pidx, prod in enumerate(store['products'][:max_products_per_store], 1):
                    print(f"         [{pidx}] Produit: {prod['product_name']} (ID: {prod['product_id']}) — {prod['failed_count']} image(s)")
                    for img in prod['images'][:3]:
                        print(f"             • {img['error']}: {img['image_url'][:70]}{'…' if len(img.get('image_url', '')) > 70 else ''}")
                    if len(prod['images']) > 3:
                        print(f"             … et {len(prod['images']) - 3} autre(s) image(s)")
                if len(store['products']) > max_products_per_store:
                    print(f"         … et {len(store['products']) - max_products_per_store} autre(s) produit(s) dans ce store")
            if len(by_store) > max_stores_display:
                print(f"\n      ... et {len(by_store) - max_stores_display} autre(s) store(s) avec images inaccessibles")
        else:
            print(f"\n   ⚠️  Exemples d'images non accessibles (max 10 premiers):")
            for idx, error_info in enumerate(images_errors[:10], 1):
                print(f"      [{idx}] Produit: {error_info.get('product_name', 'N/A')} (ID: {error_info.get('product_id', 'N/A')})")
                print(f"          URL: {error_info.get('image_url', 'N/A')}")
                print(f"          Erreur: {error_info.get('error', 'N/A')}")
            if len(images_errors) > 10:
                print(f"      ... et {len(images_errors) - 10} autre(s) image(s) non accessible(s)")
    
    # Statistiques sur les logos
    print("\n🎨 STATISTIQUES DES LOGOS D'UTILISATEURS")
    print("-" * 80)
    print(f"   Total utilisateurs: {logo_stats.get('total_users', 0)}")
    print(f"   Utilisateurs avec logo: {logo_stats.get('users_with_logo', 0)}")
    print(f"   Utilisateurs sans logo: {logo_stats.get('users_without_logo', 0)}")
    print(f"   Logos accessibles: {logo_stats.get('logos_accessible', 0)}")
    print(f"   Logos non accessibles: {logo_stats.get('logos_inaccessible', 0)}")
    
    total_logos = logo_stats.get('users_with_logo', 0)
    if total_logos > 0:
        accessible_pct = (logo_stats.get('logos_accessible', 0) / total_logos) * 100
        inaccessible_pct = (logo_stats.get('logos_inaccessible', 0) / total_logos) * 100
        print(f"   Taux d'accessibilité: {accessible_pct:.1f}%")
        print(f"   Taux d'échec: {inaccessible_pct:.1f}%")
    
    # Afficher quelques exemples d'erreurs
    logos_errors = logo_stats.get('logos_errors', [])
    if logos_errors:
        print(f"\n   ⚠️  Exemples de logos non accessibles (max 10 premiers):")
        for idx, error_info in enumerate(logos_errors[:10], 1):
            print(f"      [{idx}] User: {error_info.get('whatsapp', 'N/A')} (Type: {error_info.get('user_type', 'N/A')})")
            print(f"          URL: {error_info.get('logo_url', 'N/A')}")
            print(f"          Erreur: {error_info.get('error', 'N/A')}")
        if len(logos_errors) > 10:
            print(f"      ... et {len(logos_errors) - 10} autre(s) logo(s) non accessible(s)")
    
    # Résumé global
    print("\n" + "="*80)
    print("   📈 RÉSUMÉ GLOBAL")
    print("="*80)
    total_assets = product_stats.get('total_images', 0) + logo_stats.get('users_with_logo', 0)
    total_accessible = product_stats.get('images_accessible', 0) + logo_stats.get('logos_accessible', 0)
    total_inaccessible = product_stats.get('images_inaccessible', 0) + logo_stats.get('logos_inaccessible', 0)
    
    print(f"   Total assets vérifiés: {total_assets}")
    print(f"   Assets accessibles: {total_accessible}")
    print(f"   Assets non accessibles: {total_inaccessible}")
    
    if total_assets > 0:
        global_accessible_pct = (total_accessible / total_assets) * 100
        print(f"   Taux d'accessibilité global: {global_accessible_pct:.1f}%")
    
    print("="*80 + "\n")


def replace_cdn_domain(url: str) -> str:
    """
    Remplace cdn.wivroo.com par dvcdn.wivroo.com dans une URL (http ou https).

    Args:
        url: URL à modifier

    Returns:
        str: URL modifiée
    """
    if not url or not isinstance(url, str):
        return url
    
    # # Remplacer cdn.wivroo.com par dvcdn.wivroo.com (http ou https)
    # if 'cdn.wivroo.com' in url:
    #     return url.replace('cdn.wivroo.com', 'dvcdn.wivroo.com')
    
    return url


def replace_bucket_in_url(url: str, from_path: str = '/wivroo-search-pr/', to_path: str = '/wivroo-search/') -> str:
    """
    Remplace le segment de chemin /wivroo-search-pr/ par /wivroo-search/ dans une URL.

    Args:
        url: URL à modifier (ex: https://dvcdn.wivroo.com/wivroo-search-pr/store/.../image.jpg)
        from_path: Segment à remplacer (défaut: /wivroo-search-pr/)
        to_path: Segment de remplacement (défaut: /wivroo-search/)

    Returns:
        str: URL modifiée
    """
    if not url or not isinstance(url, str):
        return url
    if from_path in url:
        return url.replace(from_path, to_path)
    return url


def replace_http_cdn_in_database(manager: MongoDBManager, dry_run: bool = True, batch_size: int = 50) -> Dict[str, Any]:
    """
    Remplace dans la base de données :
    - cdn.wivroo.com → dvcdn.wivroo.com
    - /wivroo-search-pr/ → /wivroo-search/ dans les chemins d'URL d'images

    Appliqué aux champs : products.images[], users.logo

    Args:
        manager: MongoDBManager instance
        dry_run: Si True, mode test sans modifications réelles
        batch_size: Nombre d'éléments à traiter avant d'afficher la progression

    Returns:
        dict: Statistiques sur les remplacements
    """
    mode_text = "🧪 MODE TEST (DRY RUN)" if dry_run else "🔴 MODE RÉEL"
    print("\n" + "="*80)
    print(f"   🔄 REMPLACEMENT URL (cdn→dvcdn + /wivroo-search-pr/ → /wivroo-search/) - {mode_text}")
    print("="*80 + "\n")
    
    if dry_run:
        print("   ℹ️  Aucune modification ne sera appliquée (mode test)")
    else:
        print("   ⚠️  Les modifications seront appliquées en base de données!")
    print("   Remplacements appliqués: cdn.wivroo.com → dvcdn.wivroo.com, /wivroo-search-pr/ → /wivroo-search/")
    print()
    
    stats = {
        'products_updated': 0,
        'products_images_updated': 0,
        'users_updated': 0,
        'users_logos_updated': 0,
        'total_updates': 0,
        'errors': 0
    }
    
    # Traiter les produits
    print("📦 Traitement des images de produits...")
    products = manager.fetch_all('products')
    print(f"   Total produits: {len(products)}\n")
    
    for index, product in enumerate(products, 1):
        product_id = product.get('_id')
        images = product.get('images', [])
        
        if not images:
            continue
        
        updated_images = []
        has_changes = False
        
        for image_url in images:
            if not image_url:
                updated_images.append(image_url)
                continue
            
            new_url = replace_bucket_in_url(replace_cdn_domain(image_url))
            updated_images.append(new_url)
            
            if new_url != image_url:
                has_changes = True
                stats['products_images_updated'] += 1
        
        if has_changes:
            stats['total_updates'] += 1
            if not dry_run:
                success = manager.update_one(
                    'products',
                    {'_id': product_id},
                    {'$set': {'images': updated_images}}
                )
                if success:
                    stats['products_updated'] += 1
                else:
                    stats['errors'] += 1
            else:
                stats['products_updated'] += 1
        
        if index % batch_size == 0:
            progress = (index / len(products)) * 100
            print(f"   ⏳ Progression produits: {index}/{len(products)} ({progress:.1f}%)")
            print(f"      Produits mis à jour: {stats['products_updated']}")
            print(f"      Images mises à jour: {stats['products_images_updated']}\n")
            time.sleep(0.1)
    
    # Traiter les utilisateurs
    print("\n👥 Traitement des logos d'utilisateurs...")
    users = manager.fetch_all('users')
    print(f"   Total utilisateurs: {len(users)}\n")
    
    for index, user in enumerate(users, 1):
        user_id = user.get('_id')
        logo = user.get('logo')
        
        if not logo:
            continue
        
        new_logo = replace_bucket_in_url(replace_cdn_domain(logo))
        
        if new_logo != logo:
            stats['total_updates'] += 1
            stats['users_logos_updated'] += 1
            if not dry_run:
                success = manager.update_one(
                    'users',
                    {'_id': user_id},
                    {'$set': {'logo': new_logo}}
                )
                if success:
                    stats['users_updated'] += 1
                else:
                    stats['errors'] += 1
            else:
                stats['users_updated'] += 1
        
        if index % batch_size == 0:
            progress = (index / len(users)) * 100
            print(f"   ⏳ Progression utilisateurs: {index}/{len(users)} ({progress:.1f}%)")
            print(f"      Utilisateurs mis à jour: {stats['users_updated']}")
            print(f"      Logos mis à jour: {stats['users_logos_updated']}\n")
            time.sleep(0.1)
    
    # Afficher les résultats
    print("\n" + "="*80)
    print("   📊 RÉSULTATS DU REMPLACEMENT")
    print("="*80)
    print(f"   Produits mis à jour: {stats['products_updated']}")
    print(f"   Images de produits mises à jour: {stats['products_images_updated']}")
    print(f"   Utilisateurs mis à jour: {stats['users_updated']}")
    print(f"   Logos d'utilisateurs mis à jour: {stats['users_logos_updated']}")
    print(f"   Total documents modifiés: {stats['total_updates']}")
    print(f"   Erreurs: {stats['errors']}")
    
    if dry_run:
        print("\n   ⚠️  MODE TEST - Aucune modification n'a été appliquée")
        print("   Pour appliquer les changements, exécutez avec --apply")
    else:
        print("\n   ✅ Modifications appliquées avec succès!")
    
    print("="*80 + "\n")
    
    return stats


def export_to_json(product_stats: Dict[str, Any], logo_stats: Dict[str, Any], output_file: str, group: bool = False, users_map: Optional[Dict] = None):
    """
    Exporte les statistiques et erreurs vers un fichier JSON.

    Args:
        product_stats: Statistiques sur les images de produits
        logo_stats: Statistiques sur les logos d'utilisateurs
        output_file: Chemin du fichier de sortie
        group: Si True, ajouter errors_by_store_by_product (images inaccessibles par store puis par produit)
        users_map: Dict store_id -> { name, whatsapp } pour enrichir les infos du store
    """
    product_images_report: Dict[str, Any] = {
        'summary': {
            'total_products': product_stats.get('total_products', 0),
            'products_with_images': product_stats.get('products_with_images', 0),
            'products_without_images': product_stats.get('products_without_images', 0),
            'total_images': product_stats.get('total_images', 0),
            'images_accessible': product_stats.get('images_accessible', 0),
            'images_inaccessible': product_stats.get('images_inaccessible', 0),
            'products_with_all_images_ok': product_stats.get('products_with_all_images_ok', 0),
            'products_with_some_images_failed': product_stats.get('products_with_some_images_failed', 0),
            'products_with_all_images_failed': product_stats.get('products_with_all_images_failed', 0)
        },
        'errors': product_stats.get('images_errors', [])
    }
    if group:
        product_images_report['errors_by_store_by_product'] = group_images_errors_by_store_by_product(
            product_stats.get('images_errors', []), only_404=False, users_map=users_map
        )
    report = {
        'timestamp': datetime.now().isoformat(),
        'database': 'wivroo-search',
        'product_images': product_images_report,
        'user_logos': {
            'summary': {
                'total_users': logo_stats.get('total_users', 0),
                'users_with_logo': logo_stats.get('users_with_logo', 0),
                'users_without_logo': logo_stats.get('users_without_logo', 0),
                'logos_accessible': logo_stats.get('logos_accessible', 0),
                'logos_inaccessible': logo_stats.get('logos_inaccessible', 0)
            },
            'errors': logo_stats.get('logos_errors', [])
        }
    }
    
    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    
    print(f"✓ Rapport exporté vers: {output_file}\n")


def main():
    """
    Fonction principale - vérifie l'accessibilité des images et logos.
    """
    parser = argparse.ArgumentParser(
        description='Vérifie l\'accessibilité des images de produits et des logos d\'utilisateurs'
    )
    parser.add_argument(
        '--batch-size',
        type=int,
        default=50,
        help='Nombre d\'éléments à traiter avant d\'afficher la progression (défaut: 50)'
    )
    parser.add_argument(
        '--timeout',
        type=int,
        default=5,
        help='Timeout en secondes pour chaque requête HTTP (défaut: 5)'
    )
    parser.add_argument(
        '--export-json',
        type=str,
        metavar='FILE',
        help='Exporter le rapport vers un fichier JSON'
    )
    parser.add_argument(
        '--group',
        action='store_true',
        help='Grouper les images inaccessibles par store puis par produit (rapport et export JSON)'
    )
    parser.add_argument(
        '--store-id',
        type=str,
        metavar='ID',
        help='Vérifier uniquement les images d\'un store spécifique (ID du partenaire)'
    )
    parser.add_argument(
        '--replace-http',
        action='store_true',
        help='Remplacer en base : cdn→dvcdn et /wivroo-search-pr/ → /wivroo-search/ (mode test sans --apply)'
    )
    parser.add_argument(
        '--apply',
        action='store_true',
        help='Appliquer les remplacements en base (nécessite --replace-http)'
    )
    
    args = parser.parse_args()
    
    # Initialiser le manager MongoDB
    manager = MongoDBManager(database_name='wivroo-search')
    
    # Se connecter à la base de données
    print("\n" + "="*80)
    print("   VÉRIFICATION DE L'ACCESSIBILITÉ DES ASSETS")
    print("="*80 + "\n")
    
    if not manager.connect():
        print("✗ Échec de connexion à la base de données")
        return
    
    try:
        # Si --replace-http est spécifié, faire le remplacement
        if args.replace_http:
            dry_run = not args.apply
            replace_http_cdn_in_database(manager, dry_run=dry_run, batch_size=args.batch_size)
            if not args.apply:
                print("\n💡 Pour appliquer les changements, ajoutez l'option --apply")
                print("   Exemple: python check_assets_availability.py --replace-http --apply")
        else:
            # Vérifier les images de produits
            product_stats = check_product_images(
                manager,
                timeout=args.timeout,
                batch_size=args.batch_size,
                store_id=args.store_id
            )
            
            # Vérifier les logos d'utilisateurs (seulement si pas de filtre store)
            if args.store_id:
                # Si on filtre par store, ne pas vérifier tous les logos (stats vides)
                logo_stats = {
                    'total_users': 0,
                    'users_with_logo': 0,
                    'users_without_logo': 0,
                    'logos_accessible': 0,
                    'logos_inaccessible': 0,
                    'logos_errors': [],
                    'users_map': {},
                }
                print("\n   ℹ️  Vérification des logos ignorée (filtrage par store actif)\n")
            else:
                logo_stats = check_user_logos(manager, timeout=args.timeout, batch_size=args.batch_size)
            
            # Récupérer users_map pour enrichir les infos store (nom, whatsapp)
            users_map = logo_stats.get('users_map', {})
            
            # Afficher les statistiques
            display_stats(product_stats, logo_stats, group=args.group, users_map=users_map)
            
            # Exporter vers JSON si demandé
            if args.export_json:
                export_to_json(product_stats, logo_stats, args.export_json, group=args.group, users_map=users_map)
        
    except KeyboardInterrupt:
        print("\n\n⚠️  Vérification annulée par l'utilisateur")
    except Exception as e:
        print(f"✗ Erreur lors de l'exécution: {e}")
        import traceback
        traceback.print_exc()
    finally:
        manager.disconnect()


if __name__ == '__main__':
    main()

