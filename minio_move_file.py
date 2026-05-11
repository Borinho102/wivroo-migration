#!/usr/bin/env python3
"""
Script pour : (1) copier un fichier MinIO->MinIO, ou (2) upload un fichier local -> MinIO.

Mode upload local -> MinIO (--local-file):
    python minio_move_file.py --local-file bucket/fichier.jpg \\
        --dest-endpoint host:9000 --dest-bucket mon-bucket --dest-path store/xxx/images/fichier.jpg

Mode copie MinIO -> MinIO (par défaut, source conservée; --delete-source pour « move »):
    # Variables d'environnement (optionnel)
    export MINIO_SOURCE_ENDPOINT=source.minio:9000
    export MINIO_SOURCE_ACCESS_KEY=wivroo-admin
    export MINIO_SOURCE_SECRET_KEY=wivroo-minio-password-2025
    export MINIO_DEST_ENDPOINT=dest.minio:9000
    export MINIO_DEST_ACCESS_KEY=wivroo-admin
    export MINIO_DEST_SECRET_KEY=wivroo-minio-password-2025

    # Ligne de commande
    python minio_move_file.py --source-endpoint 164.92.67.251:9000 --source-bucket wivroo-search --dest-endpoint 144.126.222.167:9000 --dest-bucket wivroo-search-pr
        --source-path /store/68ee4922d6e436b616c8e5f0/products/6953f33fcd500140af2d8a07/images/3908c7dd-b1ef-4c6b-ad9e-8b20eac20698.jpeg
        --dest-path store/68ee4922d6e436b616c8e5f0/products/6953f33fcd500140af2d8a07/images/3908c7dd-b1ef-4c6b-ad9e-8b20eac20698.jpeg

    python minio_move_file.py --dest-bucket wivroo-search-pr  --source-bucket wivroo-search --source-path /store/68ee4922d6e436b616c8e5f0/products/6953f33fcd500140af2d8a07/images/3908c7dd-b1ef-4c6b-ad9e-8b20eac20698.jpeg --dest-path store/68ee4922d6e436b616c8e5f0/products/6953f33fcd500140af2d8a07/images/3908c7dd-b1ef-4c6b-ad9e-8b20eac20698.jpeg

    # Avec SSL sur la destination
    python minio_move_file.py -s source:9000 -b src_bucket -p src/file.jpg \\
        -d dest:9000 -B dest_bucket -P dest/file.jpg --dest-ssl
"""

import os
import sys
import argparse
import logging
from urllib3.exceptions import MaxRetryError
from minio.error import S3Error

from migrate_missing_images import MinIOManager

# Configuration du logger
LOG = logging.getLogger("minio_move_file")


def _normalize_object_path(path: str) -> str:
    """Retire le slash initial pour avoir une clé d'objet MinIO/S3 valide (pas de double slash)."""
    return path.lstrip("/") if path else path


def setup_logging(verbose: bool = False) -> None:
    """Configure le niveau et le format des logs."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    LOG.setLevel(level)


def move_file_between_endpoints(
    source_endpoint: str,
    source_access_key: str,
    source_secret_key: str,
    source_use_ssl: bool,
    source_bucket: str,
    source_path: str,
    dest_endpoint: str,
    dest_access_key: str,
    dest_secret_key: str,
    dest_use_ssl: bool,
    dest_bucket: str,
    dest_path: str,
    delete_source: bool = False,
    timeout_seconds: int | None = None,
) -> bool:
    """
    Copie un objet depuis un endpoint MinIO vers un autre. Si delete_source=True,
    supprime l'objet source après copie (comportement « move »).

    Returns:
        True si succès, False sinon.
    """
    source_path = _normalize_object_path(source_path)
    dest_path = _normalize_object_path(dest_path)
    if not source_path or not dest_path:
        LOG.error("Chemin source ou destination vide après normalisation")
        return False

    LOG.info(
        "Début copie: source=%s/%s -> dest=%s/%s (supprimer_source=%s)",
        source_bucket, source_path, dest_bucket, dest_path, delete_source,
    )

    LOG.debug("Connexion au MinIO source: %s", source_endpoint)
    src_manager = MinIOManager(
        endpoint=source_endpoint,
        access_key=source_access_key,
        secret_key=source_secret_key,
        use_ssl=source_use_ssl,
        timeout_seconds=timeout_seconds,
    )
    LOG.debug("Connexion au MinIO destination: %s", dest_endpoint)
    dest_manager = MinIOManager(
        endpoint=dest_endpoint,
        access_key=dest_access_key,
        secret_key=dest_secret_key,
        use_ssl=dest_use_ssl,
        timeout_seconds=timeout_seconds,
    )
    if not src_manager.client or not dest_manager.client:
        LOG.error("Échec d'initialisation du client MinIO source ou destination")
        return False

    # Vérifier que l'objet source existe
    LOG.info("Vérification existence objet source: %s/%s", source_bucket, source_path)
    try:
        if not src_manager.object_exists(source_bucket, source_path):
            LOG.error("Objet source introuvable: %s/%s", source_bucket, source_path)
            return False
    except MaxRetryError as e:
        LOG.error("Connexion au MinIO source expirée ou injoignable (timeout). Endpoint=%s — %s", source_endpoint, e)
        return False
    LOG.info("Objet source OK")

    # Créer le bucket destination s'il n'existe pas
    LOG.info("Vérification bucket destination: %s", dest_bucket)
    try:
        if not dest_manager.bucket_exists(dest_bucket):
            LOG.info("Création bucket destination: %s", dest_bucket)
            if not dest_manager.make_bucket(dest_bucket):
                LOG.error("Impossible de créer le bucket destination: %s", dest_bucket)
                return False
            LOG.info("Bucket destination créé: %s", dest_bucket)
        else:
            LOG.debug("Bucket destination existe déjà: %s", dest_bucket)
    except MaxRetryError as e:
        LOG.error("Connexion au MinIO destination expirée ou injoignable (timeout). Endpoint=%s — %s", dest_endpoint, e)
        return False
    except S3Error as e:
        LOG.error("Impossible de créer/vérifier le bucket destination: %s", e)
        return False

    # Télécharger depuis la source
    LOG.info("Téléchargement depuis source: %s %s/%s", source_endpoint, source_bucket, source_path)
    try:
        data = src_manager.get_object(source_bucket, source_path)
        if data is None:
            LOG.error("Échec téléchargement source")
            return False
        size = len(data)
        LOG.info("Téléchargement terminé: %s octets", size)
        LOG.debug("Lecture objet source: %s octets reçus", size)
    except MaxRetryError as e:
        LOG.error("Connexion au MinIO source expirée (timeout) lors du téléchargement: %s", e)
        return False

    # Upload vers la destination
    LOG.info("Envoi vers destination: %s %s/%s (%s octets)", dest_endpoint, dest_bucket, dest_path, size)
    if not dest_manager.put_object(dest_bucket, dest_path, data):
        LOG.error("Échec envoi destination")
        return False
    LOG.info("Envoi destination terminé: %s/%s", dest_bucket, dest_path)

    LOG.info("Copie réussie: %s/%s -> %s/%s", source_bucket, source_path, dest_bucket, dest_path)

    if delete_source:
        LOG.info("Suppression objet source (--delete-source): %s/%s", source_bucket, source_path)
        if not src_manager.remove_object(source_bucket, source_path):
            LOG.warning("Copie OK mais suppression source échouée")
            return False
        LOG.info("Objet source supprimé: %s/%s", source_bucket, source_path)
    else:
        LOG.info("Copie seule : source conservée %s/%s", source_bucket, source_path)

    LOG.info("Copie terminée avec succès")
    return True


def upload_local_file_to_minio(
    local_file_path: str,
    dest_endpoint: str,
    dest_access_key: str,
    dest_secret_key: str,
    dest_use_ssl: bool,
    dest_bucket: str,
    dest_path: str,
    timeout_seconds: int | None = None,
) -> bool:
    """
    Envoie un fichier local vers un bucket MinIO (destination).

    Returns:
        True si succès, False sinon.
    """
    if not os.path.isfile(local_file_path):
        LOG.error("Fichier local introuvable ou pas un fichier: %s", local_file_path)
        return False

    dest_path = _normalize_object_path(dest_path)
    if not dest_path:
        LOG.error("Chemin destination vide après normalisation")
        return False

    size = os.path.getsize(local_file_path)
    LOG.info(
        "Début upload: %s (%s octets) -> %s %s/%s",
        local_file_path, size, dest_endpoint, dest_bucket, dest_path,
    )

    dest_manager = MinIOManager(
        endpoint=dest_endpoint,
        access_key=dest_access_key,
        secret_key=dest_secret_key,
        use_ssl=dest_use_ssl,
        timeout_seconds=timeout_seconds,
    )
    if not dest_manager.client:
        LOG.error("Échec d'initialisation du client MinIO destination")
        return False

    LOG.info("Vérification bucket destination: %s", dest_bucket)
    try:
        LOG.debug("Appel bucket_exists(%s)...", dest_bucket)
        exists = dest_manager.bucket_exists(dest_bucket)
        LOG.debug("bucket_exists retourné: %s", exists)
        if not exists:
            LOG.info("Création bucket destination: %s", dest_bucket)
            if not dest_manager.make_bucket(dest_bucket):
                LOG.error("Impossible de créer le bucket destination: %s", dest_bucket)
                return False
            LOG.info("Bucket destination créé: %s", dest_bucket)
        else:
            LOG.debug("Bucket destination existe déjà: %s", dest_bucket)
    except MaxRetryError as e:
        LOG.error(
            "Connexion au MinIO expirée ou serveur injoignable (timeout). Endpoint=%s — %s",
            dest_endpoint, e,
        )
        return False
    except S3Error as e:
        LOG.error("Impossible de créer/vérifier le bucket destination: %s", e)
        return False

    LOG.info("Envoi fichier local vers %s/%s (%s octets)", dest_bucket, dest_path, size)
    try:
        with open(local_file_path, "rb") as f:
            data = f.read()
        if not dest_manager.put_object(dest_bucket, dest_path, data):
            LOG.error("Échec upload vers MinIO")
            return False
        LOG.info("Upload terminé: %s -> %s/%s", local_file_path, dest_bucket, dest_path)
    except OSError as e:
        LOG.error("Échec lecture fichier local: %s", e)
        return False

    LOG.info("Upload terminé avec succès")
    return True


def main():
    parser = argparse.ArgumentParser(
        description="Copier MinIO->MinIO ou upload fichier local -> MinIO (voir --local-file)"
    )
    # Mode: fichier local -> MinIO
    parser.add_argument(
        "--local-file", "-l",
        type=str,
        metavar="PATH",
        default=None,
        help="Fichier local à envoyer vers MinIO (ex: bucket/fichier.jpg). Si défini, mode upload local->MinIO.",
    )
    # Source MinIO (ignoré si --local-file)
    parser.add_argument(
        "--source-endpoint", "-s",
        type=str,
        default=os.getenv("MINIO_SOURCE_ENDPOINT", ""),
        help="Endpoint MinIO source (ex: localhost:9000). Env: MINIO_SOURCE_ENDPOINT",
    )
    parser.add_argument(
        "--source-access-key",
        type=str,
        default=os.getenv("MINIO_SOURCE_ACCESS_KEY", os.getenv("MINIO_ACCESS_KEY", "")),
        help="Clé d'accès MinIO source. Env: MINIO_SOURCE_ACCESS_KEY",
    )
    parser.add_argument(
        "--source-secret-key",
        type=str,
        default=os.getenv("MINIO_SOURCE_SECRET_KEY", os.getenv("MINIO_SECRET_KEY", "")),
        help="Clé secrète MinIO source. Env: MINIO_SOURCE_SECRET_KEY",
    )
    parser.add_argument(
        "--source-ssl",
        action="store_true",
        help="Utiliser HTTPS pour la source",
    )
    parser.add_argument(
        "--source-bucket", "-b",
        type=str,
        default=None,
        help="Bucket source MinIO (requis en mode MinIO->MinIO)",
    )
    parser.add_argument(
        "--source-path", "-p",
        type=str,
        default=None,
        help="Chemin objet source MinIO (ex: folder/file.jpg). Requis en mode MinIO->MinIO.",
    )
    # Destination
    parser.add_argument(
        "--dest-endpoint", "-d",
        type=str,
        default=os.getenv("MINIO_DEST_ENDPOINT", ""),
        help="Endpoint MinIO destination. Env: MINIO_DEST_ENDPOINT",
    )
    parser.add_argument(
        "--dest-access-key",
        type=str,
        default=os.getenv("MINIO_DEST_ACCESS_KEY", os.getenv("MINIO_ACCESS_KEY", "")),
        help="Clé d'accès MinIO destination. Env: MINIO_DEST_ACCESS_KEY",
    )
    parser.add_argument(
        "--dest-secret-key",
        type=str,
        default=os.getenv("MINIO_DEST_SECRET_KEY", os.getenv("MINIO_SECRET_KEY", "")),
        help="Clé secrète MinIO destination. Env: MINIO_DEST_SECRET_KEY",
    )
    parser.add_argument(
        "--dest-ssl",
        action="store_true",
        help="Utiliser HTTPS pour la destination",
    )
    parser.add_argument(
        "--dest-bucket", "-B",
        type=str,
        default=None,
        help="Bucket MinIO destination (toujours requis)",
    )
    parser.add_argument(
        "--dest-path", "-P",
        type=str,
        default=None,
        help="Chemin/nom de l'objet dans MinIO (ex: store/xxx/images/fichier.jpg). Toujours requis.",
    )
    parser.add_argument(
        "--delete-source",
        action="store_true",
        help="Supprimer l'objet source après copie (comportement « move »)",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Logs détaillés (niveau DEBUG)",
    )
    parser.add_argument(
        "--timeout", "-t",
        type=int,
        default=None,
        metavar="SECONDS",
        help="Timeout connexion/lecture en secondes (défaut: 300). Ex: 60 pour échouer plus vite si serveur injoignable.",
    )

    args = parser.parse_args()

    setup_logging(verbose=args.verbose)
    upload_mode = args.local_file is not None
    LOG.info("Script minio_move_file démarré (mode=%s)", "upload local" if upload_mode else "copie MinIO->MinIO")
    if args.timeout is not None:
        LOG.info("Timeout configuré: %s secondes", args.timeout)
    LOG.debug(
        "Arguments: local_file=%s source_endpoint=%s source_bucket=%s source_path=%s dest_endpoint=%s dest_bucket=%s dest_path=%s delete_source=%s",
        args.local_file, args.source_endpoint, args.source_bucket, args.source_path,
        args.dest_endpoint, args.dest_bucket, args.dest_path, args.delete_source,
    )

    if not args.dest_endpoint:
        parser.error("L'endpoint destination est requis (--dest-endpoint ou MINIO_DEST_ENDPOINT)")
    if not args.dest_access_key or not args.dest_secret_key:
        parser.error("Identifiants destination requis (--dest-access-key, --dest-secret-key ou env)")
    if not args.dest_bucket or not args.dest_path:
        parser.error("--dest-bucket et --dest-path sont requis")

    if upload_mode:
        # Timeout par défaut 60s en mode upload pour éviter un blocage long (client MinIO défaut = 300s)
        upload_timeout = args.timeout if args.timeout is not None else 60
        if args.timeout is None:
            LOG.debug("Aucun --timeout fourni: utilisation du défaut 60s en mode upload")
        ok = upload_local_file_to_minio(
            local_file_path=args.local_file,
            dest_endpoint=args.dest_endpoint,
            dest_access_key=args.dest_access_key,
            dest_secret_key=args.dest_secret_key,
            dest_use_ssl=args.dest_ssl,
            dest_bucket=args.dest_bucket,
            dest_path=args.dest_path,
            timeout_seconds=upload_timeout,
        )
        if ok:
            LOG.info("Upload terminé avec succès.")
        else:
            LOG.error("Upload échoué.")
            sys.exit(1)
        return

    # Mode MinIO -> MinIO
    if not args.source_endpoint:
        parser.error("En mode copie MinIO->MinIO, --source-endpoint (ou MINIO_SOURCE_ENDPOINT) est requis")
    if not args.source_access_key or not args.source_secret_key:
        parser.error("Identifiants source requis (--source-access-key, --source-secret-key ou env)")
    if not args.source_bucket or not args.source_path:
        parser.error("En mode copie MinIO->MinIO, --source-bucket et --source-path sont requis")

    ok = move_file_between_endpoints(
        source_endpoint=args.source_endpoint,
        source_access_key=args.source_access_key,
        source_secret_key=args.source_secret_key,
        source_use_ssl=args.source_ssl,
        source_bucket=args.source_bucket,
        source_path=args.source_path,
        dest_endpoint=args.dest_endpoint,
        dest_access_key=args.dest_access_key,
        dest_secret_key=args.dest_secret_key,
        dest_use_ssl=args.dest_ssl,
        dest_bucket=args.dest_bucket,
        dest_path=args.dest_path,
        delete_source=args.delete_source,
        timeout_seconds=args.timeout,
    )
    if ok:
        LOG.info("Copie terminée avec succès.")
    else:
        LOG.error("Copie échouée.")
        sys.exit(1)


if __name__ == "__main__":
    main()
