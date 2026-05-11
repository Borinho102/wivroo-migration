#!/usr/bin/env python3
"""
Script pour convertir les erreurs d'images (errors_by_store_by_product) en fichier Excel.

Chaque store a son propre onglet avec :
- Informations du store (nom, WhatsApp, ID, total images manquantes)
- Tableau des produits avec images inaccessibles
- Lien cliquable vers la page de gestion du produit

Usage:
    python json_to_excel_stores.py assets.image.json [output.xlsx]
"""

import json
import sys
import re
from pathlib import Path

try:
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter
except ImportError:
    print("❌ openpyxl non installé. Installez-le avec: pip install openpyxl")
    sys.exit(1)


def sanitize_sheet_name(name: str, max_len: int = 31) -> str:
    """
    Nettoie un nom pour qu'il soit valide comme nom d'onglet Excel.
    Excel limite à 31 caractères et interdit certains caractères.
    """
    invalid_chars = r'[\[\]:*?/\\]'
    clean = re.sub(invalid_chars, '', name)
    clean = clean.strip()
    if len(clean) > max_len:
        clean = clean[:max_len - 3] + '...'
    return clean if clean else 'Store'


def create_excel_from_json(json_path: str, output_path: str = None):
    """
    Crée un fichier Excel à partir du JSON avec errors_by_store_by_product.
    """
    # Charger le JSON
    print(f"📖 Lecture de {json_path}...")
    with open(json_path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    
    # Extraire errors_by_store_by_product
    errors_by_store = data.get('product_images', {}).get('errors_by_store_by_product', [])
    if not errors_by_store:
        print("❌ Aucune donnée 'errors_by_store_by_product' trouvée dans le JSON.")
        sys.exit(1)
    
    print(f"📊 {len(errors_by_store)} store(s) avec des images inaccessibles")
    
    # Déterminer le chemin de sortie
    if output_path is None:
        output_path = Path(json_path).stem + '_stores.xlsx'
    
    # Créer le workbook Excel
    wb = Workbook()
    wb.remove(wb.active)  # Supprimer l'onglet par défaut
    
    # Styles
    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    link_font = Font(color="0563C1", underline="single")
    title_font = Font(bold=True, size=14)
    info_font = Font(bold=True)
    thin_border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )
    
    # Créer un compteur pour les noms d'onglets dupliqués
    sheet_names_used = {}
    
    for store_idx, store in enumerate(errors_by_store, 1):
        store_id = store.get('store_id', 'unknown')
        store_name = store.get('store_name', 'N/A')
        store_whatsapp = store.get('store_whatsapp', 'N/A')
        failed_count = store.get('failed_count', 0)
        products = store.get('products', [])
        
        # Créer un nom d'onglet unique
        if store_name and store_name != 'N/A':
            base_name = sanitize_sheet_name(store_name)
        else:
            base_name = sanitize_sheet_name(store_whatsapp if store_whatsapp != 'N/A' else f"Store_{store_idx}")
        
        # Gérer les doublons
        if base_name in sheet_names_used:
            sheet_names_used[base_name] += 1
            sheet_name = f"{base_name[:27]}_{sheet_names_used[base_name]}"
        else:
            sheet_names_used[base_name] = 1
            sheet_name = base_name
        
        # Créer l'onglet
        ws = wb.create_sheet(title=sheet_name)
        
        # En-tête du store
        ws['A1'] = f"Store: {store_name}"
        ws['A1'].font = title_font
        ws.merge_cells('A1:F1')
        
        ws['A2'] = "WhatsApp:"
        ws['A2'].font = info_font
        ws['B2'] = store_whatsapp
        
        ws['A3'] = "Store ID:"
        ws['A3'].font = info_font
        ws['B3'] = store_id
        
        ws['A4'] = "Total images inaccessibles:"
        ws['A4'].font = info_font
        ws['B4'] = failed_count
        
        ws['A5'] = "Nombre de produits affectés:"
        ws['A5'].font = info_font
        ws['B5'] = len(products)
        
        # Ligne vide
        start_row = 7
        
        # En-têtes du tableau
        headers = ['#', 'Produit', 'ID Produit', 'Lien Gestion', 'Images manquantes', 'URLs des images', 'Erreurs']
        for col_idx, header in enumerate(headers, 1):
            cell = ws.cell(row=start_row, column=col_idx, value=header)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal='center', vertical='center')
            cell.border = thin_border
        
        # Données des produits
        current_row = start_row + 1
        for prod_idx, product in enumerate(products, 1):
            product_id = product.get('product_id', '')
            product_name = product.get('product_name', 'N/A')
            prod_failed_count = product.get('failed_count', 0)
            images = product.get('images', [])
            
            # Collecter les URLs et erreurs
            image_urls = '\n'.join([img.get('image_url', '') for img in images])
            errors = '\n'.join([img.get('error', '') for img in images])
            
            # URL de gestion
            manage_url = f"https://business.wivroo.com/product/manage?id={product_id}"
            
            # Écrire les données
            ws.cell(row=current_row, column=1, value=prod_idx).border = thin_border
            ws.cell(row=current_row, column=2, value=product_name).border = thin_border
            ws.cell(row=current_row, column=3, value=product_id).border = thin_border
            
            # Lien cliquable
            link_cell = ws.cell(row=current_row, column=4, value="Gérer le produit")
            link_cell.hyperlink = manage_url
            link_cell.font = link_font
            link_cell.border = thin_border
            
            ws.cell(row=current_row, column=5, value=prod_failed_count).border = thin_border
            
            url_cell = ws.cell(row=current_row, column=6, value=image_urls)
            url_cell.alignment = Alignment(wrap_text=True, vertical='top')
            url_cell.border = thin_border
            
            error_cell = ws.cell(row=current_row, column=7, value=errors)
            error_cell.alignment = Alignment(wrap_text=True, vertical='top')
            error_cell.border = thin_border
            
            current_row += 1
        
        # Ajuster les largeurs de colonnes
        ws.column_dimensions['A'].width = 5
        ws.column_dimensions['B'].width = 35
        ws.column_dimensions['C'].width = 28
        ws.column_dimensions['D'].width = 18
        ws.column_dimensions['E'].width = 18
        ws.column_dimensions['F'].width = 60
        ws.column_dimensions['G'].width = 45
        
        # Ajuster les hauteurs de lignes pour le contenu multi-lignes
        for row in range(start_row + 1, current_row):
            ws.row_dimensions[row].height = 45
        
        print(f"   ✓ Onglet '{sheet_name}': {len(products)} produit(s)")
    
    # Sauvegarder le fichier
    wb.save(output_path)
    print(f"\n✅ Fichier Excel créé: {output_path}")
    print(f"   {len(errors_by_store)} onglet(s) générés")


def main():
    if len(sys.argv) < 2:
        print("Usage: python json_to_excel_stores.py <input.json> [output.xlsx]")
        print("Exemple: python json_to_excel_stores.py assets.image.json missing_images.xlsx")
        sys.exit(1)
    
    json_path = sys.argv[1]
    output_path = sys.argv[2] if len(sys.argv) > 2 else None
    
    if not Path(json_path).exists():
        print(f"❌ Fichier non trouvé: {json_path}")
        sys.exit(1)
    
    create_excel_from_json(json_path, output_path)


if __name__ == '__main__':
    main()
