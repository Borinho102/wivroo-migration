#!/usr/bin/env python3
"""
Script pour analyser et remplacer les adresses IP dans les images/vidéos par cdn.wivroo.com.
"""

import os
import re
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError
from bson import ObjectId
from typing import List, Dict, Any
import json
from datetime import datetime
import time


class MongoDBReader:
    """
    Classe pour se connecter à MongoDB et récupérer les documents.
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
        if self.client:
            self.client.close()
            print("✓ Déconnecté de MongoDB")

    def fetch_all(self, collection_name: str, query: Dict = None) -> List[Dict]:
        if query is None:
            query = {}
        collection = self.db[collection_name]
        return list(collection.find(query))

    def update_one(self, collection_name: str, query: Dict, update: Dict) -> bool:
        """
        Met à jour un document.
        
        Args:
            collection_name: Nom de la collection
            query: Filtre MongoDB pour trouver le document
            update: Opérations de mise à jour à appliquer
            
        Returns:
            bool: True si succès, False sinon
        """
        try:
            collection = self.db[collection_name]
            result = collection.update_one(query, update)
            return result.modified_count > 0 or result.matched_count > 0
        except Exception as e:
            print(f"✗ Erreur lors de la mise à jour: {e}")
            return False


def analyze_products_with_ip(reader: MongoDBReader, export_json: bool = False, export_csv: bool = False):
    """
    Analyse tous les produits et liste ceux contenant des URLs avec IP.
    
    Args:
        reader: Instance MongoDBReader
        export_json: Si True, exporte les résultats en JSON
        export_csv: Si True, exporte les résultats en CSV
    """
    try:
        # Pattern pour détecter les adresses IP dans les URLs
        ip_pattern = re.compile(r'https?://(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(:\d+)?/')
        
        print("\n" + "="*80)
        print("   🔍 ANALYSE DES PRODUITS AVEC IMAGES/VIDÉOS CONTENANT DES ADRESSES IP")
        print("="*80 + "\n")
        
        # Récupérer tous les produits
        print("📦 Récupération des produits...")
        products = reader.fetch_all('products')
        print(f"✓ {len(products)} produits récupérés\n")
        
        # Listes pour stocker les résultats
        products_with_ip = []
        all_ip_addresses = set()
        
        # Analyser chaque produit
        print("🔍 Analyse en cours...\n")
        for product in products:
            product_id = str(product['_id'])
            product_info = {
                'product_id': product_id,
                'partenaire': product.get('partenaire', 'N/A'),
                'name': product.get('name', 'N/A'),
                'ip_images': [],
                'ip_videos': [],
                'all_images': [],
                'all_videos': []
            }
            
            has_ip = False
            
            # Vérifier les images
            if 'images' in product and product['images']:
                for image_url in product['images']:
                    if image_url:
                        product_info['all_images'].append(str(image_url))
                        match = ip_pattern.search(str(image_url))
                        if match:
                            has_ip = True
                            ip_address = match.group(1)
                            port = match.group(2) if match.group(2) else ''
                            all_ip_addresses.add(f"{ip_address}{port}")
                            product_info['ip_images'].append({
                                'url': str(image_url),
                                'ip': ip_address,
                                'port': port.replace(':', '') if port else 'N/A'
                            })
            
            # Vérifier la vidéo
            if 'video' in product and product['video']:
                video_url = str(product['video'])
                product_info['all_videos'].append(video_url)
                match = ip_pattern.search(video_url)
                if match:
                    has_ip = True
                    ip_address = match.group(1)
                    port = match.group(2) if match.group(2) else ''
                    all_ip_addresses.add(f"{ip_address}{port}")
                    product_info['ip_videos'].append({
                        'url': video_url,
                        'ip': ip_address,
                        'port': port.replace(':', '') if port else 'N/A'
                    })
            
            # Si le produit contient des IPs, l'ajouter à la liste
            if has_ip:
                products_with_ip.append(product_info)
        
        # Afficher les résultats
        print("="*80)
        print("   📊 RÉSULTATS DE L'ANALYSE")
        print("="*80 + "\n")
        
        print(f"📦 Total des produits: {len(products)}")
        print(f"⚠️  Produits avec IP: {len(products_with_ip)}")
        print(f"🌐 Adresses IP uniques trouvées: {len(all_ip_addresses)}")
        
        if all_ip_addresses:
            print(f"\n📍 Liste des adresses IP trouvées:")
            for ip in sorted(all_ip_addresses):
                print(f"   • {ip}")
        
        # Afficher les détails des produits
        if products_with_ip:
            print(f"\n" + "="*80)
            print("   📋 DÉTAILS DES PRODUITS AVEC ADRESSES IP")
            print("="*80 + "\n")
            
            for idx, product in enumerate(products_with_ip, 1):
                print(f"\n[{idx}/{len(products_with_ip)}] Produit: {product['product_id']}")
                print("-" * 80)
                print(f"   Nom: {product['name']}")
                print(f"   Partenaire: {product['partenaire']}")
                
                # Images avec IP
                if product['ip_images']:
                    print(f"\n   🖼️  Images avec IP ({len(product['ip_images'])}):")
                    for img in product['ip_images']:
                        print(f"      • IP: {img['ip']}:{img['port']}")
                        print(f"        URL: {img['url']}")
                
                # Vidéos avec IP
                if product['ip_videos']:
                    print(f"\n   🎥 Vidéos avec IP ({len(product['ip_videos'])}):")
                    for vid in product['ip_videos']:
                        print(f"      • IP: {vid['ip']}:{vid['port']}")
                        print(f"        URL: {vid['url']}")
                
                # Toutes les images (pour référence)
                if product['all_images']:
                    print(f"\n   📸 Total images: {len(product['all_images'])}")
                
                # Toutes les vidéos (pour référence)
                if product['all_videos']:
                    print(f"   🎬 Total vidéos: {len(product['all_videos'])}")
        
        # Exporter en JSON si demandé
        if export_json:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            json_filename = f"products_with_ip_{timestamp}.json"
            
            export_data = {
                'timestamp': timestamp,
                'summary': {
                    'total_products': len(products),
                    'products_with_ip': len(products_with_ip),
                    'unique_ip_addresses': list(sorted(all_ip_addresses))
                },
                'products': products_with_ip
            }
            
            with open(json_filename, 'w', encoding='utf-8') as f:
                json.dump(export_data, f, ensure_ascii=False, indent=2)
            
            print(f"\n✅ Données exportées en JSON: {json_filename}")
        
        # Exporter en CSV si demandé
        if export_csv:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            csv_filename = f"products_with_ip_{timestamp}.csv"
            
            with open(csv_filename, 'w', encoding='utf-8') as f:
                # En-têtes
                f.write("Product ID,Name,Partenaire,Type,URL,IP Address,Port\n")
                
                # Données
                for product in products_with_ip:
                    for img in product['ip_images']:
                        f.write(f'"{product["product_id"]}","{product["name"]}","{product["partenaire"]}","image","{img["url"]}","{img["ip"]}","{img["port"]}"\n')
                    
                    for vid in product['ip_videos']:
                        f.write(f'"{product["product_id"]}","{product["name"]}","{product["partenaire"]}","video","{vid["url"]}","{vid["ip"]}","{vid["port"]}"\n')
            
            print(f"✅ Données exportées en CSV: {csv_filename}")
        
        print("\n" + "="*80 + "\n")
        
        return {
            'total_products': len(products),
            'products_with_ip': len(products_with_ip),
            'unique_ips': list(sorted(all_ip_addresses)),
            'details': products_with_ip
        }
        
    except Exception as e:
        print(f"✗ Erreur lors de l'analyse: {e}")
        import traceback
        traceback.print_exc()
        return None


def replace_ip_with_cdn(reader: MongoDBReader, target_cdn: str = "cdn.wivroo.com", 
                        dry_run: bool = True, batch_size: int = 50):
    """
    Remplace les adresses IP dans les URLs par le domaine CDN.
    
    Args:
        reader: Instance MongoDBReader
        target_cdn: Domaine CDN cible (défaut: 'cdn.wivroo.com')
        dry_run: Si True, mode test sans modifications réelles
        batch_size: Nombre de produits à traiter par batch
        
    Returns:
        dict: Statistiques des remplacements
    """
    try:
        # Pattern pour détecter les adresses IP dans les URLs
        ip_pattern = re.compile(r'(https?://)(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(:\d+)?/')
        
        mode_text = "🧪 MODE TEST (DRY RUN)" if dry_run else "🔴 MODE RÉEL"
        print("\n" + "="*80)
        print(f"   🔄 REMPLACEMENT DES ADRESSES IP PAR CDN - {mode_text}")
        print("="*80 + "\n")
        print(f"   🌐 CDN cible: {target_cdn}")
        
        if dry_run:
            print(f"   ℹ️  Aucune modification ne sera appliquée (mode test)")
        else:
            print(f"   ⚠️  Les modifications seront appliquées en base de données!")
        
        print()
        
        # Récupérer tous les produits
        print("📦 Récupération des produits...")
        products = reader.fetch_all('products')
        print(f"✓ {len(products)} produits récupérés\n")
        
        stats = {
            'total_products': len(products),
            'products_analyzed': 0,
            'products_updated': 0,
            'images_replaced': 0,
            'videos_replaced': 0,
            'errors': 0,
            'ip_addresses_found': set()
        }
        
        print("🔄 Traitement en cours...\n")
        
        for index, product in enumerate(products, 1):
            product_id = str(product['_id'])
            stats['products_analyzed'] += 1
            updates = {}
            
            try:
                # Traiter les images
                if 'images' in product and product['images']:
                    new_images = []
                    images_changed = False
                    
                    for image_url in product['images']:
                        if image_url:
                            match = ip_pattern.search(str(image_url))
                            if match:
                                # Remplacer IP par CDN
                                ip_address = match.group(2)
                                stats['ip_addresses_found'].add(ip_address)
                                new_url = ip_pattern.sub(r'\1' + target_cdn + '/', str(image_url))
                                new_images.append(new_url)
                                images_changed = True
                                stats['images_replaced'] += 1
                                
                                # Afficher les 5 premiers exemples
                                if stats['images_replaced'] <= 5:
                                    print(f"   🖼️  Exemple {stats['images_replaced']}:")
                                    print(f"      Avant: {image_url}")
                                    print(f"      Après: {new_url}\n")
                            else:
                                new_images.append(image_url)
                    
                    if images_changed:
                        updates['images'] = new_images
                
                # Traiter la vidéo
                if 'video' in product and product['video']:
                    match = ip_pattern.search(str(product['video']))
                    if match:
                        # Remplacer IP par CDN
                        ip_address = match.group(2)
                        stats['ip_addresses_found'].add(ip_address)
                        new_video_url = ip_pattern.sub(r'\1' + target_cdn + '/', str(product['video']))
                        updates['video'] = new_video_url
                        stats['videos_replaced'] += 1
                        
                        # Afficher les 5 premiers exemples
                        if stats['videos_replaced'] <= 5:
                            print(f"   🎥 Vidéo {stats['videos_replaced']}:")
                            print(f"      Avant: {product['video']}")
                            print(f"      Après: {new_video_url}\n")
                
                # Appliquer les modifications
                if updates:
                    if not dry_run:
                        success = reader.update_one(
                            'products',
                            query={'_id': ObjectId(product_id)},
                            update={'$set': updates}
                        )
                        if success:
                            stats['products_updated'] += 1
                        else:
                            print(f"   ⚠️  Échec de mise à jour: {product_id}")
                            stats['errors'] += 1
                    else:
                        stats['products_updated'] += 1
                
            except Exception as e:
                print(f"   ✗ Erreur produit {product_id}: {e}")
                stats['errors'] += 1
                continue
            
            # Indicateur de progression
            if index % batch_size == 0:
                progress = (index / len(products)) * 100
                print(f"   ⏳ Progression: {index}/{len(products)} ({progress:.1f}%)")
                print(f"      Produits mis à jour: {stats['products_updated']}")
                print(f"      Images remplacées: {stats['images_replaced']}")
                print(f"      Vidéos remplacées: {stats['videos_replaced']}\n")
                
                if not dry_run:
                    time.sleep(0.2)  # Pause pour ne pas surcharger la BD
        
        # Afficher les résultats finaux
        print("\n" + "="*80)
        print("   📊 RÉSULTATS DU REMPLACEMENT")
        print("="*80 + "\n")
        
        print(f"📦 Total produits: {stats['total_products']}")
        print(f"🔍 Produits analysés: {stats['products_analyzed']}")
        print(f"✅ Produits mis à jour: {stats['products_updated']}")
        print(f"🖼️  Images remplacées: {stats['images_replaced']}")
        print(f"🎥 Vidéos remplacées: {stats['videos_replaced']}")
        print(f"❌ Erreurs: {stats['errors']}")
        
        if stats['ip_addresses_found']:
            print(f"\n🌐 Adresses IP remplacées:")
            for ip in sorted(stats['ip_addresses_found']):
                print(f"   • {ip} → {target_cdn}")
        
        if dry_run:
            print("\n" + "⚠️ "*20)
            print("   MODE TEST - Aucune modification n'a été appliquée!")
            print("   Pour appliquer les changements, relancez avec l'option 'Mode réel'")
            print("⚠️ "*20)
        else:
            print("\n" + "✅"*20)
            print("   MODIFICATIONS APPLIQUÉES AVEC SUCCÈS!")
            print("✅"*20)
        
        print("\n" + "="*80 + "\n")
        
        return stats
        
    except Exception as e:
        print(f"✗ Erreur lors du remplacement: {e}")
        import traceback
        traceback.print_exc()
        return None


def main():
    """
    Fonction principale avec menu interactif
    """
    print("\n" + "="*80)
    print("   🔧 GESTION DES IMAGES AVEC ADRESSE IP")
    print("="*80 + "\n")
    
    # Connexion à MongoDB
    reader = MongoDBReader()
    if not reader.connect():
        print("❌ Impossible de se connecter à MongoDB")
        return
    
    try:
        # Menu principal
        print("\nChoisissez une action:")
        print("  1. 🔍 Analyser et lister les produits avec IP")
        print("  2. 🧪 Remplacer IP par CDN (mode test)")
        print("  3. 🔴 Remplacer IP par CDN (mode réel)")
        print("  4. ❌ Quitter")
        
        choice = input("\nVotre choix (1-4): ").strip()
        print()
        
        if choice == '1':
            # Analyse uniquement
            print("Options d'export:")
            print("  1. Affichage console uniquement")
            print("  2. Affichage + Export JSON")
            print("  3. Affichage + Export CSV")
            print("  4. Affichage + Export JSON + CSV")
            
            export_choice = input("\nVotre choix (1-4, défaut: 1): ").strip() or "1"
            
            export_json = export_choice in ['2', '4']
            export_csv = export_choice in ['3', '4']
            
            print()
            
            results = analyze_products_with_ip(reader, export_json=export_json, export_csv=export_csv)
            
            if results:
                print("✅ Analyse terminée avec succès!")
            else:
                print("❌ L'analyse a échoué")
                
        elif choice == '2':
            # Remplacement en mode test
            cdn_domain = input("Domaine CDN (défaut: cdn.wivroo.com): ").strip() or "cdn.wivroo.com"
            print()
            
            results = replace_ip_with_cdn(reader, target_cdn=cdn_domain, dry_run=True, batch_size=50)
            
            if results:
                print("\n✅ Test terminé avec succès!")
                print("💡 Si tout semble correct, relancez avec l'option 3 pour appliquer les changements.")
            else:
                print("❌ Le test a échoué")
                
        elif choice == '3':
            # Remplacement en mode réel
            cdn_domain = input("Domaine CDN (défaut: cdn.wivroo.com): ").strip() or "cdn.wivroo.com"
            
            print("\n" + "⚠️ "*30)
            print("   ATTENTION: Cette action va modifier la base de données!")
            print("   Toutes les URLs avec adresses IP seront remplacées par:", cdn_domain)
            print("⚠️ "*30 + "\n")
            
            confirm = input("Êtes-vous sûr de vouloir continuer? (tapez 'OUI' en majuscules): ").strip()
            
            if confirm == 'OUI':
                print()
                results = replace_ip_with_cdn(reader, target_cdn=cdn_domain, dry_run=False, batch_size=50)
                
                if results:
                    print("\n✅ Remplacement terminé avec succès!")
                    
                    # Proposer d'exporter un rapport
                    export = input("\nVoulez-vous exporter un rapport JSON? (oui/non): ").strip().lower()
                    if export in ['oui', 'o', 'yes', 'y']:
                        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                        report_filename = f"replacement_report_{timestamp}.json"
                        
                        with open(report_filename, 'w', encoding='utf-8') as f:
                            json.dump({
                                'timestamp': timestamp,
                                'cdn_domain': cdn_domain,
                                'statistics': {
                                    'total_products': results['total_products'],
                                    'products_updated': results['products_updated'],
                                    'images_replaced': results['images_replaced'],
                                    'videos_replaced': results['videos_replaced'],
                                    'errors': results['errors']
                                },
                                'ip_addresses_replaced': list(sorted(results['ip_addresses_found']))
                            }, f, ensure_ascii=False, indent=2)
                        
                        print(f"✅ Rapport exporté: {report_filename}")
                else:
                    print("❌ Le remplacement a échoué")
            else:
                print("\n❌ Opération annulée")
                
        elif choice == '4':
            print("👋 Au revoir!")
        else:
            print("❌ Choix invalide!")
            
    except KeyboardInterrupt:
        print("\n\n⚠️  Opération interrompue par l'utilisateur")
    except Exception as e:
        print(f"❌ Erreur: {e}")
        import traceback
        traceback.print_exc()
    finally:
        reader.disconnect()


if __name__ == '__main__':
    main()

