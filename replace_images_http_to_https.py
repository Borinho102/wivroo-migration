#!/usr/bin/env python3
"""
Script pour remplacer tous les liens d'images http par https dans la collection products.

Base de données: wivroo-search (production)

Usage:
    python replace_images_http_to_https.py [--dry-run] [--batch-size N] [--apply]
"""

import os
import argparse
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError
from bson import ObjectId
from typing import List, Dict, Any
import time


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
                                          'mongodb://root:wivroo-mongodb-admin@147.182.247.191:32017/?authSource=admin')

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


def replace_http_with_https(url: str) -> str:
    """
    Remplace http:// par https:// dans une URL.

    Args:
        url: URL à modifier

    Returns:
        str: URL modifiée
    """
    if not url or not isinstance(url, str):
        return url
    
    # Remplacer http:// par https://
    if url.startswith('http://'):
        return url.replace('http://', 'https://', 1)
    
    return url


def replace_images_http_to_https(
    manager: MongoDBManager,
    dry_run: bool = True,
    batch_size: int = 50
) -> Dict[str, Any]:
    """
    Remplace tous les liens d'images http par https dans la collection products.

    Args:
        manager: MongoDBManager instance
        dry_run: Si True, mode test sans modifications réelles
        batch_size: Nombre de produits à traiter avant d'afficher la progression

    Returns:
        dict: Statistiques sur les remplacements
    """
    mode_text = "🧪 MODE TEST (DRY RUN)" if dry_run else "🔴 MODE RÉEL"
    print("\n" + "="*80)
    print(f"   🔄 REMPLACEMENT HTTP → HTTPS DANS LES IMAGES DE PRODUITS - {mode_text}")
    print("="*80 + "\n")
    
    if dry_run:
        print("   ℹ️  Aucune modification ne sera appliquée (mode test)")
    else:
        print("   ⚠️  Les modifications seront appliquées en base de données!")
    print()
    
    stats = {
        'total_products': 0,
        'products_with_images': 0,
        'products_updated': 0,
        'total_images_updated': 0,
        'total_images': 0,
        'errors': 0
    }
    
    # Récupérer tous les produits
    print("📦 Récupération des produits...")
    products = manager.fetch_all('products')
    stats['total_products'] = len(products)
    print(f"✓ {len(products)} produits récupérés\n")
    
    print("🔄 Traitement en cours...\n")
    
    for index, product in enumerate(products, 1):
        product_id = product.get('_id')
        product_name = product.get('name', 'N/A')
        images = product.get('images', [])
        
        if not images:
            continue
        
        stats['products_with_images'] += 1
        stats['total_images'] += len(images)
        
        updated_images = []
        has_changes = False
        
        for image_url in images:
            if not image_url:
                updated_images.append(image_url)
                continue
            
            new_url = replace_http_with_https(image_url)
            updated_images.append(new_url)
            
            if new_url != image_url:
                has_changes = True
                stats['total_images_updated'] += 1
        
        if has_changes:
            if not dry_run:
                success = manager.update_one(
                    'products',
                    {'_id': product_id},
                    {'$set': {'images': updated_images}}
                )
                if success:
                    stats['products_updated'] += 1
                    if index <= 5:  # Afficher les 5 premiers exemples
                        print(f"   ✓ [{index}] Produit mis à jour: {product_name}")
                        print(f"      Images mises à jour: {sum(1 for old, new in zip(images, updated_images) if old != new)}")
                else:
                    stats['errors'] += 1
                    print(f"   ✗ Erreur lors de la mise à jour du produit {product_id}")
            else:
                stats['products_updated'] += 1
                if index <= 5:  # Afficher les 5 premiers exemples
                    print(f"   ✓ [TEST] Produit serait mis à jour: {product_name}")
                    print(f"      Images qui seraient mises à jour: {sum(1 for old, new in zip(images, updated_images) if old != new)}")
        
        # Afficher la progression
        if index % batch_size == 0:
            progress = (index / len(products)) * 100
            print(f"   ⏳ Progression: {index}/{len(products)} ({progress:.1f}%)")
            print(f"      Produits mis à jour: {stats['products_updated']}")
            print(f"      Images mises à jour: {stats['total_images_updated']}\n")
            time.sleep(0.1)  # Petite pause pour ne pas surcharger
    
    # Afficher les résultats
    print("\n" + "="*80)
    print("   📊 RÉSULTATS DU REMPLACEMENT")
    print("="*80)
    print(f"   Total produits: {stats['total_products']}")
    print(f"   Produits avec images: {stats['products_with_images']}")
    print(f"   Produits mis à jour: {stats['products_updated']}")
    print(f"   Total images: {stats['total_images']}")
    print(f"   Images mises à jour: {stats['total_images_updated']}")
    print(f"   Erreurs: {stats['errors']}")
    
    if dry_run:
        print("\n   ⚠️  MODE TEST - Aucune modification n'a été appliquée")
        print("   Pour appliquer les changements, exécutez avec --apply")
    else:
        print("\n   ✅ Modifications appliquées avec succès!")
    
    print("="*80 + "\n")
    
    return stats


def main():
    """Fonction principale."""
    parser = argparse.ArgumentParser(
        description='Remplace tous les liens d\'images http par https dans la collection products'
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
        default=50,
        help='Nombre de produits à traiter avant d\'afficher la progression (défaut: 50)'
    )
    
    args = parser.parse_args()
    
    dry_run = not args.apply
    
    # Initialiser le manager MongoDB
    manager = MongoDBManager(database_name='wivroo-search')
    
    print("\n" + "="*80)
    print("   REMPLACEMENT HTTP → HTTPS DANS LES IMAGES DE PRODUITS")
    print("="*80 + "\n")
    
    if not manager.connect():
        print("✗ Échec de connexion à la base de données")
        return
    
    try:
        # Confirmation avant de procéder
        if not dry_run:
            print("⚠️  Cette opération va remplacer tous les liens http:// par https://")
            print("    dans les images de produits de la base de données.")
            print("    Appuyez sur Ctrl+C pour annuler ou attendez 5 secondes pour continuer...\n")
            time.sleep(5)
        
        # Remplacer les URLs
        stats = replace_images_http_to_https(
            manager,
            dry_run=dry_run,
            batch_size=args.batch_size
        )
        
    except KeyboardInterrupt:
        print("\n\n⚠️  Opération annulée par l'utilisateur")
    except Exception as e:
        print(f"✗ Erreur lors de l'exécution: {e}")
        import traceback
        traceback.print_exc()
    finally:
        manager.disconnect()


if __name__ == '__main__':
    main()

