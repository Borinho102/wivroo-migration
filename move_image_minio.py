#!/usr/bin/env python3
"""
Script pour déplacer une image d'un bucket/chemin vers un autre bucket/chemin dans MinIO.

Usage:
    python move_image_minio.py --source-bucket BUCKET1 --source-path path/to/image.jpg \\
                                --dest-bucket BUCKET2 --dest-path new/path/to/image.jpg
    
    # Déplacer plusieurs images depuis un fichier JSON
    python move_image_minio.py --from-json mappings.json
"""

import os
import json
import argparse
from typing import List, Dict, Any, Optional
from minio import Minio
from minio.error import S3Error
from minio.commonconfig import CopySource


class MinIOManager:
    """
    A helper class to interact with MinIO for managing files.
    """

    def __init__(self, endpoint: str = None, access_key: str = None,
                 secret_key: str = None, use_ssl: bool = False):
        """
        Initialize MinIO client.

        Args:
            endpoint: MinIO server address (e.g., 'localhost:9000')
                     defaults to env var MINIO_ENDPOINT
            access_key: MinIO access key, defaults to env var MINIO_ACCESS_KEY
            secret_key: MinIO secret key, defaults to env var MINIO_SECRET_KEY
            use_ssl: Use HTTPS (default False for local, True for production)
        """
        self.endpoint = endpoint or os.getenv('MINIO_ENDPOINT', '147.182.247.191:32020')
        self.access_key = access_key or os.getenv('MINIO_ACCESS_KEY', 'wivroo-admin')
        self.secret_key = secret_key or os.getenv('MINIO_SECRET_KEY', 'wivroo-minio-password-2025')
        self.use_ssl = use_ssl

        try:
            self.client = Minio(
                self.endpoint,
                access_key=self.access_key,
                secret_key=self.secret_key,
                secure=self.use_ssl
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

    def remove_object(self, bucket_name: str, object_name: str) -> bool:
        """Remove an object from a bucket."""
        try:
            self.client.remove_object(bucket_name, object_name)
            return True
        except S3Error as e:
            print(f"✗ Erreur lors de la suppression: {e}")
            return False

    def move_object(self, source_bucket: str, source_object: str,
                   dest_bucket: str, dest_object: str, delete_source: bool = True) -> bool:
        """
        Move an object from source to destination (copy + delete).
        
        Args:
            source_bucket: Source bucket name
            source_object: Source object path
            dest_bucket: Destination bucket name
            dest_object: Destination object path
            delete_source: If True, delete source after copy (default: True)
        
        Returns:
            bool: True if successful, False otherwise
        """
        # Vérifier que les buckets existent
        if not self.bucket_exists(source_bucket):
            print(f"✗ Le bucket source '{source_bucket}' n'existe pas")
            return False
        
        if not self.bucket_exists(dest_bucket):
            print(f"✗ Le bucket destination '{dest_bucket}' n'existe pas")
            return False
        
        # Vérifier que l'objet source existe
        if not self.object_exists(source_bucket, source_object):
            print(f"✗ L'objet source '{source_bucket}/{source_object}' n'existe pas")
            return False
        
        # Vérifier si l'objet destination existe déjà
        if self.object_exists(dest_bucket, dest_object):
            print(f"⚠️  L'objet destination '{dest_bucket}/{dest_object}' existe déjà")
            response = input("Voulez-vous le remplacer? (o/n): ")
            if response.lower() != 'o':
                print("   Opération annulée")
                return False
        
        # Copier l'objet
        print(f"📋 Copie de {source_bucket}/{source_object} vers {dest_bucket}/{dest_object}...")
        if not self.copy_object(source_bucket, source_object, dest_bucket, dest_object):
            return False
        
        print(f"   ✓ Copie réussie")
        
        # Supprimer l'objet source si demandé
        if delete_source:
            print(f"🗑️  Suppression de {source_bucket}/{source_object}...")
            if not self.remove_object(source_bucket, source_object):
                print(f"   ⚠️  Copie réussie mais suppression échouée")
                return False
            print(f"   ✓ Suppression réussie")
        
        return True


def move_single_image(
    manager: MinIOManager,
    source_bucket: str,
    source_path: str,
    dest_bucket: str,
    dest_path: str,
    delete_source: bool = True
) -> bool:
    """
    Déplace une seule image.
    
    Returns:
        bool: True si succès, False sinon
    """
    print(f"\n🖼️  Déplacement de l'image:")
    print(f"   Source: {source_bucket}/{source_path}")
    print(f"   Destination: {dest_bucket}/{dest_path}")
    print()
    
    return manager.move_object(
        source_bucket,
        source_path,
        dest_bucket,
        dest_path,
        delete_source=delete_source
    )


def move_images_from_json(
    manager: MinIOManager,
    json_file: str,
    delete_source: bool = True
) -> Dict[str, Any]:
    """
    Déplace plusieurs images depuis un fichier JSON.
    
    Format JSON attendu:
    [
        {
            "source_bucket": "bucket1",
            "source_path": "path/to/image.jpg",
            "dest_bucket": "bucket2",
            "dest_path": "new/path/to/image.jpg"
        },
        ...
    ]
    
    Returns:
        dict: Statistiques sur les déplacements
    """
    print(f"\n📄 Lecture du fichier JSON: {json_file}\n")
    
    try:
        with open(json_file, 'r', encoding='utf-8') as f:
            mappings = json.load(f)
    except Exception as e:
        print(f"✗ Erreur lors de la lecture du fichier JSON: {e}")
        return {}
    
    if not isinstance(mappings, list):
        print("✗ Le fichier JSON doit contenir un tableau d'objets")
        return {}
    
    print(f"✓ {len(mappings)} déplacement(s) à effectuer\n")
    
    stats = {
        'total': len(mappings),
        'success': 0,
        'failed': 0,
        'errors': []
    }
    
    for index, mapping in enumerate(mappings, 1):
        source_bucket = mapping.get('source_bucket')
        source_path = mapping.get('source_path')
        dest_bucket = mapping.get('dest_bucket')
        dest_path = mapping.get('dest_path')
        
        if not all([source_bucket, source_path, dest_bucket, dest_path]):
            print(f"   [{index}/{len(mappings)}] ⚠️  Mapping incomplet, ignoré")
            stats['failed'] += 1
            stats['errors'].append({
                'index': index,
                'error': 'Mapping incomplet',
                'mapping': mapping
            })
            continue
        
        print(f"[{index}/{len(mappings)}] Traitement...")
        success = move_single_image(
            manager,
            source_bucket,
            source_path,
            dest_bucket,
            dest_path,
            delete_source=delete_source
        )
        
        if success:
            stats['success'] += 1
            print(f"   ✓ Succès\n")
        else:
            stats['failed'] += 1
            stats['errors'].append({
                'index': index,
                'error': 'Échec du déplacement',
                'mapping': mapping
            })
            print(f"   ✗ Échec\n")
    
    # Afficher les résultats
    print("\n" + "="*80)
    print("   📊 RÉSULTATS")
    print("="*80)
    print(f"   Total: {stats['total']}")
    print(f"   Succès: {stats['success']}")
    print(f"   Échecs: {stats['failed']}")
    
    if stats['errors']:
        print(f"\n   ⚠️  Erreurs ({len(stats['errors'])}):")
        for error in stats['errors'][:10]:  # Afficher max 10 erreurs
            print(f"      [{error['index']}] {error['error']}")
            print(f"          {error['mapping']}")
        if len(stats['errors']) > 10:
            print(f"      ... et {len(stats['errors']) - 10} autre(s) erreur(s)")
    
    print("="*80 + "\n")
    
    return stats


def main():
    """Fonction principale."""
    parser = argparse.ArgumentParser(
        description='Déplace une image d\'un bucket/chemin vers un autre dans MinIO'
    )
    
    # Option 1: Déplacer une seule image
    parser.add_argument(
        '--source-bucket',
        type=str,
        help='Bucket source'
    )
    parser.add_argument(
        '--source-path',
        type=str,
        help='Chemin de l\'image source (ex: products/images/image.jpg)'
    )
    parser.add_argument(
        '--dest-bucket',
        type=str,
        help='Bucket destination'
    )
    parser.add_argument(
        '--dest-path',
        type=str,
        help='Chemin de destination (ex: store/user_id/products/product_id/images/image.jpg)'
    )
    
    # Option 2: Déplacer plusieurs images depuis JSON
    parser.add_argument(
        '--from-json',
        type=str,
        metavar='FILE',
        help='Fichier JSON contenant les mappings de déplacement'
    )
    
    # Options communes
    parser.add_argument(
        '--keep-source',
        action='store_true',
        help='Garder l\'image source (ne pas la supprimer après copie)'
    )
    
    args = parser.parse_args()
    
    # Validation des arguments
    if args.from_json:
        # Mode JSON
        if not os.path.exists(args.from_json):
            print(f"✗ Le fichier '{args.from_json}' n'existe pas")
            return
    else:
        # Mode single image
        if not all([args.source_bucket, args.source_path, args.dest_bucket, args.dest_path]):
            parser.print_help()
            print("\n✗ Erreur: Tous les paramètres (--source-bucket, --source-path, --dest-bucket, --dest-path) sont requis")
            return
    
    # Initialiser MinIO
    manager = MinIOManager(use_ssl=False)
    
    if not manager.client:
        print("✗ Échec d'initialisation de MinIO")
        return
    
    print("\n" + "="*80)
    print("   DÉPLACEMENT D'IMAGES DANS MINIO")
    print("="*80 + "\n")
    
    try:
        delete_source = not args.keep_source
        
        if args.from_json:
            # Mode JSON
            move_images_from_json(manager, args.from_json, delete_source=delete_source)
        else:
            # Mode single image
            success = move_single_image(
                manager,
                args.source_bucket,
                args.source_path,
                args.dest_bucket,
                args.dest_path,
                delete_source=delete_source
            )
            
            if success:
                print("\n✅ Déplacement réussi!")
            else:
                print("\n❌ Échec du déplacement")
        
    except KeyboardInterrupt:
        print("\n\n⚠️  Opération annulée par l'utilisateur")
    except Exception as e:
        print(f"✗ Erreur lors de l'exécution: {e}")
        import traceback
        traceback.print_exc()


if __name__ == '__main__':
    main()

