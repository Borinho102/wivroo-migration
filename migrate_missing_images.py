#!/usr/bin/env python3
"""
Script pour déplacer les images non trouvées (404) depuis l'ancien bucket MinIO
vers le nouveau bucket en suivant la structure de chemin actuelle.

Ancien bucket: wivroo-search
Nouveau bucket: wivroo-search-pr
Ancien chemin: products/images/{filename}
Nouveau chemin: store/{user_id}/products/{product_id}/images/{filename}

Usage:
    python migrate_missing_images.py [--dry-run] [--batch-size N]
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
import urllib3
from minio import Minio
from minio.error import S3Error
from io import BytesIO


class MongoDBManager:
    """
    A helper class to connect to MongoDB and perform read/write operations.
    """

    def __init__(self, connection_string: str = None, database_name: str = None):
        if connection_string is None:
            connection_string = os.getenv('MONGO_URI',
                                          'mongodb://root:wivroo-mongodb-admin@147.182.247.191:32017/?authSource=admin')

        if database_name is None:
            database_name = os.getenv('MONGO_DB', 'wivroo-search')

        self.connection_string = connection_string
        self.database_name = database_name
        self.client = None
        self.db = None

    def connect(self) -> bool:
        """Establish connection to MongoDB."""
        try:
            self.client = MongoClient(
                self.connection_string,
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=10000
            )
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

    def find_one(self, collection_name: str, query: Dict) -> Optional[Dict]:
        """Find a single document."""
        try:
            collection = self.db[collection_name]
            return collection.find_one(query)
        except Exception as e:
            print(f"✗ Erreur lors de la recherche: {e}")
            return None

    def update_one(self, collection_name: str, query: Dict, update: Dict) -> bool:
        """Update a single document."""
        try:
            collection = self.db[collection_name]
            result = collection.update_one(query, update)
            return result.modified_count > 0 or result.matched_count > 0
        except Exception as e:
            print(f"✗ Erreur lors de la mise à jour: {e}")
            return False


class MinIOManager:
    """
    A helper class to interact with MinIO for managing files.
    """

    def __init__(self, endpoint: str = None, access_key: str = None,
                 secret_key: str = None, use_ssl: bool = False,
                 timeout_seconds: Optional[int] = None):
        self.endpoint = endpoint or os.getenv('MINIO_ENDPOINT', '147.182.247.191:32020')
        self.access_key = access_key or os.getenv('MINIO_ACCESS_KEY', 'wivroo-admin')
        self.secret_key = secret_key or os.getenv('MINIO_SECRET_KEY', 'wivroo-minio-password-2025')
        self.use_ssl = use_ssl

        http_client = None
        if timeout_seconds is not None:
            http_client = urllib3.PoolManager(
                timeout=urllib3.Timeout(connect=timeout_seconds, read=timeout_seconds),
                maxsize=10,
                retries=urllib3.Retry(total=2, backoff_factor=0.2),
            )
        try:
            self.client = Minio(
                self.endpoint,
                access_key=self.access_key,
                secret_key=self.secret_key,
                secure=self.use_ssl,
                http_client=http_client,
            )
            print(f"✓ MinIO client initialisé à {self.endpoint}")
        except Exception as e:
            print(f"✗ Échec d'initialisation du client MinIO: {e}")
            self.client = None

    def bucket_exists(self, bucket_name: str) -> bool:
        """Check if a bucket exists."""
        try:
            return self.client.bucket_exists(bucket_name)
        except S3Error as e:
            print(f"✗ Erreur lors de la vérification du bucket: {e}")
            return False

    def object_exists(self, bucket_name: str, object_name: str) -> bool:
        """Check if an object exists."""
        try:
            self.client.stat_object(bucket_name, object_name)
            return True
        except S3Error:
            return False

    def copy_object(self, source_bucket: str, source_object: str,
                   dest_bucket: str, dest_object: str) -> bool:
        """Copy an object from source to destination."""
        try:
            from minio.commonconfig import CopySource
            copy_source = CopySource(source_bucket, source_object)
            self.client.copy_object(
                dest_bucket,
                dest_object,
                copy_source
            )
            return True
        except S3Error as e:
            print(f"✗ Erreur lors de la copie: {e}")
            return False

    def get_object(self, bucket_name: str, object_name: str) -> Optional[bytes]:
        """Get an object from MinIO."""
        try:
            response = self.client.get_object(bucket_name, object_name)
            data = response.read()
            response.close()
            response.release_conn()
            return data
        except S3Error as e:
            print(f"✗ Erreur lors de la récupération: {e}")
            return None

    def put_object(self, bucket_name: str, object_name: str, data: bytes,
                  content_type: str = 'application/octet-stream') -> bool:
        """Put an object to MinIO."""
        try:
            from io import BytesIO
            self.client.put_object(
                bucket_name,
                object_name,
                BytesIO(data),
                length=len(data),
                content_type=content_type
            )
            return True
        except S3Error as e:
            print(f"✗ Erreur lors de l'upload: {e}")
            return False

    def list_objects(self, bucket_name: str, prefix: str = None) -> List[str]:
        """List objects in a bucket with optional prefix."""
        try:
            objects = []
            for obj in self.client.list_objects(bucket_name, prefix=prefix, recursive=True):
                objects.append(obj.object_name)
            return objects
        except S3Error as e:
            print(f"✗ Erreur lors de la liste: {e}")
            return []

    def make_bucket(self, bucket_name: str) -> bool:
        """Create a bucket if it does not exist."""
        try:
            self.client.make_bucket(bucket_name)
            return True
        except S3Error as e:
            print(f"✗ Erreur lors de la création du bucket: {e}")
            return False

    def remove_object(self, bucket_name: str, object_name: str) -> bool:
        """Remove an object from a bucket."""
        try:
            self.client.remove_object(bucket_name, object_name)
            return True
        except S3Error as e:
            print(f"✗ Erreur lors de la suppression: {e}")
            return False


def extract_path_info_from_url(url: str) -> Optional[Dict[str, str]]:
    """
    Extrait les informations du chemin depuis l'URL.
    
    Exemples:
    - http://cdn.wivroo.com/wivroo-search-pr/store/{user_id}/products/{product_id}/images/{filename}
    - https://cdn.wivroo.com/wivroo-search-pr/store/{user_id}/products/{product_id}/images/{filename}
    
    Returns:
        dict avec user_id, product_id, filename ou None si le format n'est pas reconnu
    """
    try:
        parsed = urlparse(url)
        path = parsed.path.strip('/')
        
        # Pattern 1: wivroo-search-pr/store/{user_id}/products/{product_id}/images/{filename}
        pattern1 = r'wivroo-search-pr/store/([^/]+)/products/([^/]+)/images/([^/]+)'
        match = re.search(pattern1, path)
        
        if match:
            return {
                'user_id': match.group(1),
                'product_id': match.group(2),
                'filename': match.group(3)
            }
        
        # Pattern 2: store/{user_id}/products/{product_id}/images/{filename} (sans préfixe bucket)
        pattern2 = r'store/([^/]+)/products/([^/]+)/images/([^/]+)'
        match = re.search(pattern2, path)
        
        if match:
            return {
                'user_id': match.group(1),
                'product_id': match.group(2),
                'filename': match.group(3)
            }
        
        return None
    except Exception as e:
        print(f"✗ Erreur lors de l'extraction du chemin: {e}")
        return None


def check_url_availability(url: str, timeout: int = 5) -> Tuple[bool, Optional[str]]:
    """
    Vérifie si une URL est accessible.
    
    Returns:
        Tuple[bool, Optional[str]]: (is_available, error_message)
    """
    if not url or not isinstance(url, str):
        return False, "URL invalide"
    
    try:
        # Essayer d'abord avec HEAD (plus rapide)
        req = urllib.request.Request(url, method='HEAD')
        req.add_header('User-Agent', 'Mozilla/5.0 (compatible; WivrooMigration/1.0)')
        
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
                req_get.add_header('User-Agent', 'Mozilla/5.0 (compatible; WivrooMigration/1.0)')
                try:
                    with urllib.request.urlopen(req_get, timeout=timeout) as response:
                        status_code = response.getcode()
                        if 200 <= status_code < 400:
                            return True, None
                        else:
                            return False, f"Code HTTP {status_code}"
                except urllib.error.HTTPError as e2:
                    if e2.code == 404:
                        return False, "404 Not Found"
                    return False, f"Erreur HTTP {e2.code}: {e2.reason}"
                except Exception:
                    return False, f"Erreur HTTP {e.code}: {e.reason}"
            elif e.code == 404:
                return False, "404 Not Found"
            else:
                return False, f"Erreur HTTP {e.code}: {e.reason}"
                
    except urllib.error.URLError as e:
        return False, f"Erreur URL: {str(e.reason)}"
    except Exception as e:
        return False, f"Erreur: {str(e)}"


def find_missing_images_from_db(manager: MongoDBManager, check_urls: bool = True, verbose: bool = False) -> List[Dict[str, Any]]:
    """
    Trouve les images avec erreur 404 en vérifiant les produits.
    
    Args:
        manager: MongoDBManager instance
        check_urls: Si True, vérifie réellement les URLs (plus lent mais précis)
    
    Returns:
        Liste de dictionnaires avec product_id, image_url, etc.
    """
    print("\n🔍 Recherche des images non trouvées dans la base de données...\n")
    
    products = list(manager.db['products'].find({}))
    missing_images = []
    checked_count = 0
    
    print(f"📦 Vérification de {len(products)} produits...\n")
    
    for product in products:
        product_id = str(product.get('_id'))
        product_name = product.get('name', 'N/A')
        images = product.get('images', [])
        
        for image_url in images:
            if not image_url:
                continue
            
            # Si check_urls est True, vérifier réellement l'URL
            if check_urls:
                is_available, error_msg = check_url_availability(image_url)
                checked_count += 1
                
                if is_available:
                    continue  # L'image est accessible, on passe
                
                # Seulement les 404 sont considérés comme manquants
                error_msg_str = str(error_msg) if error_msg else ""
                is_404 = "404" in error_msg_str or "Not Found" in error_msg_str
                
                if verbose and not is_available:
                    print(f"   [VERBOSE] Image non accessible: {error_msg_str[:80]}")
                
                if not is_404:
                    continue
            
            # Extraire les infos du chemin - essayer plusieurs patterns
            path_info = extract_path_info_from_url(image_url)
            
            # Si on ne peut pas extraire le chemin, essayer de deviner depuis le product_id
            if not path_info:
                # Essayer de trouver le user_id depuis le produit (via partenaire)
                if 'partenaire' in product:
                    user_id = str(product['partenaire'])
                    # Extraire le filename depuis l'URL
                    parsed = urlparse(image_url)
                    filename = os.path.basename(parsed.path)
                    
                    if filename and filename != '/':
                        path_info = {
                            'user_id': user_id,
                            'product_id': product_id,
                            'filename': filename
                        }
            
            if not path_info:
                # Si on ne peut toujours pas extraire, on ne peut pas migrer
                if check_urls:
                    print(f"   ⚠️  Impossible d'extraire le chemin pour: {image_url} (erreur: {error_msg})")
                continue
            
            missing_images.append({
                'product_id': product_id,
                'product_name': product_name,
                'image_url': image_url,
                'user_id': path_info['user_id'],
                'filename': path_info['filename']
            })
        
        if checked_count > 0 and checked_count % 50 == 0:
            print(f"   ⏳ Vérifié {checked_count} images, {len(missing_images)} manquantes trouvées...")
    
    print(f"\n✓ Trouvé {len(missing_images)} images manquantes (404)\n")
    return missing_images


def migrate_missing_images(
    minio_manager: MinIOManager,
    mongo_manager: MongoDBManager,
    missing_images: List[Dict[str, Any]],
    dry_run: bool = True,
    batch_size: int = 10
) -> Dict[str, Any]:
    """
    Migre les images manquantes depuis l'ancien bucket vers le nouveau.
    
    Args:
        minio_manager: Instance MinIOManager
        mongo_manager: Instance MongoDBManager
        missing_images: Liste des images manquantes
        dry_run: Si True, mode test sans modifications
        batch_size: Nombre d'images à traiter avant pause
    
    Returns:
        dict: Statistiques de migration
    """
    mode_text = "🧪 MODE TEST (DRY RUN)" if dry_run else "🔴 MODE RÉEL"
    print("\n" + "="*80)
    print(f"   📦 MIGRATION DES IMAGES MANQUANTES - {mode_text}")
    print("="*80 + "\n")
    
    if dry_run:
        print("   ℹ️  Aucune modification ne sera appliquée (mode test)")
    else:
        print("   ⚠️  Les fichiers seront copiés et la base de données mise à jour!")
    print()
    
    source_bucket = 'wivroo-search'
    dest_bucket = 'wivroo-search-pr'
    
    # Vérifier que les buckets existent
    if not minio_manager.bucket_exists(source_bucket):
        print(f"✗ Le bucket source '{source_bucket}' n'existe pas")
        return {}
    
    if not minio_manager.bucket_exists(dest_bucket):
        print(f"✗ Le bucket destination '{dest_bucket}' n'existe pas")
        return {}
    
    stats = {
        'total_images': len(missing_images),
        'images_found_in_source': 0,
        'images_copied': 0,
        'images_updated_in_db': 0,
        'images_not_found': 0,
        'errors': 0
    }
    
    print(f"📦 Traitement de {len(missing_images)} images...\n")
    
    for index, image_info in enumerate(missing_images, 1):
        product_id = image_info['product_id']
        product_name = image_info['product_name']
        image_url = image_info['image_url']
        user_id = image_info['user_id']
        filename = image_info['filename']
        
        # Chemin source dans l'ancien bucket
        source_path = f"products/images/{filename}"
        
        # Chemin destination dans le nouveau bucket
        dest_path = f"store/{user_id}/products/{product_id}/images/{filename}"
        
        print(f"[{index}/{len(missing_images)}] Produit: {product_name} (ID: {product_id})")
        print(f"   Fichier: {filename}")
        print(f"   Source: {source_bucket}/{source_path}")
        print(f"   Destination: {dest_bucket}/{dest_path}")
        
        # Vérifier si le fichier existe dans le bucket source
        if not minio_manager.object_exists(source_bucket, source_path):
            print(f"   ⚠️  Fichier non trouvé dans le bucket source")
            stats['images_not_found'] += 1
            continue
        
        stats['images_found_in_source'] += 1
        
        # Vérifier si le fichier existe déjà dans le bucket destination
        if minio_manager.object_exists(dest_bucket, dest_path):
            print(f"   ℹ️  Fichier existe déjà dans le bucket destination")
            # Mettre à jour l'URL dans la base de données si nécessaire
            if not dry_run:
                new_url = f"https://cdn.wivroo.com/{dest_bucket}/{dest_path}"
                if image_url != new_url:
                    product = mongo_manager.find_one('products', {'_id': ObjectId(product_id)})
                    if product:
                        images = product.get('images', [])
                        updated_images = [new_url if img == image_url else img for img in images]
                        success = mongo_manager.update_one(
                            'products',
                            {'_id': ObjectId(product_id)},
                            {'$set': {'images': updated_images}}
                        )
                        if success:
                            stats['images_updated_in_db'] += 1
                            print(f"   ✓ URL mise à jour dans la base de données")
            continue
        
        if not dry_run:
            # Copier le fichier
            success = minio_manager.copy_object(
                source_bucket,
                source_path,
                dest_bucket,
                dest_path
            )
            
            if success:
                stats['images_copied'] += 1
                print(f"   ✓ Fichier copié avec succès")
                
                # Mettre à jour l'URL dans la base de données
                new_url = f"https://cdn.wivroo.com/{dest_bucket}/{dest_path}"
                product = mongo_manager.find_one('products', {'_id': ObjectId(product_id)})
                if product:
                    images = product.get('images', [])
                    updated_images = [new_url if img == image_url else img for img in images]
                    success = mongo_manager.update_one(
                        'products',
                        {'_id': ObjectId(product_id)},
                        {'$set': {'images': updated_images}}
                    )
                    if success:
                        stats['images_updated_in_db'] += 1
                        print(f"   ✓ URL mise à jour dans la base de données")
            else:
                stats['errors'] += 1
                print(f"   ✗ Erreur lors de la copie")
        else:
            stats['images_copied'] += 1
            print(f"   ✓ [TEST] Fichier serait copié")
        
        # Pause entre les batches
        if index % batch_size == 0:
            print(f"\n⏸ Traité {index} images, pause de 1 seconde...\n")
            time.sleep(1)
    
    # Afficher les résultats
    print("\n" + "="*80)
    print("   📊 RÉSULTATS DE LA MIGRATION")
    print("="*80)
    print(f"   Total images: {stats['total_images']}")
    print(f"   Images trouvées dans le bucket source: {stats['images_found_in_source']}")
    print(f"   Images copiées: {stats['images_copied']}")
    print(f"   Images mises à jour dans la DB: {stats['images_updated_in_db']}")
    print(f"   Images non trouvées: {stats['images_not_found']}")
    print(f"   Erreurs: {stats['errors']}")
    
    if dry_run:
        print("\n   ⚠️  MODE TEST - Aucune modification n'a été appliquée")
        print("   Pour appliquer les changements, exécutez avec --apply")
    else:
        print("\n   ✅ Migration terminée avec succès!")
    
    print("="*80 + "\n")
    
    return stats


def main():
    """Fonction principale."""
    parser = argparse.ArgumentParser(
        description='Migre les images non trouvées depuis wivroo-search vers wivroo-search-pr'
    )
    parser.add_argument(
        '--dry-run',
        action='store_true',
        default=True,
        help='Mode test sans modifications (défaut: True)'
    )
    parser.add_argument(
        '--apply',
        action='store_true',
        help='Appliquer les modifications (désactive --dry-run)'
    )
    parser.add_argument(
        '--batch-size',
        type=int,
        default=10,
        help='Nombre d\'images à traiter avant pause (défaut: 10)'
    )
    parser.add_argument(
        '--skip-url-check',
        action='store_true',
        help='Ne pas vérifier les URLs, migrer toutes les images avec le bon format de chemin'
    )
    parser.add_argument(
        '--verbose',
        action='store_true',
        help='Afficher plus de détails sur les images vérifiées'
    )
    
    args = parser.parse_args()
    
    dry_run = not args.apply
    
    # Initialiser les managers
    mongo_manager = MongoDBManager(database_name='wivroo-search')
    minio_manager = MinIOManager(use_ssl=False)
    
    print("\n" + "="*80)
    print("   MIGRATION DES IMAGES MANQUANTES")
    print("="*80 + "\n")
    
    if not mongo_manager.connect():
        print("✗ Échec de connexion à MongoDB")
        return
    
    if not minio_manager.client:
        print("✗ Échec d'initialisation de MinIO")
        mongo_manager.disconnect()
        return
    
    try:
        # Trouver les images manquantes
        check_urls = not args.skip_url_check
        missing_images = find_missing_images_from_db(mongo_manager, check_urls=check_urls, verbose=args.verbose)
        
        if not missing_images:
            print("⚠️  Aucune image manquante trouvée")
            return
        
        # Confirmation
        if not dry_run:
            print("⚠️  Cette opération va copier les fichiers et mettre à jour la base de données.")
            print("    Appuyez sur Ctrl+C pour annuler ou attendez 5 secondes pour continuer...\n")
            time.sleep(5)
        
        # Migrer les images
        stats = migrate_missing_images(
            minio_manager,
            mongo_manager,
            missing_images,
            dry_run=dry_run,
            batch_size=args.batch_size
        )
        
    except KeyboardInterrupt:
        print("\n\n⚠️  Migration annulée par l'utilisateur")
    except Exception as e:
        print(f"✗ Erreur lors de l'exécution: {e}")
        import traceback
        traceback.print_exc()
    finally:
        mongo_manager.disconnect()


if __name__ == '__main__':
    main()

