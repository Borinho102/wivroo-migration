#!/usr/bin/env python3
"""
Script pour copier récursivement tous les objets d'un bucket MinIO vers un autre.

Supporte :
- Copie entre buckets sur le même serveur (optimisée, server-side copy)
- Copie entre buckets sur des serveurs différents (download + upload)
- Filtrage par préfixe (sous-dossier)
- Mode dry-run (simulation sans copie réelle)
- Mode move (suppression de la source après copie)

Usage :
    # Copie sur le même serveur
    python minio_copy_bucket.py --source-bucket wivroo-search --dest-bucket wivroo-search-pr

    # Copie d'un sous-dossier seulement
    python minio_copy_bucket.py --source-bucket wivroo-search --dest-bucket backup \\
        --prefix store/68ee4922d6e436b616c8e5f0/

    # Copie entre serveurs différents
    python minio_copy_bucket.py \\
        --source-endpoint 164.92.67.251:9000 --source-bucket wivroo-search \\
        --dest-endpoint 144.126.222.167:9000 --dest-bucket wivroo-search-pr

    # Mode dry-run (simulation)
    python minio_copy_bucket.py --source-bucket src --dest-bucket dst --dry-run

    # Mode move (supprime la source après copie)
    python minio_copy_bucket.py --source-bucket src --dest-bucket dst --delete-source

Variables d'environnement :
    MINIO_ENDPOINT, MINIO_ACCESS_KEY, MINIO_SECRET_KEY
    MINIO_SOURCE_ENDPOINT, MINIO_SOURCE_ACCESS_KEY, MINIO_SOURCE_SECRET_KEY
    MINIO_DEST_ENDPOINT, MINIO_DEST_ACCESS_KEY, MINIO_DEST_SECRET_KEY
"""

import os
import sys
import argparse
import logging
from typing import List, Optional, Tuple
from urllib3.exceptions import MaxRetryError
from minio.error import S3Error

from migrate_missing_images import MinIOManager

LOG = logging.getLogger("minio_copy_bucket")


def setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    LOG.setLevel(level)


def normalize_path(path: str) -> str:
    """Retire le slash initial pour avoir une clé d'objet MinIO valide."""
    return path.lstrip("/") if path else path


def copy_bucket_contents(
    source_endpoint: str,
    source_access_key: str,
    source_secret_key: str,
    source_use_ssl: bool,
    source_bucket: str,
    dest_endpoint: str,
    dest_access_key: str,
    dest_secret_key: str,
    dest_use_ssl: bool,
    dest_bucket: str,
    prefix: Optional[str] = None,
    dest_prefix: Optional[str] = None,
    dry_run: bool = False,
    delete_source: bool = False,
    skip_existing: bool = False,
    assume_dest_exists: bool = False,
    timeout_seconds: int = 300,
) -> Tuple[int, int, int]:
    """
    Copie tous les objets d'un bucket source vers un bucket destination.

    Args:
        source_*: Configuration du serveur/bucket source
        dest_*: Configuration du serveur/bucket destination
        prefix: Filtrer les objets par ce préfixe (ex: store/xxx/)
        dest_prefix: Préfixe à ajouter dans la destination (optionnel)
        dry_run: Si True, ne fait que lister sans copier
        delete_source: Si True, supprime les objets source après copie (mode move)
        skip_existing: Si True, ignore les objets qui existent déjà dans la destination
        assume_dest_exists: Si True, ne pas vérifier/créer le bucket destination (utile si AccessDenied)
        timeout_seconds: Timeout pour les opérations réseau

    Returns:
        Tuple (copied_count, skipped_count, error_count)
    """
    prefix = normalize_path(prefix) if prefix else None
    dest_prefix = normalize_path(dest_prefix) if dest_prefix else None

    mode = "DRY-RUN" if dry_run else ("MOVE" if delete_source else "COPY")
    LOG.info("="*70)
    LOG.info(f"  COPIE DE BUCKET MinIO — Mode: {mode}")
    LOG.info("="*70)
    LOG.info(f"  Source: {source_endpoint} / {source_bucket}" + (f" (prefix: {prefix})" if prefix else ""))
    LOG.info(f"  Destination: {dest_endpoint} / {dest_bucket}" + (f" (prefix: {dest_prefix})" if dest_prefix else ""))
    LOG.info("")

    # Connexion au serveur source
    LOG.info("Connexion au MinIO source...")
    src_manager = MinIOManager(
        endpoint=source_endpoint,
        access_key=source_access_key,
        secret_key=source_secret_key,
        use_ssl=source_use_ssl,
        timeout_seconds=timeout_seconds,
    )
    if not src_manager.client:
        LOG.error("Échec de connexion au serveur source")
        return 0, 0, 1

    # Vérifier que le bucket source existe
    try:
        if not src_manager.bucket_exists(source_bucket):
            LOG.error(f"Bucket source introuvable: {source_bucket}")
            return 0, 0, 1
    except MaxRetryError as e:
        LOG.error(f"Timeout lors de la connexion au serveur source: {e}")
        return 0, 0, 1

    # Connexion au serveur destination
    same_server = (source_endpoint == dest_endpoint and
                   source_access_key == dest_access_key and
                   source_secret_key == dest_secret_key)

    if same_server:
        LOG.info("Même serveur source et destination — copie optimisée (server-side)")
        dest_manager = src_manager
    else:
        LOG.info("Connexion au MinIO destination...")
        dest_manager = MinIOManager(
            endpoint=dest_endpoint,
            access_key=dest_access_key,
            secret_key=dest_secret_key,
            use_ssl=dest_use_ssl,
            timeout_seconds=timeout_seconds,
        )
        if not dest_manager.client:
            LOG.error("Échec de connexion au serveur destination")
            return 0, 0, 1

    # Créer le bucket destination s'il n'existe pas
    if assume_dest_exists:
        LOG.info(f"Bucket destination assumé existant: {dest_bucket} (--assume-dest-exists)")
    else:
        try:
            if not dest_manager.bucket_exists(dest_bucket):
                if dry_run:
                    LOG.info(f"[DRY-RUN] Créerait le bucket destination: {dest_bucket}")
                else:
                    LOG.info(f"Création du bucket destination: {dest_bucket}")
                    if not dest_manager.make_bucket(dest_bucket):
                        LOG.error(f"Impossible de créer le bucket: {dest_bucket}")
                        LOG.info("💡 Si le bucket existe déjà, utilisez --assume-dest-exists")
                        return 0, 0, 1
            else:
                LOG.info(f"Bucket destination existant: {dest_bucket}")
        except MaxRetryError as e:
            LOG.error(f"Timeout lors de la connexion au serveur destination: {e}")
            return 0, 0, 1
        except S3Error as e:
            if "AccessDenied" in str(e):
                LOG.warning(f"AccessDenied lors de la vérification du bucket destination — on suppose qu'il existe")
            else:
                LOG.error(f"Erreur S3 lors de la vérification du bucket destination: {e}")
                LOG.info("💡 Si le bucket existe déjà, utilisez --assume-dest-exists")
                return 0, 0, 1

    # Lister les objets source
    LOG.info(f"Listage des objets dans {source_bucket}..." + (f" (prefix: {prefix})" if prefix else ""))
    try:
        objects = src_manager.list_objects(source_bucket, prefix=prefix)
    except Exception as e:
        LOG.error(f"Erreur lors du listage: {e}")
        return 0, 0, 1

    if not objects:
        LOG.warning("Aucun objet trouvé dans la source avec ce préfixe")
        return 0, 0, 0

    LOG.info(f"  {len(objects)} objet(s) trouvé(s)")
    LOG.info("")

    # Copier chaque objet
    copied = 0
    skipped = 0
    errors = 0

    for idx, obj_name in enumerate(objects, 1):
        # Calculer le chemin de destination
        if dest_prefix:
            # Remplacer le préfixe source par le préfixe destination
            if prefix and obj_name.startswith(prefix):
                relative_path = obj_name[len(prefix):]
                dest_obj_name = dest_prefix + relative_path
            else:
                dest_obj_name = dest_prefix + obj_name
        else:
            dest_obj_name = obj_name

        dest_obj_name = normalize_path(dest_obj_name)

        # Vérifier si l'objet existe déjà dans la destination
        if skip_existing and not dry_run:
            if dest_manager.object_exists(dest_bucket, dest_obj_name):
                LOG.debug(f"  [{idx}/{len(objects)}] SKIP (existe déjà): {obj_name}")
                skipped += 1
                continue

        if dry_run:
            LOG.info(f"  [{idx}/{len(objects)}] [DRY-RUN] {obj_name} → {dest_obj_name}")
            copied += 1
            continue

        # Copier l'objet
        LOG.info(f"  [{idx}/{len(objects)}] Copie: {obj_name}")
        try:
            if same_server:
                # Copie server-side (plus rapide)
                success = src_manager.copy_object(source_bucket, obj_name, dest_bucket, dest_obj_name)
            else:
                # Copie via download + upload
                data = src_manager.get_object(source_bucket, obj_name)
                if data is None:
                    LOG.error(f"      ✗ Échec du téléchargement: {obj_name}")
                    errors += 1
                    continue
                success = dest_manager.put_object(dest_bucket, dest_obj_name, data)

            if success:
                LOG.debug(f"      ✓ Copié vers: {dest_obj_name}")
                copied += 1

                # Supprimer la source si mode move
                if delete_source:
                    if src_manager.remove_object(source_bucket, obj_name):
                        LOG.debug(f"      ✓ Source supprimée: {obj_name}")
                    else:
                        LOG.warning(f"      ⚠ Copie OK mais échec de suppression source: {obj_name}")
            else:
                LOG.error(f"      ✗ Échec de copie: {obj_name}")
                errors += 1

        except Exception as e:
            LOG.error(f"      ✗ Erreur: {e}")
            errors += 1

        # Afficher la progression tous les 50 objets
        if idx % 50 == 0:
            LOG.info(f"  === Progression: {idx}/{len(objects)} ({100*idx/len(objects):.1f}%) — Copiés: {copied}, Erreurs: {errors} ===")

    # Résumé
    LOG.info("")
    LOG.info("="*70)
    LOG.info("  RÉSUMÉ")
    LOG.info("="*70)
    LOG.info(f"  Total objets: {len(objects)}")
    LOG.info(f"  Copiés: {copied}")
    LOG.info(f"  Ignorés (existants): {skipped}")
    LOG.info(f"  Erreurs: {errors}")
    if dry_run:
        LOG.info("  Mode: DRY-RUN (aucune modification effectuée)")
    elif delete_source:
        LOG.info("  Mode: MOVE (objets source supprimés après copie)")
    LOG.info("="*70)

    return copied, skipped, errors


def main():
    parser = argparse.ArgumentParser(
        description="Copier récursivement tous les objets d'un bucket MinIO vers un autre.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__
    )
    
    # Source
    parser.add_argument(
        "--source-endpoint", "-s",
        default=os.getenv("MINIO_SOURCE_ENDPOINT", os.getenv("MINIO_ENDPOINT", "")),
        help="Endpoint MinIO source (ex: localhost:9000)"
    )
    parser.add_argument(
        "--source-access-key",
        default=os.getenv("MINIO_SOURCE_ACCESS_KEY", os.getenv("MINIO_ACCESS_KEY", "")),
        help="Clé d'accès MinIO source"
    )
    parser.add_argument(
        "--source-secret-key",
        default=os.getenv("MINIO_SOURCE_SECRET_KEY", os.getenv("MINIO_SECRET_KEY", "")),
        help="Clé secrète MinIO source"
    )
    parser.add_argument("--source-ssl", action="store_true", help="Utiliser HTTPS pour la source")
    parser.add_argument("--source-bucket", "-b", required=True, help="Bucket source")
    
    # Destination
    parser.add_argument(
        "--dest-endpoint", "-d",
        default=os.getenv("MINIO_DEST_ENDPOINT", os.getenv("MINIO_ENDPOINT", "")),
        help="Endpoint MinIO destination (défaut: même que source)"
    )
    parser.add_argument(
        "--dest-access-key",
        default=os.getenv("MINIO_DEST_ACCESS_KEY", os.getenv("MINIO_ACCESS_KEY", "")),
        help="Clé d'accès MinIO destination"
    )
    parser.add_argument(
        "--dest-secret-key",
        default=os.getenv("MINIO_DEST_SECRET_KEY", os.getenv("MINIO_SECRET_KEY", "")),
        help="Clé secrète MinIO destination"
    )
    parser.add_argument("--dest-ssl", action="store_true", help="Utiliser HTTPS pour la destination")
    parser.add_argument("--dest-bucket", "-B", required=True, help="Bucket destination")
    
    # Options de copie
    parser.add_argument(
        "--prefix", "-p",
        default=None,
        help="Préfixe/dossier à copier (ex: store/xxx/). Si omis, copie tout le bucket."
    )
    parser.add_argument(
        "--dest-prefix", "-P",
        default=None,
        help="Préfixe à utiliser dans la destination (optionnel, remplace le préfixe source)"
    )
    parser.add_argument(
        "--skip-existing",
        action="store_true",
        help="Ignorer les objets qui existent déjà dans la destination"
    )
    parser.add_argument(
        "--assume-dest-exists",
        action="store_true",
        help="Ne pas vérifier/créer le bucket destination (utile si AccessDenied sur bucket_exists)"
    )
    parser.add_argument(
        "--delete-source",
        action="store_true",
        help="Supprimer les objets source après copie réussie (mode MOVE)"
    )
    parser.add_argument(
        "--dry-run", "-n",
        action="store_true",
        help="Mode simulation: liste les objets sans les copier"
    )
    parser.add_argument(
        "--timeout", "-t",
        type=int,
        default=300,
        help="Timeout en secondes pour les opérations réseau (défaut: 300)"
    )
    parser.add_argument("--verbose", "-v", action="store_true", help="Logs détaillés")

    args = parser.parse_args()
    setup_logging(args.verbose)

    # Validation
    if not args.source_endpoint:
        parser.error("Endpoint source requis (--source-endpoint ou MINIO_ENDPOINT)")
    if not args.source_access_key or not args.source_secret_key:
        parser.error("Identifiants source requis (--source-access-key, --source-secret-key ou env)")

    # Si destination non spécifiée, utiliser la même que la source
    dest_endpoint = args.dest_endpoint or args.source_endpoint
    dest_access_key = args.dest_access_key or args.source_access_key
    dest_secret_key = args.dest_secret_key or args.source_secret_key

    copied, skipped, errors = copy_bucket_contents(
        source_endpoint=args.source_endpoint,
        source_access_key=args.source_access_key,
        source_secret_key=args.source_secret_key,
        source_use_ssl=args.source_ssl,
        source_bucket=args.source_bucket,
        dest_endpoint=dest_endpoint,
        dest_access_key=dest_access_key,
        dest_secret_key=dest_secret_key,
        dest_use_ssl=args.dest_ssl,
        dest_bucket=args.dest_bucket,
        prefix=args.prefix,
        dest_prefix=args.dest_prefix,
        dry_run=args.dry_run,
        delete_source=args.delete_source,
        skip_existing=args.skip_existing,
        assume_dest_exists=args.assume_dest_exists,
        timeout_seconds=args.timeout,
    )

    if errors > 0:
        sys.exit(1)
    sys.exit(0)


if __name__ == "__main__":
    main()
