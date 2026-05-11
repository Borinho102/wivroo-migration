#!/usr/bin/env python3
"""
Script pour tester les identifiants MinIOManager et l'upload de fichier.

Vérifie :
  1. Connexion au serveur MinIO (création du client)
  2. Accès au bucket (existence ou création)
  3. Upload d'un fichier test
  4. Lecture de l'objet uploadé (round-trip)
  5. Suppression de l'objet test (nettoyage)

Usage :
  # Variables d'environnement (recommandé)
  export MINIO_ENDPOINT=localhost:9000
  export MINIO_ACCESS_KEY=wivroo-admin
  export MINIO_SECRET_KEY=wivroo-minio-password-2025

  # Ligne de commande
  python test_minio_credentials.py

  # Avec paramètres explicites
  python test_minio_credentials.py --endpoint 144.126.222.167:9000 \\
      --bucket wivroo-search-pr --access-key wivroo-admin --secret-key xxx

  # Avec SSL
  python test_minio_credentials.py --endpoint minio.example.com:443 --ssl
"""

import os
import sys
import argparse
from datetime import datetime

# Réutiliser le MinIOManager du projet (comme minio_move_file.py)
from migrate_missing_images import MinIOManager


def _log(msg: str, ok: bool | None = None) -> None:
    if ok is True:
        print(f"  ✓ {msg}")
    elif ok is False:
        print(f"  ✗ {msg}")
    else:
        print(f"  — {msg}")


def test_credentials(
    endpoint: str,
    access_key: str,
    secret_key: str,
    use_ssl: bool,
    bucket: str,
    timeout_seconds: int | None = 30,
    skip_cleanup: bool = False,
) -> bool:
    """
    Exécute les tests : connexion, bucket, upload, lecture, nettoyage.

    Returns:
        True si tous les tests passent, False sinon.
    """
    test_object_name = f"test/minio_credentials_test_{datetime.utcnow().strftime('%Y%m%d_%H%M%S')}.txt"
    test_content = b"MinIOManager credentials test - upload OK\n"

    print("MinIO – Test des identifiants et upload")
    print("=" * 50)
    print(f"  Endpoint : {endpoint}")
    print(f"  Bucket   : {bucket}")
    print(f"  SSL      : {use_ssl}")
    print()

    # 1. Connexion (création du client MinIO)
    print("[1/5] Connexion au serveur MinIO…")
    manager = MinIOManager(
        endpoint=endpoint,
        access_key=access_key,
        secret_key=secret_key,
        use_ssl=use_ssl,
        timeout_seconds=timeout_seconds,
    )
    if not manager.client:
        _log("Échec : client MinIO non initialisé (vérifier endpoint et identifiants).", ok=False)
        return False
    _log("Client MinIO initialisé.", ok=True)
    print()

    # 2. Bucket existe ou création
    print("[2/5] Vérification du bucket…")
    try:
        if manager.bucket_exists(bucket):
            _log(f"Le bucket '{bucket}' existe.", ok=True)
        else:
            _log(f"Le bucket '{bucket}' n'existe pas, tentative de création…", ok=None)
            if manager.make_bucket(bucket):
                _log(f"Bucket '{bucket}' créé.", ok=True)
            else:
                _log(f"Impossible de créer le bucket '{bucket}'.", ok=False)
                return False
    except Exception as e:
        _log(f"Erreur bucket : {e}", ok=False)
        return False
    print()

    # 3. Upload
    print("[3/5] Upload d'un fichier test…")
    if not manager.put_object(
        bucket,
        test_object_name,
        test_content,
        content_type="text/plain",
    ):
        _log("Échec de l'upload.", ok=False)
        return False
    _log(f"Upload OK : {bucket}/{test_object_name}", ok=True)
    print()

    # 4. Lecture (round-trip)
    print("[4/5] Lecture de l'objet uploadé…")
    data = manager.get_object(bucket, test_object_name)
    if data is None:
        _log("Échec de la lecture de l'objet.", ok=False)
        if not skip_cleanup:
            manager.remove_object(bucket, test_object_name)
        return False
    if data != test_content:
        _log("Le contenu lu ne correspond pas au contenu envoyé.", ok=False)
        if not skip_cleanup:
            manager.remove_object(bucket, test_object_name)
        return False
    _log(f"Lecture OK ({len(data)} octets).", ok=True)
    print()

    # 5. Nettoyage
    print("[5/5] Nettoyage (suppression de l'objet test)…")
    if skip_cleanup:
        _log("Nettoyage ignoré (--no-cleanup).", ok=None)
    else:
        if manager.remove_object(bucket, test_object_name):
            _log("Objet test supprimé.", ok=True)
        else:
            _log("Suppression échouée (objet peut rester dans le bucket).", ok=False)
    print()

    print("=" * 50)
    print("  Tous les tests sont passés.")
    return True


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Tester les identifiants MinIOManager et l'upload vers MinIO.",
        epilog="Les identifiants peuvent aussi être fournis par variables d'environnement.",
    )
    parser.add_argument(
        "--endpoint", "-e",
        type=str,
        default=os.getenv("MINIO_ENDPOINT", os.getenv("MINIO_DEST_ENDPOINT", "")),
        help="Endpoint MinIO (ex: localhost:9000). Env: MINIO_ENDPOINT ou MINIO_DEST_ENDPOINT",
    )
    parser.add_argument(
        "--access-key",
        type=str,
        default=os.getenv("MINIO_ACCESS_KEY", os.getenv("MINIO_DEST_ACCESS_KEY", "")),
        help="Clé d'accès. Env: MINIO_ACCESS_KEY ou MINIO_DEST_ACCESS_KEY",
    )
    parser.add_argument(
        "--secret-key",
        type=str,
        default=os.getenv("MINIO_SECRET_KEY", os.getenv("MINIO_DEST_SECRET_KEY", "")),
        help="Clé secrète. Env: MINIO_SECRET_KEY ou MINIO_DEST_SECRET_KEY",
    )
    parser.add_argument(
        "--ssl",
        action="store_true",
        help="Utiliser HTTPS",
    )
    parser.add_argument(
        "--bucket", "-b",
        type=str,
        default=os.getenv("MINIO_BUCKET", "wivroo-search"),
        help="Nom du bucket à utiliser pour le test. Env: MINIO_BUCKET",
    )
    parser.add_argument(
        "--timeout", "-t",
        type=int,
        default=30,
        metavar="SECONDS",
        help="Timeout connexion/lecture en secondes (défaut: 30)",
    )
    parser.add_argument(
        "--no-cleanup",
        action="store_true",
        help="Ne pas supprimer l'objet test après le test",
    )

    args = parser.parse_args()

    if not args.endpoint:
        parser.error("L'endpoint est requis (--endpoint ou MINIO_ENDPOINT / MINIO_DEST_ENDPOINT)")
    if not args.access_key or not args.secret_key:
        parser.error("Identifiants requis (--access-key, --secret-key ou variables d'environnement)")

    ok = test_credentials(
        endpoint=args.endpoint,
        access_key=args.access_key,
        secret_key=args.secret_key,
        use_ssl=args.ssl,
        bucket=args.bucket,
        timeout_seconds=args.timeout,
        skip_cleanup=args.no_cleanup,
    )
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
