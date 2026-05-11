#!/usr/bin/env python3
"""
Script pour migrer les utilisateurs et leurs produits de la base de test vers la production.

Base de données de test: wivroo
Base de données de production: wivroo-search
Les utilisateurs avec test: true sont EXCLUS de la migration (ne doivent pas être en production)

Usage:
    python migrate2production.py
"""

import os
import re
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError, DuplicateKeyError
from bson import ObjectId
from typing import List, Dict, Any, Optional, Tuple
import time
from copy import deepcopy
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
                                          'mongodb://root:wivroo-mongodb-admin@147.182.247.191:32017/?authSource=admin')

        if database_name is None:
            database_name = os.getenv('MONGO_DB', 'wivroo')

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

    def insert_one(self, collection_name: str, document: Dict) -> bool:
        """
        Insert a single document.

        Args:
            collection_name: Name of the collection
            document: Document to insert

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            collection = self.db[collection_name]
            result = collection.insert_one(document)
            return result.inserted_id is not None
        except DuplicateKeyError:
            print(f"⚠ Document avec _id {document.get('_id')} existe déjà")
            return False
        except Exception as e:
            print(f"✗ Erreur lors de l'insertion: {e}")
            return False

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

    def find_one(self, collection_name: str, query: Dict) -> Optional[Dict]:
        """
        Find a single document.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter

        Returns:
            dict: The matching document or None
        """
        try:
            collection = self.db[collection_name]
            return collection.find_one(query)
        except Exception as e:
            print(f"✗ Erreur lors de la recherche: {e}")
            return None

    def insert_many(self, collection_name: str, documents: List[Dict], ordered: bool = False) -> int:
        """
        Insert multiple documents.

        Args:
            collection_name: Name of the collection
            documents: List of documents to insert
            ordered: If False, continue inserting even if one fails

        Returns:
            int: Number of documents successfully inserted
        """
        try:
            collection = self.db[collection_name]
            result = collection.insert_many(documents, ordered=ordered)
            return len(result.inserted_ids)
        except Exception as e:
            print(f"✗ Erreur lors de l'insertion multiple: {e}")
            return 0


def replace_ip_and_http_to_https(url: str, cdn_domain: str = "cdn.wivroo.com") -> str:
    """
    Remplace l'adresse IP dans une URL par le domaine CDN et convertit http en https.

    Args:
        url: URL originale
        cdn_domain: Domaine CDN à utiliser (défaut: 'cdn.wivroo.com')

    Returns:
        str: URL avec le domaine CDN et https
    """
    if not url or not isinstance(url, str):
        return url
    
    # Pattern pour détecter les adresses IP dans les URLs
    ip_pattern = re.compile(r'(https?://)(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(:\d+)?/')
    
    # Remplacer l'IP par le CDN
    new_url = ip_pattern.sub(r'https://' + cdn_domain + '/', url)
    
    # Convertir http en https si ce n'est pas déjà fait
    if new_url.startswith('http://'):
        new_url = new_url.replace('http://', 'https://', 1)
    
    return new_url


def check_logo_availability(url: str, timeout: int = 5) -> Tuple[bool, Optional[str]]:
    """
    Vérifie si un logo est accessible via son URL.

    Args:
        url: URL du logo à vérifier
        timeout: Timeout en secondes pour la requête (défaut: 5)

    Returns:
        Tuple[bool, Optional[str]]: (is_available, error_message)
        - is_available: True si le logo est accessible, False sinon
        - error_message: Message d'erreur si non accessible, None sinon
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
                except Exception:
                    return False, f"Erreur HTTP {e.code}: {e.reason}"
            else:
                return False, f"Erreur HTTP {e.code}: {e.reason}"
                
    except urllib.error.URLError as e:
        return False, f"Erreur URL: {str(e.reason)}"
    except Exception as e:
        return False, f"Erreur: {str(e)}"


def prepare_user_for_migration(user: Dict, cdn_domain: str = "cdn.wivroo.com") -> Dict:
    """
    Prépare un utilisateur pour la migration en supprimant le champ 'test' et en mettant à jour le logo.

    Args:
        user: Document utilisateur de la base de test
        cdn_domain: Domaine CDN pour remplacer les IPs dans les logos

    Returns:
        dict: Document utilisateur préparé pour la production
    """
    user_copy = deepcopy(user)
    # Supprimer le champ 'test' car il n'est pas nécessaire en production
    user_copy.pop('test', None)
    
    # Traiter le champ logo si présent
    if 'logo' in user_copy and user_copy['logo']:
        original_logo = user_copy['logo']
        updated_logo = replace_ip_and_http_to_https(original_logo, cdn_domain)
        if updated_logo != original_logo:
            user_copy['logo'] = updated_logo
    
    return user_copy


def prepare_product_for_migration(product: Dict, user_id_mapping: Dict[ObjectId, ObjectId]) -> Dict:
    """
    Prépare un produit pour la migration en mettant à jour les références.

    Args:
        product: Document produit de la base de test
        user_id_mapping: Mapping des anciens IDs utilisateurs vers les nouveaux

    Returns:
        dict: Document produit préparé pour la production
    """
    product_copy = deepcopy(product)
    
    # Mettre à jour la référence partenaire si nécessaire
    if 'partenaire' in product_copy and product_copy['partenaire']:
        old_partenaire_id = product_copy['partenaire']
        if old_partenaire_id in user_id_mapping:
            product_copy['partenaire'] = user_id_mapping[old_partenaire_id]
    
    return product_copy


def migrate_user_to_production(
    test_manager: MongoDBManager,
    prod_manager: MongoDBManager,
    user: Dict,
    user_id_mapping: Dict[ObjectId, ObjectId]
) -> Tuple[bool, Optional[ObjectId]]:
    """
    Migre un utilisateur de la base de test vers la production.

    Args:
        test_manager: MongoDBManager pour la base de test
        prod_manager: MongoDBManager pour la base de production
        user: Document utilisateur à migrer
        user_id_mapping: Dictionnaire pour mapper les anciens IDs vers les nouveaux

    Returns:
        Tuple[bool, Optional[ObjectId]]: (success, new_user_id)
    """
    user_id = user['_id']
    
    # Vérifier si l'utilisateur existe déjà en production (par whatsapp_number)
    whatsapp_number = user.get('whatsapp_number')
    if whatsapp_number:
        existing_user = prod_manager.find_one('users', {'whatsapp_number': whatsapp_number})
        if existing_user:
            print(f"   ⚠ Utilisateur avec whatsapp_number {whatsapp_number} existe déjà en production")
            user_id_mapping[user_id] = existing_user['_id']
            return True, existing_user['_id']
    
    # Préparer l'utilisateur pour la migration
    user_doc = prepare_user_for_migration(user, cdn_domain="cdn.wivroo.com")
    
    # Vérifier si le logo a été mis à jour
    if 'logo' in user and user.get('logo') and user.get('logo') != user_doc.get('logo'):
        print(f"   🔄 Logo mis à jour: {user.get('logo')} → {user_doc.get('logo')}")
    
    # Insérer l'utilisateur en production
    success = prod_manager.insert_one('users', user_doc)
    
    if success:
        # Récupérer le nouvel ID (peut être le même si _id était préservé)
        new_user = prod_manager.find_one('users', {'whatsapp_number': whatsapp_number}) if whatsapp_number else None
        if new_user:
            new_user_id = new_user['_id']
            user_id_mapping[user_id] = new_user_id
            return True, new_user_id
        else:
            # Si _id était préservé, utiliser le même
            user_id_mapping[user_id] = user_id
            return True, user_id
    
    return False, None


def migrate_products_to_production(
    test_manager: MongoDBManager,
    prod_manager: MongoDBManager,
    user_id: ObjectId,
    user_id_mapping: Dict[ObjectId, ObjectId],
    batch_size: int = 50
) -> Tuple[int, int]:
    """
    Migre tous les produits d'un utilisateur vers la production.

    Args:
        test_manager: MongoDBManager pour la base de test
        prod_manager: MongoDBManager pour la base de production
        user_id: ID de l'utilisateur dans la base de test
        user_id_mapping: Dictionnaire pour mapper les anciens IDs vers les nouveaux
        batch_size: Nombre de produits à traiter par batch

    Returns:
        Tuple: (products_migrated: int, errors: int)
    """
    # Récupérer tous les produits de l'utilisateur
    products = test_manager.fetch_all('products', {'partenaire': user_id})
    
    if not products:
        return 0, 0
    
    products_migrated = 0
    errors = 0
    
    # Traiter les produits par batch
    for i in range(0, len(products), batch_size):
        batch = products[i:i + batch_size]
        batch_to_insert = []
        
        for product in batch:
            try:
                product_id = product['_id']
                
                # Vérifier si le produit existe déjà en production
                existing_product = prod_manager.find_one('products', {'_id': product_id})
                if existing_product:
                    print(f"      ⚠ Produit {product_id} existe déjà, ignoré")
                    continue
                
                # Préparer le produit pour la migration
                product_doc = prepare_product_for_migration(product, user_id_mapping)
                batch_to_insert.append(product_doc)
                
            except Exception as e:
                errors += 1
                print(f"      ✗ Erreur lors de la préparation du produit {product.get('_id', 'unknown')}: {e}")
        
        # Insérer le batch
        if batch_to_insert:
            inserted_count = prod_manager.insert_many('products', batch_to_insert, ordered=False)
            products_migrated += inserted_count
            if inserted_count > 0:
                print(f"      ✓ {inserted_count} produit(s) migré(s) dans ce batch")
    
    return products_migrated, errors


def migrate_test_users_to_production(
    test_manager: MongoDBManager,
    prod_manager: MongoDBManager,
    batch_size: int = 10
) -> Dict[str, Any]:
    """
    Migre tous les utilisateurs de test et leurs produits vers la production.

    Args:
        test_manager: MongoDBManager pour la base de test
        prod_manager: MongoDBManager pour la base de production
        batch_size: Nombre d'utilisateurs à traiter par batch

    Returns:
        dict: Statistiques de la migration
    """
    stats = {
        'users_migrated': 0,
        'users_skipped': 0,
        'users_failed': 0,
        'total_products_migrated': 0,
        'products_skipped': 0,
        'products_errors': 0,
        'total_errors': 0,
        'logos_updated': 0,
        'logos_checked': 0,
        'logos_accessible': 0,
        'logos_inaccessible': 0,
        'logos_errors': [],
        'users_by_type': {},
        'users_with_products': 0,
        'users_without_products': 0,
        'total_users_processed': 0
    }
    
    try:
        # Récupérer tous les utilisateurs SANS test: true (les utilisateurs avec test: true ne doivent pas être migrés)
        # Utiliser $ne pour exclure test: true ou $exists: false pour les utilisateurs sans le champ test
        test_users = test_manager.fetch_all('users', {
            '$or': [
                {'test': {'$ne': True}},
                {'test': {'$exists': False}}
            ]
        })
        
        print(f"\n📊 Trouvé {len(test_users)} utilisateur(s) à migrer (utilisateurs avec test: true exclus)\n")
        
        if len(test_users) == 0:
            print("⚠ Aucun utilisateur à migrer trouvé. Migration terminée.")
            return stats
        
        user_id_mapping: Dict[ObjectId, ObjectId] = {}
        
        for index, user in enumerate(test_users, 1):
            user_id = user['_id']
            whatsapp_number = user.get('whatsapp_number', 'N/A')
            user_type = user.get('user_type', 'N/A')
            
            # Compter par type
            if user_type not in stats['users_by_type']:
                stats['users_by_type'][user_type] = {'total': 0, 'migrated': 0, 'skipped': 0, 'failed': 0}
            stats['users_by_type'][user_type]['total'] += 1
            
            try:
                print(f"[{index}/{len(test_users)}] Traitement de l'utilisateur: {user_id}")
                print(f"   📱 WhatsApp: {whatsapp_number}, Type: {user_type}")
                
                # Vérifier si le logo sera mis à jour et tester son accessibilité
                original_logo = user.get('logo')
                if original_logo:
                    updated_logo = replace_ip_and_http_to_https(original_logo, "cdn.wivroo.com")
                    if updated_logo != original_logo:
                        stats['logos_updated'] += 1
                        # Vérifier l'accessibilité du logo transformé
                        stats['logos_checked'] += 1
                        is_available, error_msg = check_logo_availability(updated_logo)
                        if is_available:
                            stats['logos_accessible'] += 1
                            print(f"   ✓ Logo accessible: {updated_logo}")
                        else:
                            stats['logos_inaccessible'] += 1
                            stats['logos_errors'].append({
                                'user_id': str(user_id),
                                'whatsapp': whatsapp_number,
                                'logo_url': updated_logo,
                                'error': error_msg
                            })
                            print(f"   ⚠ Logo non accessible: {updated_logo} ({error_msg})")
                    elif updated_logo:
                        # Logo non transformé mais présent, vérifier quand même
                        stats['logos_checked'] += 1
                        is_available, error_msg = check_logo_availability(updated_logo)
                        if is_available:
                            stats['logos_accessible'] += 1
                        else:
                            stats['logos_inaccessible'] += 1
                            stats['logos_errors'].append({
                                'user_id': str(user_id),
                                'whatsapp': whatsapp_number,
                                'logo_url': updated_logo,
                                'error': error_msg
                            })
                            print(f"   ⚠ Logo non accessible: {updated_logo} ({error_msg})")
                
                # Migrer l'utilisateur
                success, new_user_id = migrate_user_to_production(
                    test_manager, prod_manager, user, user_id_mapping
                )
                
                if not success:
                    stats['total_errors'] += 1
                    stats['users_failed'] += 1
                    stats['users_by_type'][user_type]['failed'] += 1
                    print(f"   ✗ Échec de la migration de l'utilisateur {user_id}")
                    continue
                
                if new_user_id:
                    stats['users_migrated'] += 1
                    stats['users_by_type'][user_type]['migrated'] += 1
                    print(f"   ✓ Utilisateur migré (nouvel ID: {new_user_id})")
                    
                    # Compter les produits avant migration
                    products_count = test_manager.count_documents('products', {'partenaire': user_id})
                    
                    # Migrer les produits de cet utilisateur
                    print(f"   📦 Migration des produits...")
                    products_migrated, product_errors = migrate_products_to_production(
                        test_manager, prod_manager, user_id, user_id_mapping
                    )
                    
                    stats['total_products_migrated'] += products_migrated
                    stats['products_errors'] += product_errors
                    stats['total_errors'] += product_errors
                    
                    if products_migrated > 0:
                        stats['users_with_products'] += 1
                        print(f"   ✓ {products_migrated} produit(s) migré(s)")
                    else:
                        stats['users_without_products'] += 1
                        print(f"   ℹ Aucun produit à migrer pour cet utilisateur")
                    
                    # Compter les produits ignorés
                    if products_count > products_migrated:
                        stats['products_skipped'] += (products_count - products_migrated)
                else:
                    stats['users_skipped'] += 1
                    stats['users_by_type'][user_type]['skipped'] += 1
                    print(f"   ⚠ Utilisateur ignoré (déjà existant)")
                
                stats['total_users_processed'] += 1
                
            except Exception as e:
                stats['total_errors'] += 1
                stats['users_failed'] += 1
                stats['users_by_type'][user_type]['failed'] += 1
                print(f"   ✗ Erreur lors du traitement de l'utilisateur {user_id}: {e}")
                continue
            
            # Pause entre les batches
            if index % batch_size == 0:
                print(f"\n⏸ Traité {index} utilisateurs, pause de 1 seconde...\n")
                time.sleep(1)
        
        return stats
        
    except Exception as e:
        print(f"✗ Erreur lors de la migration: {e}")
        stats['total_errors'] += 1
        return stats


def display_migration_stats(
    stats: Dict[str, Any],
    test_manager: MongoDBManager,
    prod_manager: MongoDBManager
):
    """
    Affiche un rapport détaillé des statistiques de migration.

    Args:
        stats: Dictionnaire contenant les statistiques de migration
        test_manager: MongoDBManager pour la base de test
        prod_manager: MongoDBManager pour la base de production
    """
    print("\n" + "="*80)
    print("   📊 RAPPORT DÉTAILLÉ DE LA MIGRATION")
    print("="*80 + "\n")
    
    # Statistiques générales
    print("📈 STATISTIQUES GÉNÉRALES")
    print("-" * 80)
    print(f"   ✅ Utilisateurs migrés avec succès: {stats.get('users_migrated', 0)}")
    print(f"   ⚠️  Utilisateurs ignorés (déjà existants): {stats.get('users_skipped', 0)}")
    print(f"   ❌ Utilisateurs en échec: {stats.get('users_failed', 0)}")
    print(f"   📦 Produits migrés: {stats.get('total_products_migrated', 0)}")
    print(f"   ⏭️  Produits ignorés (déjà existants): {stats.get('products_skipped', 0)}")
    print(f"   🔄 Logos mis à jour (IP → CDN, http → https): {stats.get('logos_updated', 0)}")
    print(f"   ❌ Erreurs totales: {stats.get('total_errors', 0)}")
    print(f"   📊 Total utilisateurs traités: {stats.get('total_users_processed', 0)}")
    
    # Statistiques sur les logos
    logos_checked = stats.get('logos_checked', 0)
    if logos_checked > 0:
        logos_accessible = stats.get('logos_accessible', 0)
        logos_inaccessible = stats.get('logos_inaccessible', 0)
        accessible_pct = (logos_accessible / logos_checked * 100) if logos_checked > 0 else 0
        inaccessible_pct = (logos_inaccessible / logos_checked * 100) if logos_checked > 0 else 0
        print(f"\n   🖼️  STATISTIQUES DES LOGOS")
        print(f"      Logos vérifiés: {logos_checked}")
        print(f"      Logos accessibles: {logos_accessible} ({accessible_pct:.1f}%)")
        print(f"      Logos non accessibles: {logos_inaccessible} ({inaccessible_pct:.1f}%)")
        
        # Afficher les erreurs de logos si présentes
        logos_errors = stats.get('logos_errors', [])
        if logos_errors:
            print(f"\n      ⚠️  Logos non accessibles (max 10 premiers):")
            for idx, error_info in enumerate(logos_errors[:10], 1):
                print(f"         [{idx}] User: {error_info.get('whatsapp', 'N/A')}")
                print(f"             URL: {error_info.get('logo_url', 'N/A')}")
                print(f"             Erreur: {error_info.get('error', 'N/A')}")
            if len(logos_errors) > 10:
                print(f"         ... et {len(logos_errors) - 10} autre(s) logo(s) non accessible(s)")
    
    # Taux de succès
    total_users = stats.get('users_migrated', 0) + stats.get('users_skipped', 0) + stats.get('users_failed', 0)
    if total_users > 0:
        success_rate = (stats.get('users_migrated', 0) / total_users) * 100
        print(f"\n   📈 Taux de succès: {success_rate:.1f}%")
    
    # Statistiques par type d'utilisateur
    if stats.get('users_by_type'):
        print("\n👥 STATISTIQUES PAR TYPE D'UTILISATEUR")
        print("-" * 80)
        for user_type, type_stats in stats['users_by_type'].items():
            print(f"\n   Type: {user_type}")
            print(f"      Total: {type_stats.get('total', 0)}")
            print(f"      Migrés: {type_stats.get('migrated', 0)}")
            print(f"      Ignorés: {type_stats.get('skipped', 0)}")
            print(f"      Échecs: {type_stats.get('failed', 0)}")
    
    # Statistiques sur les produits
    print("\n📦 STATISTIQUES SUR LES PRODUITS")
    print("-" * 80)
    print(f"   Utilisateurs avec produits: {stats.get('users_with_products', 0)}")
    print(f"   Utilisateurs sans produits: {stats.get('users_without_products', 0)}")
    print(f"   Produits migrés: {stats.get('total_products_migrated', 0)}")
    print(f"   Erreurs produits: {stats.get('products_errors', 0)}")
    
    # Statistiques des bases de données
    try:
        print("\n🗄️  STATISTIQUES DES BASES DE DONNÉES")
        print("-" * 80)
        
        # Base de test
        test_users_count = test_manager.count_documents('users', {'test': True})
        users_to_migrate_count = test_manager.count_documents('users', {
            '$or': [
                {'test': {'$ne': True}},
                {'test': {'$exists': False}}
            ]
        })
        test_products_count = test_manager.count_documents('products', {})
        print(f"\n   Base de TEST (wivroo):")
        print(f"      Utilisateurs à migrer: {users_to_migrate_count}")
        print(f"      Utilisateurs de test (exclus): {test_users_count}")
        print(f"      Total produits: {test_products_count}")
        
        # Base de production
        prod_users_count = prod_manager.count_documents('users', {})
        prod_products_count = prod_manager.count_documents('products', {})
        print(f"\n   Base de PRODUCTION (wivroo-search):")
        print(f"      Total utilisateurs: {prod_users_count}")
        print(f"      Total produits: {prod_products_count}")
        
        # Comparaison
        print(f"\n   📊 Comparaison:")
        print(f"      Utilisateurs ajoutés: {stats.get('users_migrated', 0)}")
        print(f"      Produits ajoutés: {stats.get('total_products_migrated', 0)}")
        
    except Exception as e:
        print(f"   ⚠️  Erreur lors de la récupération des statistiques DB: {e}")
    
    # Résumé final
    print("\n" + "="*80)
    print("   ✅ MIGRATION VERS PRODUCTION TERMINÉE!")
    print("="*80)
    
    if stats.get('total_errors', 0) == 0:
        print("\n   🎉 Toutes les migrations ont réussi sans erreur!")
    else:
        print(f"\n   ⚠️  {stats.get('total_errors', 0)} erreur(s) détectée(s) pendant la migration")
    
    print("="*80 + "\n")


def inspect_users_to_migrate(test_manager: MongoDBManager):
    """
    Inspecte les utilisateurs de test pour afficher des statistiques.

    Args:
        test_manager: MongoDBManager pour la base de test
    """
    print("\n🔍 Inspection des utilisateurs à migrer...\n")
    
    # Utilisateurs à migrer (sans test: true)
    users_to_migrate = test_manager.fetch_all('users', {
        '$or': [
            {'test': {'$ne': True}},
            {'test': {'$exists': False}}
        ]
    })
    
    # Utilisateurs de test (avec test: true) - exclus de la migration
    test_users = test_manager.fetch_all('users', {'test': True})
    
    if not users_to_migrate:
        print("✗ Aucun utilisateur à migrer trouvé")
        return
    
    print(f"📊 Statistiques:")
    print(f"   - Total utilisateurs à migrer: {len(users_to_migrate)}")
    print(f"   - Utilisateurs de test exclus (test: true): {len(test_users)}")
    
    # Compter les produits par utilisateur
    total_products = 0
    users_with_products = 0
    
    for user in users_to_migrate:
        user_id = user['_id']
        products_count = test_manager.count_documents('products', {'partenaire': user_id})
        total_products += products_count
        if products_count > 0:
            users_with_products += 1
    
    print(f"   - Utilisateurs avec produits: {users_with_products}")
    print(f"   - Total produits à migrer: {total_products}")
    
    # Afficher un exemple d'utilisateur
    if users_to_migrate:
        sample_user = users_to_migrate[0]
        print(f"\n📋 Exemple d'utilisateur à migrer:")
        print(f"   - ID: {sample_user.get('_id')}")
        print(f"   - WhatsApp: {sample_user.get('whatsapp_number', 'N/A')}")
        print(f"   - Type: {sample_user.get('user_type', 'N/A')}")
        print(f"   - Test: {sample_user.get('test', 'Non défini')}")
    
    print()


def main():
    """
    Fonction principale - migre les utilisateurs de test et leurs produits vers la production.
    """
    # Initialiser les managers pour les deux bases de données
    test_manager = MongoDBManager(database_name='wivroo')
    prod_manager = MongoDBManager(database_name='wivroo-search')
    
    # Se connecter aux deux bases de données
    print("\n" + "="*60)
    print("   CONNEXION AUX BASES DE DONNÉES")
    print("="*60 + "\n")
    
    if not test_manager.connect():
        print("✗ Échec de connexion à la base de test (wivroo)")
        return
    
    if not prod_manager.connect():
        print("✗ Échec de connexion à la base de production (wivroo-search)")
        test_manager.disconnect()
        return
    
    try:
        print("\n" + "="*60)
        print("   WIVROO MIGRATION - TEST VERS PRODUCTION")
        print("="*60 + "\n")
        
        # Étape 1: Inspecter les utilisateurs à migrer
        inspect_users_to_migrate(test_manager)
        
        # Étape 2: Confirmation avant de procéder
        print("⚠️  Cette opération va migrer les utilisateurs (sans test: true)")
        print("    et leurs produits vers la base de données de production.")
        print("    Les utilisateurs avec test: true seront EXCLUS de la migration.")
        print("    Appuyez sur Ctrl+C pour annuler ou attendez 5 secondes pour continuer...\n")
        time.sleep(5)
        
        # Étape 3: Migrer les utilisateurs et leurs produits
        print("🚀 Démarrage de la migration...")
        print("-" * 60)
        stats = migrate_test_users_to_production(test_manager, prod_manager, batch_size=10)
        
        # Étape 4: Afficher les statistiques détaillées
        display_migration_stats(stats, test_manager, prod_manager)
        
    except KeyboardInterrupt:
        print("\n\n⚠️  Migration annulée par l'utilisateur")
    except Exception as e:
        print(f"✗ Erreur lors de l'exécution: {e}")
        import traceback
        traceback.print_exc()
    finally:
        test_manager.disconnect()
        prod_manager.disconnect()


if __name__ == '__main__':
    main()

