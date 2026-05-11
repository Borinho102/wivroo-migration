#!/usr/bin/env python3
"""
Script pour vérifier si tous les produits sont liés à un utilisateur existant
et option pour supprimer les produits orphelins.

Base de données: wivroo-search (production)

Usage:
    python check_products_users_links.py [--remove-orphans] [--dry-run] [--batch-size N]
"""

import os
import argparse
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError
from bson import ObjectId
from typing import List, Dict, Any, Optional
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

    def find_one(self, collection_name: str, query: Dict) -> Optional[Dict]:
        """Find a single document."""
        try:
            collection = self.db[collection_name]
            return collection.find_one(query)
        except Exception as e:
            print(f"✗ Erreur lors de la recherche: {e}")
            return None

    def delete_one(self, collection_name: str, query: Dict) -> bool:
        """Delete a single document."""
        try:
            collection = self.db[collection_name]
            result = collection.delete_one(query)
            return result.deleted_count > 0
        except Exception as e:
            print(f"✗ Erreur lors de la suppression: {e}")
            return False

    def delete_many(self, collection_name: str, query: Dict) -> int:
        """Delete multiple documents."""
        try:
            collection = self.db[collection_name]
            result = collection.delete_many(query)
            return result.deleted_count
        except Exception as e:
            print(f"✗ Erreur lors de la suppression: {e}")
            return 0


def check_products_users_links(
    manager: MongoDBManager,
    batch_size: int = 50
) -> Dict[str, Any]:
    """
    Vérifie si tous les produits sont liés à un utilisateur existant.

    Args:
        manager: MongoDBManager instance
        batch_size: Nombre de produits à traiter avant d'afficher la progression

    Returns:
        dict: Statistiques sur les liens produits-utilisateurs
    """
    print("\n" + "="*80)
    print("   🔍 VÉRIFICATION DES LIENS PRODUITS-UTILISATEURS")
    print("="*80 + "\n")
    
    # Récupérer tous les produits
    print("📦 Récupération des produits...")
    products = manager.fetch_all('products')
    print(f"✓ {len(products)} produits récupérés\n")
    
    stats = {
        'total_products': len(products),
        'products_with_partenaire': 0,
        'products_without_partenaire': 0,
        'products_linked_to_existing_user': 0,
        'products_linked_to_missing_user': 0,
        'orphan_products': [],
        'products_with_invalid_partenaire': 0
    }
    
    print("🔄 Vérification en cours...\n")
    
    for index, product in enumerate(products, 1):
        product_id = str(product.get('_id', 'unknown'))
        product_name = product.get('name', 'N/A')
        partenaire_id = product.get('partenaire')
        
        if not partenaire_id:
            stats['products_without_partenaire'] += 1
            stats['orphan_products'].append({
                'product_id': product_id,
                'product_name': product_name,
                'reason': 'Pas de champ partenaire'
            })
            continue
        
        stats['products_with_partenaire'] += 1
        
        # Vérifier si l'utilisateur existe
        try:
            user = manager.find_one('users', {'_id': ObjectId(partenaire_id)})
            
            if user:
                stats['products_linked_to_existing_user'] += 1
            else:
                stats['products_linked_to_missing_user'] += 1
                stats['orphan_products'].append({
                    'product_id': product_id,
                    'product_name': product_name,
                    'partenaire_id': str(partenaire_id),
                    'reason': f'Utilisateur {partenaire_id} n\'existe pas'
                })
        except Exception as e:
            stats['products_with_invalid_partenaire'] += 1
            stats['orphan_products'].append({
                'product_id': product_id,
                'product_name': product_name,
                'partenaire_id': str(partenaire_id) if partenaire_id else 'N/A',
                'reason': f'ID partenaire invalide: {str(e)}'
            })
        
        # Afficher la progression
        if index % batch_size == 0:
            progress = (index / len(products)) * 100
            print(f"   ⏳ Progression: {index}/{len(products)} ({progress:.1f}%)")
            print(f"      Produits orphelins trouvés: {len(stats['orphan_products'])}\n")
            time.sleep(0.1)
    
    return stats


def display_stats(stats: Dict[str, Any]):
    """
    Affiche un rapport détaillé des statistiques.

    Args:
        stats: Dictionnaire contenant les statistiques
    """
    print("\n" + "="*80)
    print("   📊 RAPPORT DÉTAILLÉ")
    print("="*80 + "\n")
    
    print("📦 STATISTIQUES GÉNÉRALES")
    print("-" * 80)
    print(f"   Total produits: {stats.get('total_products', 0)}")
    print(f"   Produits avec partenaire: {stats.get('products_with_partenaire', 0)}")
    print(f"   Produits sans partenaire: {stats.get('products_without_partenaire', 0)}")
    print(f"   Produits liés à un utilisateur existant: {stats.get('products_linked_to_existing_user', 0)}")
    print(f"   Produits liés à un utilisateur manquant: {stats.get('products_linked_to_missing_user', 0)}")
    print(f"   Produits avec partenaire invalide: {stats.get('products_with_invalid_partenaire', 0)}")
    
    orphan_count = len(stats.get('orphan_products', []))
    print(f"\n   ⚠️  Produits orphelins (à supprimer): {orphan_count}")
    
    if orphan_count > 0:
        print(f"\n   📋 Détails des produits orphelins (max 20 premiers):")
        for idx, orphan in enumerate(stats['orphan_products'][:20], 1):
            print(f"      [{idx}] Produit: {orphan.get('product_name', 'N/A')} (ID: {orphan.get('product_id', 'N/A')})")
            print(f"          Raison: {orphan.get('reason', 'N/A')}")
            if 'partenaire_id' in orphan:
                print(f"          Partenaire ID: {orphan.get('partenaire_id', 'N/A')}")
        
        if orphan_count > 20:
            print(f"      ... et {orphan_count - 20} autre(s) produit(s) orphelin(s)")
    
    print("="*80 + "\n")


def remove_orphan_products(
    manager: MongoDBManager,
    orphan_products: List[Dict[str, Any]],
    dry_run: bool = True,
    batch_size: int = 50
) -> Dict[str, Any]:
    """
    Supprime les produits orphelins.

    Args:
        manager: MongoDBManager instance
        orphan_products: Liste des produits orphelins à supprimer
        dry_run: Si True, mode test sans modifications réelles
        batch_size: Nombre de produits à traiter avant pause

    Returns:
        dict: Statistiques sur les suppressions
    """
    mode_text = "🧪 MODE TEST (DRY RUN)" if dry_run else "🔴 MODE RÉEL"
    print("\n" + "="*80)
    print(f"   🗑️  SUPPRESSION DES PRODUITS ORPHELINS - {mode_text}")
    print("="*80 + "\n")
    
    if dry_run:
        print("   ℹ️  Aucune suppression ne sera effectuée (mode test)")
    else:
        print("   ⚠️  Les produits seront supprimés de la base de données!")
    print()
    
    stats = {
        'total_orphans': len(orphan_products),
        'deleted': 0,
        'failed': 0,
        'errors': []
    }
    
    print(f"📦 Suppression de {len(orphan_products)} produit(s) orphelin(s)...\n")
    
    for index, orphan in enumerate(orphan_products, 1):
        product_id = orphan.get('product_id')
        product_name = orphan.get('product_name', 'N/A')
        
        print(f"[{index}/{len(orphan_products)}] Produit: {product_name} (ID: {product_id})")
        print(f"   Raison: {orphan.get('reason', 'N/A')}")
        
        if not dry_run:
            try:
                success = manager.delete_one('products', {'_id': ObjectId(product_id)})
                if success:
                    stats['deleted'] += 1
                    print(f"   ✓ Supprimé")
                else:
                    stats['failed'] += 1
                    stats['errors'].append({
                        'product_id': product_id,
                        'product_name': product_name,
                        'error': 'Échec de la suppression'
                    })
                    print(f"   ✗ Échec de la suppression")
            except Exception as e:
                stats['failed'] += 1
                stats['errors'].append({
                    'product_id': product_id,
                    'product_name': product_name,
                    'error': str(e)
                })
                print(f"   ✗ Erreur: {e}")
        else:
            stats['deleted'] += 1
            print(f"   ✓ [TEST] Serait supprimé")
        
        # Pause entre les batches
        if index % batch_size == 0:
            print(f"\n⏸ Traité {index} produits, pause de 1 seconde...\n")
            time.sleep(1)
    
    # Afficher les résultats
    print("\n" + "="*80)
    print("   📊 RÉSULTATS DE LA SUPPRESSION")
    print("="*80)
    print(f"   Total produits orphelins: {stats['total_orphans']}")
    print(f"   Produits supprimés: {stats['deleted']}")
    print(f"   Échecs: {stats['failed']}")
    
    if stats['errors']:
        print(f"\n   ⚠️  Erreurs ({len(stats['errors'])}):")
        for error in stats['errors'][:10]:
            print(f"      Produit: {error.get('product_name', 'N/A')} (ID: {error.get('product_id', 'N/A')})")
            print(f"      Erreur: {error.get('error', 'N/A')}")
        if len(stats['errors']) > 10:
            print(f"      ... et {len(stats['errors']) - 10} autre(s) erreur(s)")
    
    if dry_run:
        print("\n   ⚠️  MODE TEST - Aucune suppression n'a été effectuée")
        print("   Pour supprimer réellement, exécutez avec --remove-orphans --apply")
    else:
        print("\n   ✅ Suppression terminée!")
    
    print("="*80 + "\n")
    
    return stats


def main():
    """Fonction principale."""
    parser = argparse.ArgumentParser(
        description='Vérifie si tous les produits sont liés à un utilisateur existant'
    )
    parser.add_argument(
        '--remove-orphans',
        action='store_true',
        help='Supprimer les produits orphelins'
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
        help='Appliquer les suppressions (désactive --dry-run, nécessite --remove-orphans)'
    )
    parser.add_argument(
        '--batch-size',
        type=int,
        default=50,
        help='Nombre de produits à traiter avant d\'afficher la progression (défaut: 50)'
    )
    
    args = parser.parse_args()
    
    # Initialiser le manager MongoDB
    manager = MongoDBManager(database_name='wivroo-search')
    
    print("\n" + "="*80)
    print("   VÉRIFICATION DES LIENS PRODUITS-UTILISATEURS")
    print("="*80 + "\n")
    
    if not manager.connect():
        print("✗ Échec de connexion à la base de données")
        return
    
    try:
        # Étape 1: Vérifier les liens
        stats = check_products_users_links(manager, batch_size=args.batch_size)
        
        # Étape 2: Afficher les statistiques
        display_stats(stats)
        
        # Étape 3: Supprimer les produits orphelins si demandé
        orphan_products = stats.get('orphan_products', [])
        
        if args.remove_orphans and orphan_products:
            dry_run = not args.apply
            
            if not dry_run:
                print("⚠️  Cette opération va supprimer les produits orphelins de la base de données.")
                print("    Appuyez sur Ctrl+C pour annuler ou attendez 5 secondes pour continuer...\n")
                time.sleep(5)
            
            remove_orphan_products(
                manager,
                orphan_products,
                dry_run=dry_run,
                batch_size=args.batch_size
            )
        elif args.remove_orphans and not orphan_products:
            print("ℹ️  Aucun produit orphelin à supprimer")
        elif orphan_products:
            print("💡 Pour supprimer les produits orphelins, exécutez avec:")
            print("   python check_products_users_links.py --remove-orphans --apply")
        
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

