#!/usr/bin/env python3
"""
Script pour obtenir tous les partenaires et le nombre de produits par catégorie.

Usage:
    python stats.py [--format table|json|xlsx] [--output file.xlsx]
"""

import os
import sys
import json
from urllib.parse import urlparse
from typing import Dict, List, Any
from collections import defaultdict
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError
from bson import ObjectId

try:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False


class MongoDBManager:
    """Helper class to connect to MongoDB and perform operations."""

    def __init__(self, connection_string: str = None, database_name: str = None):
        if connection_string is None:
            connection_string = os.getenv(
                'MONGO_URI', 'mongodb://root:wivroo-mongodb-admin@164.92.67.251:32017/wivroo-search-production?authSource=admin'
                # 'mongodb://root:24kioWBwHpMd4szqrX07wbMgu1MAExSr@144.126.222.167:32017/wivroo-search?authSource=admin&directConnection=true'
            )

        if database_name is None:
            database_name = os.getenv('MONGO_DB')
            if not database_name:
                # Utiliser la base indiquée dans l'URI (ex: wivroo-search-production)
                parsed = urlparse(connection_string)
                path = (parsed.path or '').strip('/')
                database_name = path.split('/')[0] if path else path or 'wivroo-search'
                if '?' in database_name:
                    database_name = database_name.split('?')[0]
            if not database_name:
                database_name = 'wivroo-search'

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
            print("✓ Déconnecté de MongoDB")

    def get_all_partners(self) -> List[Dict]:
        """Récupère tous les partenaires."""
        collection = self.db['users']
        partners = list(collection.find({'user_type': 'partenaire'}))
        print(f"✓ Trouvé {len(partners)} partenaires")
        return partners

    def get_category_name(self, category_id: ObjectId) -> str:
        """Récupère le nom d'une catégorie."""
        collection = self.db['categories']
        category = collection.find_one({'_id': category_id})
        if category:
            return category.get('name_fr') or category.get('name', 'Sans nom')
        return 'Catégorie inconnue'

    def get_products_by_partner_and_category(self) -> Dict[str, Dict[str, Any]]:
        """
        Récupère tous les partenaires et compte leurs produits par catégorie.
        
        Returns:
            Dict avec structure:
            {
                partner_id: {
                    'partner_info': {...},
                    'categories': {
                        'category_name': count,
                        ...
                    },
                    'total_products': int
                }
            }
        """
        # Récupérer tous les partenaires
        partners = self.get_all_partners()
        
        # Créer un dictionnaire pour stocker les résultats
        results = {}
        
        # Récupérer toutes les catégories pour éviter les requêtes répétées
        categories_collection = self.db['categories']
        all_categories = {
            str(cat['_id']): cat.get('name_fr') or cat.get('name', 'Sans nom')
            for cat in categories_collection.find({})
        }
        
        # Pour chaque partenaire, compter les produits par catégorie
        products_collection = self.db['products']
        
        for partner in partners:
            partner_id = str(partner['_id'])
            partner_info = {
                '_id': partner_id,
                'shop_name': partner.get('shop_name', 'N/A'),
                'name': partner.get('name', 'N/A'),
                'whatsapp_number': partner.get('whatsapp_number', 'N/A'),
                'city': partner.get('city', 'N/A'),
                'account_status': partner.get('account_status', 'N/A')
            }
            
            # Récupérer tous les produits de ce partenaire
            products = list(products_collection.find({
                'partenaire': ObjectId(partner_id)
            }))
            
            # Compter les produits par catégorie
            category_counts = defaultdict(int)
            total_products = len(products)
            
            for product in products:
                categories = product.get('categories', [])
                if categories:
                    for cat_id in categories:
                        cat_id_str = str(cat_id)
                        category_name = all_categories.get(cat_id_str, 'Catégorie inconnue')
                        category_counts[category_name] += 1
                else:
                    # Produit sans catégorie
                    category_counts['Sans catégorie'] += 1
            
            results[partner_id] = {
                'partner_info': partner_info,
                'categories': dict(category_counts),
                'total_products': total_products
            }
            
            print(f"  ✓ Partenaire: {partner_info['shop_name']} - {total_products} produits")
        
        return results

    def format_as_table(self, results: Dict[str, Dict[str, Any]]) -> str:
        """Formate les résultats en tableau ASCII."""
        lines = []
        lines.append("=" * 100)
        lines.append("STATISTIQUES DES PARTENAIRES ET PRODUITS PAR CATÉGORIE")
        lines.append("=" * 100)
        lines.append("")
        
        for partner_id, data in results.items():
            partner = data['partner_info']
            lines.append(f"\n{'=' * 100}")
            lines.append(f"PARTENAIRE: {partner['shop_name']}")
            lines.append(f"  Nom: {partner['name']}")
            lines.append(f"  WhatsApp: {partner['whatsapp_number']}")
            lines.append(f"  Ville: {partner['city']}")
            lines.append(f"  Statut: {partner['account_status']}")
            lines.append(f"  Total produits: {data['total_products']}")
            lines.append(f"\n  Catégories:")
            
            if data['categories']:
                # Trier par nombre de produits (décroissant)
                sorted_categories = sorted(
                    data['categories'].items(),
                    key=lambda x: x[1],
                    reverse=True
                )
                for category_name, count in sorted_categories:
                    lines.append(f"    • {category_name}: {count} produit(s)")
            else:
                lines.append("    Aucune catégorie")
            
            lines.append("")
        
        lines.append("=" * 100)
        return "\n".join(lines)

    def format_as_json(self, results: Dict[str, Dict[str, Any]]) -> str:
        """Formate les résultats en JSON."""
        # Convertir ObjectId en string pour la sérialisation JSON
        json_results = {}
        for partner_id, data in results.items():
            json_results[partner_id] = {
                'partner_info': data['partner_info'],
                'categories': data['categories'],
                'total_products': data['total_products']
            }
        return json.dumps(json_results, indent=2, ensure_ascii=False)

    def format_as_xlsx(self, results: Dict[str, Dict[str, Any]], output_path: str) -> None:
        """Formate les résultats en fichier Excel (.xlsx)."""
        if not OPENPYXL_AVAILABLE:
            raise ImportError(
                "openpyxl n'est pas installé. Installez-le avec: pip install openpyxl"
            )
        
        # Fonction helper pour nettoyer les valeurs
        def clean_value(value):
            """Nettoie une valeur pour l'Excel (pas de None, pas de types invalides)."""
            if value is None:
                return ""
            if isinstance(value, (int, float)):
                return value
            return str(value)
        
        # Fonction helper pour nettoyer les noms de feuilles
        def clean_sheet_name(name):
            """Nettoie un nom de feuille (max 31 caractères, pas de caractères interdits)."""
            # Caractères interdits dans les noms de feuilles Excel
            forbidden = ['\\', '/', '?', '*', '[', ']', ':']
            cleaned = name
            for char in forbidden:
                cleaned = cleaned.replace(char, '_')
            # Limiter à 31 caractères (limite Excel)
            if len(cleaned) > 31:
                cleaned = cleaned[:31]
            return cleaned
        
        wb = Workbook()
        
        # Supprimer la feuille par défaut
        if 'Sheet' in wb.sheetnames:
            wb.remove(wb['Sheet'])
        
        # === FEUILLE 1: RÉSUMÉ ===
        ws_summary = wb.create_sheet(clean_sheet_name("Résumé"))
        
        # En-têtes
        headers_summary = [
            'ID Partenaire',
            'Nom du magasin',
            'Nom',
            'WhatsApp',
            'Ville',
            'Statut',
            'Total Produits'
        ]
        
        # Style pour les en-têtes
        header_fill = PatternFill(start_color="366092", end_color="366092", fill_type="solid")
        header_font = Font(bold=True, color="FFFFFF", size=11)
        header_alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        border = Border(
            left=Side(style='thin'),
            right=Side(style='thin'),
            top=Side(style='thin'),
            bottom=Side(style='thin')
        )
        
        # Écrire les en-têtes
        for col_idx, header in enumerate(headers_summary, 1):
            cell = ws_summary.cell(row=1, column=col_idx, value=header)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = header_alignment
            cell.border = border
        
        # Écrire les données
        row_idx = 2
        for partner_id, data in results.items():
            partner = data['partner_info']
            ws_summary.cell(row=row_idx, column=1, value=clean_value(partner['_id'])).border = border
            ws_summary.cell(row=row_idx, column=2, value=clean_value(partner['shop_name'])).border = border
            ws_summary.cell(row=row_idx, column=3, value=clean_value(partner['name'])).border = border
            ws_summary.cell(row=row_idx, column=4, value=clean_value(partner['whatsapp_number'])).border = border
            ws_summary.cell(row=row_idx, column=5, value=clean_value(partner['city'])).border = border
            ws_summary.cell(row=row_idx, column=6, value=clean_value(partner['account_status'])).border = border
            ws_summary.cell(row=row_idx, column=7, value=clean_value(data['total_products'])).border = border
            row_idx += 1
        
        # Ajuster la largeur des colonnes
        column_widths_summary = [20, 30, 25, 18, 20, 20, 15]
        for col_idx, width in enumerate(column_widths_summary, 1):
            ws_summary.column_dimensions[get_column_letter(col_idx)].width = width
        
        # === FEUILLE 2: MATRICE PARTENAIRES x CATÉGORIES ===
        ws_matrix = wb.create_sheet(clean_sheet_name("Matrice Partenaires x Catégories"))
        
        # Collecter toutes les catégories uniques (tous partenaires confondus)
        all_categories = set()
        for data in results.values():
            all_categories.update(data['categories'].keys())
        all_categories = sorted(list(all_categories))  # Trier par ordre alphabétique
        
        # En-têtes: Partenaire info + chaque catégorie
        headers_matrix = ['ID Partenaire', 'Nom du magasin', 'Nom', 'Ville', 'Total Produits']
        headers_matrix.extend(all_categories)
        
        # Écrire les en-têtes
        for col_idx, header in enumerate(headers_matrix, 1):
            cell = ws_matrix.cell(row=1, column=col_idx, value=header)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = header_alignment
            cell.border = border
        
        # Écrire les données (une ligne par partenaire)
        row_idx = 2
        partner_fill = PatternFill(start_color="E7E6E6", end_color="E7E6E6", fill_type="solid")
        alternate_fill = PatternFill(start_color="F8F8F8", end_color="F8F8F8", fill_type="solid")
        
        for partner_id, data in results.items():
            partner = data['partner_info']
            categories = data['categories']
            
            # Alterner les couleurs de fond pour meilleure lisibilité
            row_fill = partner_fill if row_idx % 2 == 0 else alternate_fill
            
            # Informations du partenaire
            ws_matrix.cell(row=row_idx, column=1, value=clean_value(partner['_id'])).border = border
            ws_matrix.cell(row=row_idx, column=1).fill = row_fill
            
            ws_matrix.cell(row=row_idx, column=2, value=clean_value(partner['shop_name'])).border = border
            ws_matrix.cell(row=row_idx, column=2).fill = row_fill
            
            ws_matrix.cell(row=row_idx, column=3, value=clean_value(partner['name'])).border = border
            ws_matrix.cell(row=row_idx, column=3).fill = row_fill
            
            ws_matrix.cell(row=row_idx, column=4, value=clean_value(partner['city'])).border = border
            ws_matrix.cell(row=row_idx, column=4).fill = row_fill
            
            ws_matrix.cell(row=row_idx, column=5, value=clean_value(data['total_products'])).border = border
            ws_matrix.cell(row=row_idx, column=5).fill = row_fill
            ws_matrix.cell(row=row_idx, column=5).font = Font(bold=True)
            
            # Nombre de produits par catégorie
            col_idx = 6
            for category in all_categories:
                count = categories.get(category, 0)
                cell = ws_matrix.cell(row=row_idx, column=col_idx, value=clean_value(count))
                cell.border = border
                cell.fill = row_fill
                if count > 0:
                    cell.font = Font(bold=True)
                col_idx += 1
            
            row_idx += 1
        
        # Ajuster la largeur des colonnes
        ws_matrix.column_dimensions['A'].width = 20  # ID
        ws_matrix.column_dimensions['B'].width = 30  # Shop name
        ws_matrix.column_dimensions['C'].width = 25  # Name
        ws_matrix.column_dimensions['D'].width = 20  # City
        ws_matrix.column_dimensions['E'].width = 15  # Total
        for col_idx in range(6, len(headers_matrix) + 1):
            ws_matrix.column_dimensions[get_column_letter(col_idx)].width = 18  # Catégories
        
        # === FEUILLE 3: STORE -> CATEGORY -> PRODUCT COUNT (HIÉRARCHIE) ===
        ws_details = wb.create_sheet(clean_sheet_name("Store -> Category -> Count"))
        
        # En-têtes simplifiés et clairs
        headers_details = [
            'Store (Magasin)',
            'Category (Catégorie)',
            'Product Count (Nombre de produits)'
        ]
        
        # Écrire les en-têtes
        for col_idx, header in enumerate(headers_details, 1):
            cell = ws_details.cell(row=1, column=col_idx, value=header)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = header_alignment
            cell.border = border
        
        # Style pour les lignes de store (regroupement visuel)
        store_fill = PatternFill(start_color="E7E6E6", end_color="E7E6E6", fill_type="solid")
        store_font = Font(bold=True, size=11)
        category_fill = PatternFill(start_color="F8F8F8", end_color="F8F8F8", fill_type="solid")
        category_font = Font(size=10)
        
        # Écrire les données avec structure hiérarchique claire
        row_idx = 2
        
        # Trier les partenaires par nom de magasin pour meilleure organisation
        sorted_partners = sorted(
            results.items(),
            key=lambda x: clean_value(x[1]['partner_info']['shop_name']).lower()
        )
        
        for partner_id, data in sorted_partners:
            partner = data['partner_info']
            categories = data['categories']
            shop_name = clean_value(partner['shop_name'])
            
            if categories:
                # Trier les catégories par nombre de produits (décroissant), puis par nom
                sorted_categories = sorted(
                    categories.items(),
                    key=lambda x: (-x[1], x[0].lower())  # D'abord par count décroissant, puis par nom
                )
                
                first_category = True
                for category_name, count in sorted_categories:
                    # Store (répété pour chaque catégorie, mais en gras seulement pour la première)
                    store_cell = ws_details.cell(row=row_idx, column=1, value=shop_name)
                    store_cell.border = border
                    if first_category:
                        store_cell.fill = store_fill
                        store_cell.font = store_font
                    else:
                        store_cell.fill = category_fill
                        store_cell.font = category_font
                    
                    # Category
                    category_cell = ws_details.cell(row=row_idx, column=2, value=clean_value(category_name))
                    category_cell.border = border
                    category_cell.fill = category_fill
                    category_cell.font = category_font
                    
                    # Product Count
                    count_cell = ws_details.cell(row=row_idx, column=3, value=clean_value(count))
                    count_cell.border = border
                    count_cell.fill = category_fill
                    if count > 0:
                        count_cell.font = Font(bold=True, size=10)
                    else:
                        count_cell.font = category_font
                    
                    row_idx += 1
                    first_category = False
            else:
                # Partenaire sans catégories
                store_cell = ws_details.cell(row=row_idx, column=1, value=shop_name)
                store_cell.border = border
                store_cell.fill = store_fill
                store_cell.font = store_font
                
                category_cell = ws_details.cell(row=row_idx, column=2, value="Aucune catégorie")
                category_cell.border = border
                category_cell.fill = category_fill
                category_cell.font = category_font
                
                count_cell = ws_details.cell(row=row_idx, column=3, value=0)
                count_cell.border = border
                count_cell.fill = category_fill
                count_cell.font = category_font
                
                row_idx += 1
        
        # Ajuster la largeur des colonnes
        ws_details.column_dimensions['A'].width = 35  # Store
        ws_details.column_dimensions['B'].width = 40  # Category
        ws_details.column_dimensions['C'].width = 25  # Product Count
        
        # Ajouter un filtre automatique sur la première ligne
        ws_details.auto_filter.ref = f"A1:C{row_idx - 1}"
        
        # === FEUILLE 4: STATISTIQUES GLOBALES ===
        ws_stats = wb.create_sheet(clean_sheet_name("Statistiques globales"))
        
        # Calculer les statistiques globales
        total_partners = len(results)
        total_products = sum(data['total_products'] for data in results.values())
        
        # Compter les produits par catégorie (tous partenaires confondus)
        global_category_counts = defaultdict(int)
        for data in results.values():
            for category_name, count in data['categories'].items():
                global_category_counts[category_name] += count
        
        # Écrire les statistiques
        ws_stats.cell(row=1, column=1, value="Statistique").font = Font(bold=True, size=12)
        ws_stats.cell(row=1, column=2, value="Valeur").font = Font(bold=True, size=12)
        
        ws_stats.cell(row=2, column=1, value="Total partenaires").border = border
        ws_stats.cell(row=2, column=2, value=total_partners).border = border
        
        ws_stats.cell(row=3, column=1, value="Total produits").border = border
        ws_stats.cell(row=3, column=2, value=total_products).border = border
        
        # En-têtes pour les catégories globales
        ws_stats.cell(row=5, column=1, value="Catégorie").font = Font(bold=True, size=11)
        ws_stats.cell(row=5, column=1).fill = header_fill
        ws_stats.cell(row=5, column=1).font = header_font
        ws_stats.cell(row=5, column=1).border = border
        
        ws_stats.cell(row=5, column=2, value="Total produits").font = Font(bold=True, size=11)
        ws_stats.cell(row=5, column=2).fill = header_fill
        ws_stats.cell(row=5, column=2).font = header_font
        ws_stats.cell(row=5, column=2).border = border
        
        # Écrire les catégories globales
        row_idx = 6
        sorted_global_categories = sorted(
            global_category_counts.items(),
            key=lambda x: x[1],
            reverse=True
        )
        for category_name, count in sorted_global_categories:
            ws_stats.cell(row=row_idx, column=1, value=clean_value(category_name)).border = border
            ws_stats.cell(row=row_idx, column=2, value=clean_value(count)).border = border
            row_idx += 1
        
        # Ajuster la largeur des colonnes
        ws_stats.column_dimensions['A'].width = 40
        ws_stats.column_dimensions['B'].width = 20
        
        # Sauvegarder le fichier avec gestion d'erreur
        try:
            wb.save(output_path)
        except Exception as e:
            raise Exception(f"Erreur lors de la sauvegarde du fichier Excel: {e}")


def main():
    """Fonction principale."""
    import argparse
    
    parser = argparse.ArgumentParser(
        description='Obtenir tous les partenaires et le nombre de produits par catégorie'
    )
    parser.add_argument(
        '--format',
        choices=['table', 'json', 'xlsx'],
        default='table',
        help='Format de sortie (table, json ou xlsx)'
    )
    parser.add_argument(
        '--output',
        type=str,
        help='Fichier de sortie (optionnel, requis pour xlsx)'
    )
    
    args = parser.parse_args()
    
    # Connexion à MongoDB
    mongo = MongoDBManager()
    if not mongo.connect():
        sys.exit(1)
    
    try:
        # Vérifier que openpyxl est installé si format xlsx
        if args.format == 'xlsx' and not OPENPYXL_AVAILABLE:
            print("\n✗ Erreur: openpyxl n'est pas installé.")
            print("  Installez-le avec: pip install openpyxl")
            sys.exit(1)
        
        # Vérifier que output est fourni pour xlsx
        if args.format == 'xlsx' and not args.output:
            print("\n✗ Erreur: --output est requis pour le format xlsx")
            print("  Exemple: python stats.py --format xlsx --output stats.xlsx")
            sys.exit(1)
        
        # Récupérer les statistiques
        print("\n📊 Récupération des statistiques...")
        results = mongo.get_products_by_partner_and_category()
        
        # Formater les résultats
        if args.format == 'json':
            output = mongo.format_as_json(results)
            # Afficher ou sauvegarder
            if args.output:
                with open(args.output, 'w', encoding='utf-8') as f:
                    f.write(output)
                print(f"\n✓ Résultats sauvegardés dans: {args.output}")
            else:
                print("\n" + output)
        elif args.format == 'xlsx':
            # Pour xlsx, output est requis
            mongo.format_as_xlsx(results, args.output)
            print(f"\n✓ Fichier Excel créé: {args.output}")
        else:
            # Format table
            output = mongo.format_as_table(results)
            # Afficher ou sauvegarder
            if args.output:
                with open(args.output, 'w', encoding='utf-8') as f:
                    f.write(output)
                print(f"\n✓ Résultats sauvegardés dans: {args.output}")
            else:
                print("\n" + output)
        
        # Afficher un résumé
        total_partners = len(results)
        total_products = sum(data['total_products'] for data in results.values())
        print(f"\n📈 Résumé:")
        print(f"  • Total partenaires: {total_partners}")
        print(f"  • Total produits: {total_products}")
        
    except Exception as e:
        print(f"\n✗ Erreur: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
    finally:
        mongo.disconnect()


if __name__ == '__main__':
    main()

