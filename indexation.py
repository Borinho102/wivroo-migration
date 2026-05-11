#!/usr/bin/env python3
"""
Réindexation pour **MongoDB Atlas Vector Search**, alignée sur le pipeline actuel du backend
(`src/lib/product-search/`, `product-embedding-text.ts`, `embeddings.ts`).

1. **Texte canonique** : comme `buildProductEmbeddingText` — nom, description, tags, specifications
   uniquement (pas condition, catégorie, boutique, prix : filtrés côté requête Atlas / Groq).
2. **Embedding** : Ollama (`/api/embed`), préfixe passage E5 si modèle E5 — comme `buildSearchVector`.
3. Écrit **`search_vector`** sur chaque document `products` (lu par `$vectorSearch` dans
   `atlas-vector-products.ts`).
4. Optionnel : index Atlas **`search_vector_index`**. Filtres indexés par défaut : **`is_active`**,
   **`categories`** (backend `ATLAS_VECTOR_SEARCH_USE_INDEX_FILTER=true`). Surcharge :
   `ATLAS_VECTOR_INDEX_FILTER_PATHS` (CSV) ou `--atlas-filter-paths`.

Côté API : Groq → Ollama (requête) → Atlas + cache Redis. Ce script ne remplit que les **vecteurs produits**.

Variables utiles (`.env` du backend) :

- `MONGODB_URI`, `OLLAMA_BASE_URL`, `OLLAMA_EMBEDDING_MODEL`, `ENABLE_EMBEDDINGS` / `ENABLE_OLLAMA_EMBEDDINGS`
- `ATLAS_VECTOR_SEARCH_INDEX_NAME` / `ATLAS_VECTOR_INDEX_NAME` (défaut `search_vector_index`)
- `ATLAS_VECTOR_INDEX_FILTER_PATHS` — ex. `is_active,categories`
- `ATLAS_VECTOR_NUM_DIMENSIONS`, `ATLAS_VECTOR_SIMILARITY`, `ATLAS_VECTOR_CREATE_INDEX`

Exemples :

    python indexation.py --dry-run
    python indexation.py --limit 50
    python indexation.py --create-atlas-index --vector-dim 1024
    python indexation.py --create-atlas-index-only --vector-dim 1024

Note : `OLLAMA_BASE_URL` avec `host.docker.internal` → `127.0.0.1` hors Docker
(`OLLAMA_FORCE_DOCKER_INTERNAL=true` pour désactiver).

Référence : voir `atlas-vector-products.ts` pour `$vectorSearch` + filtres `is_active` / `categories`.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from bson import ObjectId
from pymongo import MongoClient, UpdateOne
from pymongo.errors import OperationFailure, PyMongoError
from pymongo.operations import SearchIndexModel
from pymongo.read_preferences import ReadPreference

try:
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None  # type: ignore

# --- Aligné sur src/lib/embeddings.ts ---
DEFAULT_OLLAMA_EMBEDDING_MODEL = "snowflake-arctic-embed2"
DEFAULT_ATLAS_INDEX_NAME = "search_vector_index"
# snowflake-arctic-embed2 (Ollama) → 1024 dims en pratique ; surcharger si ton modèle diffère
DEFAULT_VECTOR_DIMENSIONS = 1024


def _migration_dir() -> Path:
    return Path(__file__).resolve().parent


def default_backend_env_path() -> Path:
    return _migration_dir().parent / "IdeaProjects" / "wivroo-search-backend" / ".env"


def load_env_file(path: Path) -> None:
    if not path.is_file():
        print(f"⚠️  Fichier .env introuvable: {path}", file=sys.stderr)
        return
    if load_dotenv:
        load_dotenv(path, override=False)
        print(f"✓ Variables chargées depuis {path}")
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            k, _, v = line.partition("=")
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k and k not in os.environ:
                os.environ[k] = v
    print(f"✓ Variables chargées (parser basique) depuis {path}")


def _running_inside_docker() -> bool:
    try:
        return Path("/.dockerenv").is_file()
    except OSError:
        return False


def normalize_ollama_base_url_when_on_host(url: str) -> tuple[str, bool]:
    """
    Remplace host.docker.internal (ou gateway.docker.internal) par 127.0.0.1 lorsque le script
    s'exécute sur l'hôte : ce hostname n'est résolu que depuis un conteneur Docker.

    Retourne (url_ajustée, a_été_modifiée).
    """
    from urllib.parse import urlparse, urlunparse

    if os.getenv("OLLAMA_FORCE_DOCKER_INTERNAL", "").strip().lower() == "true":
        return url.rstrip("/"), False
    u = url.strip()
    if not u:
        return u, False
    p = urlparse(u)
    host = (p.hostname or "").lower()
    if host not in ("host.docker.internal", "gateway.docker.internal"):
        return u.rstrip("/"), False
    if _running_inside_docker():
        return u.rstrip("/"), False
    port = p.port
    netloc = f"127.0.0.1:{port}" if port else "127.0.0.1"
    fixed = urlunparse((p.scheme or "http", netloc, p.path or "", p.params, p.query, p.fragment))
    return fixed.rstrip("/"), True


def get_mongo_client(connection_string: str, timeout_ms: int = 30000) -> MongoClient:
    return MongoClient(
        connection_string,
        serverSelectionTimeoutMS=timeout_ms,
        connectTimeoutMS=10000,
        socketTimeoutMS=120000,
        read_preference=ReadPreference.PRIMARY,
    )


def resolve_database_name(uri: str, explicit: Optional[str]) -> str:
    if explicit:
        return explicit
    env_db = os.getenv("MONGODB_DB_NAME", "").strip()
    if env_db:
        return env_db
    from urllib.parse import urlparse

    p = urlparse(uri)
    path = (p.path or "").strip("/")
    if path:
        return path.split("/")[0]
    return "wivroo-search"


def model_string_looks_like_e5(model_lower: str) -> bool:
    return (
        "multilingual-e5" in model_lower
        or "e5-large" in model_lower
        or "e5-base" in model_lower
        or "e5-small" in model_lower
        or "intfloat/e5" in model_lower
    )


def should_use_e5_passage_prefix_for_ollama(ollama_model: str) -> bool:
    if os.getenv("EMBEDDING_USE_E5_PREFIX", "").strip().lower() == "true":
        return True
    return model_string_looks_like_e5(ollama_model.lower())


def format_text_for_embedding_ollama(raw: str, ollama_model: str) -> str:
    text = raw.strip()
    if not should_use_e5_passage_prefix_for_ollama(ollama_model):
        return text
    prefix = (os.getenv("E5_TEXT_PREFIX") or "passage").strip().rstrip(":")
    return f"{prefix}: {text}"


def specs_to_text(specs: Any) -> str:
    """Aligné sur `specsToText` dans `product-embedding-text.ts`."""
    if not specs or not isinstance(specs, list):
        return ""
    chunks: list[str] = []
    for s in specs:
        if not isinstance(s, dict):
            continue
        chunk = f"{str(s.get('name') or '').strip()} {str(s.get('value') or '').strip()}".strip()
        if chunk:
            chunks.append(chunk)
    return " ".join(chunks)


def build_text_to_embed(product: dict) -> str:
    """Aligné sur `buildProductEmbeddingText` (product-embedding-text.ts)."""
    name = str(product.get("name") or "").strip()
    desc = str(product.get("description") or "").strip()
    tags = product.get("tags") or []
    if isinstance(tags, str):
        tags = [tags]
    tag_parts = [str(t).strip() for t in tags if t is not None and str(t).strip()]
    spec_text = specs_to_text(product.get("specifications"))
    parts = [name, desc, *tag_parts, spec_text]
    return " ".join(x for x in (p.strip() for p in parts) if x).strip()


def resolve_atlas_index_filter_paths(cli_csv: Optional[str]) -> list[str]:
    if cli_csv and cli_csv.strip():
        return [p.strip() for p in cli_csv.split(",") if p.strip()]
    raw = os.getenv("ATLAS_VECTOR_INDEX_FILTER_PATHS", "").strip()
    if raw:
        return [p.strip() for p in raw.split(",") if p.strip()]
    return ["is_active", "categories"]


def parse_ollama_embedding_json(data: dict) -> Optional[list[float]]:
    emb = data.get("embedding")
    if isinstance(emb, list) and emb and isinstance(emb[0], (int, float)):
        return [float(x) for x in emb]
    embs = data.get("embeddings")
    if isinstance(embs, list) and embs and isinstance(embs[0], list):
        inner = embs[0]
        if inner and isinstance(inner[0], (int, float)):
            return [float(x) for x in inner]
    return None


def ollama_build_vector(
    text: str,
    base_url: str,
    model: str,
    timeout_s: int = 120,
) -> list[float]:
    base = base_url.rstrip("/")
    input_text = format_text_for_embedding_ollama(text, model)
    payload = {"model": model, "input": input_text}
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/api/embed",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        print(f"   ⚠️  /api/embed HTTP {e.code}, fallback /api/embeddings — {err_body[:200]}")
        payload2 = {"model": model, "prompt": input_text}
        body2 = json.dumps(payload2).encode("utf-8")
        req2 = urllib.request.Request(
            f"{base}/api/embeddings",
            data=body2,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req2, timeout=timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8"))

    vec = parse_ollama_embedding_json(data)
    if not vec:
        raise RuntimeError(f"Réponse Ollama inattendue: {json.dumps(data)[:500]}")
    return vec


def embeddings_enabled() -> bool:
    o = os.getenv("ENABLE_OLLAMA_EMBEDDINGS", "").strip().lower() == "true"
    e = os.getenv("ENABLE_EMBEDDINGS", "").strip().lower() == "true"
    return o or e


def list_atlas_search_index_names(coll) -> list[str]:
    names: list[str] = []
    try:
        for doc in coll.list_search_indexes():
            n = doc.get("name")
            if n:
                names.append(str(n))
    except PyMongoError:
        raise
    return names


def build_atlas_vector_definition(
    vector_path: str,
    num_dimensions: int,
    similarity: str,
    filter_paths: list[str],
) -> dict[str, Any]:
    fields: list[dict[str, Any]] = [
        {
            "type": "vector",
            "path": vector_path,
            "numDimensions": num_dimensions,
            "similarity": similarity,
        }
    ]
    for p in filter_paths:
        fields.append({"type": "filter", "path": p})
    return {"fields": fields}


def ensure_atlas_vector_search_index(
    coll,
    index_name: str,
    num_dimensions: int,
    similarity: str,
    vector_path: str = "search_vector",
    filter_paths: Optional[list[str]] = None,
    recreate_if_exists: bool = True,
    dry_run: bool = False,
) -> bool:
    """
    Crée l’index Atlas `vectorSearch`.
    Si `recreate_if_exists=True`, supprime d'abord l'index existant (même nom) avant recréation.
    Retourne True si créé (ou conservé), False en échec.
    """
    filter_paths = filter_paths or ["is_active", "categories"]
    definition = build_atlas_vector_definition(vector_path, num_dimensions, similarity, filter_paths)

    if dry_run:
        print(f"   [DRY-RUN] Atlas vectorSearch index name={index_name!r} definition={json.dumps(definition)}")
        return True

    try:
        existing = set(list_atlas_search_index_names(coll))
    except OperationFailure as e:
        print(
            f"✗ list_search_indexes / Atlas : {e}\n"
            f"  → Souvent : cluster Mongo **non Atlas** ou version < 7.0. "
            f"Tu peux quand même remplir `search_vector` ; crée l’index vectoriel depuis l’UI Atlas si besoin.",
            file=sys.stderr,
        )
        return False

    if index_name in existing:
        if not recreate_if_exists:
            print(f"✓ Index Atlas vectorSearch « {index_name} » déjà présent (conservé)")
            return True
        try:
            print(f"→ Suppression de l’index Atlas existant « {index_name} » avant recréation…")
            coll.drop_search_index(index_name)
            print(f"✓ Index Atlas « {index_name} » supprimé")
        except OperationFailure as e:
            print(f"✗ drop_search_index({index_name!r}) : {e}", file=sys.stderr)
            return False

    model = SearchIndexModel(
        definition=definition,
        name=index_name,
        type="vectorSearch",
    )
    try:
        coll.create_search_index(model)
        print(
            f"✓ Demande de création d’index « {index_name} » envoyée (Atlas construit l’index en arrière-plan ; "
            f"vérifie l’onglet Search Indexes sur Atlas)."
        )
        return True
    except OperationFailure as e:
        print(f"✗ create_search_index : {e}", file=sys.stderr)
        print_atlas_index_json_fallback(index_name, definition)
        return False


def print_atlas_index_json_fallback(index_name: str, definition: dict[str, Any]) -> None:
    print(
        "\n--- Recopie manuelle (Atlas UI → Search → Create index → JSON) ---\n"
        f'Nom suggéré : "{index_name}"\n'
        f"Type : vector search\n"
        f"Définition :\n{json.dumps(definition, indent=2)}\n",
        file=sys.stderr,
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Remplir search_vector pour MongoDB Atlas Vector Search (remplace tout besoin Qdrant côté données)."
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Chemin vers wivroo-search-backend/.env",
    )
    parser.add_argument("--database", "-d", default=None, help="Nom de la base Mongo")
    parser.add_argument("--collection", "-c", default="products", help="Collection produits")
    parser.add_argument("--mongo-uri", default=None, help="URI Mongo (défaut: MONGODB_URI)")
    parser.add_argument("--ollama-base-url", default=None, help="URL Ollama")
    parser.add_argument("--ollama-model", default=None, help="Modèle embedding Ollama")
    parser.add_argument("--limit", type=int, default=0, help="Max produits (0 = tous)")
    parser.add_argument("--dry-run", action="store_true", help="Ne pas écrire en base ni créer d’index")
    parser.add_argument("--sleep", type=float, default=0.0, help="Pause entre chaque produit (secondes)")
    parser.add_argument("--product-id", default=None, help="Un seul ObjectId hex 24")
    parser.add_argument(
        "--vector-field",
        default="search_vector",
        help="Champ array de floats sur le document (défaut: search_vector, attendu par le backend)",
    )
    parser.add_argument(
        "--create-atlas-index",
        action="store_true",
        help="Créer l’index Atlas vectorSearch (nécessite cluster Atlas). "
        "Dimensions : --vector-dim ou ATLAS_VECTOR_NUM_DIMENSIONS, sinon déduit du 1er embedding.",
    )
    parser.add_argument(
        "--create-atlas-index-only",
        action="store_true",
        help="Uniquement créer l’index Atlas (pas d’embedding). Exige --vector-dim ou ATLAS_VECTOR_NUM_DIMENSIONS.",
    )
    parser.add_argument(
        "--keep-existing-atlas-index",
        action="store_true",
        help=(
            "Ne pas supprimer/recréer l’index Atlas s’il existe déjà. "
            "Par défaut, le script recrée l’index pour éviter les dérives dev/prod."
        ),
    )
    parser.add_argument(
        "--atlas-index-name",
        default=None,
        help=(
            f"Nom de l’index vectoriel (défaut: {DEFAULT_ATLAS_INDEX_NAME} ou "
            "ATLAS_VECTOR_SEARCH_INDEX_NAME / ATLAS_VECTOR_INDEX_NAME)"
        ),
    )
    parser.add_argument(
        "--vector-dim",
        type=int,
        default=0,
        help="Nombre de dimensions des vecteurs (recommandé si --create-atlas-index-only)",
    )
    parser.add_argument(
        "--atlas-similarity",
        default=None,
        choices=("cosine", "dotProduct", "euclidean"),
        help="Mesure de similarité Atlas (défaut: cosine ou ATLAS_VECTOR_SIMILARITY)",
    )
    parser.add_argument(
        "--atlas-filter-paths",
        default=None,
        help="Champs filter index Atlas (CSV). Défaut is_active,categories ou ATLAS_VECTOR_INDEX_FILTER_PATHS",
    )
    args = parser.parse_args()

    env_path = args.env_file or Path(os.getenv("WIVROO_BACKEND_ENV_FILE", "") or default_backend_env_path())
    load_env_file(env_path)

    atlas_index_name = (
        (args.atlas_index_name or "").strip()
        or os.getenv("ATLAS_VECTOR_SEARCH_INDEX_NAME", "").strip()
        or os.getenv("ATLAS_VECTOR_INDEX_NAME", "").strip()
        or DEFAULT_ATLAS_INDEX_NAME
    )
    atlas_similarity = (
        args.atlas_similarity
        or os.getenv("ATLAS_VECTOR_SIMILARITY", "").strip()
        or "cosine"
    )
    atlas_filter_paths = resolve_atlas_index_filter_paths(args.atlas_filter_paths)
    env_create = os.getenv("ATLAS_VECTOR_CREATE_INDEX", "").strip().lower() == "true"
    want_atlas_index = args.create_atlas_index or args.create_atlas_index_only or env_create

    env_dim = os.getenv("ATLAS_VECTOR_NUM_DIMENSIONS", "").strip()
    configured_dim = args.vector_dim if args.vector_dim > 0 else (int(env_dim) if env_dim.isdigit() else 0)

    if args.create_atlas_index_only:
        if not configured_dim or configured_dim < 8:
            print(
                "✗ --create-atlas-index-only exige --vector-dim ou ATLAS_VECTOR_NUM_DIMENSIONS (ex. 1024).",
                file=sys.stderr,
            )
            return 1

    mongo_uri = (
        args.mongo_uri
        or os.getenv("MONGODB_URI", "").strip()
        or os.getenv("DATABASE_URL", "").strip()
    )
    if not mongo_uri:
        print("✗ Définis MONGODB_URI ou DATABASE_URL (ou --mongo-uri).", file=sys.stderr)
        return 1

    if not args.create_atlas_index_only:
        if not embeddings_enabled():
            print(
                "✗ Active ENABLE_OLLAMA_EMBEDDINGS=true ou ENABLE_EMBEDDINGS=true dans le .env du backend.",
                file=sys.stderr,
            )
            return 1

    ollama_base = (
        args.ollama_base_url or os.getenv("OLLAMA_BASE_URL", "").strip() or "http://127.0.0.1:11434"
    ).rstrip("/")
    ollama_base, ollama_host_rewritten = normalize_ollama_base_url_when_on_host(ollama_base)
    ollama_model = (
        args.ollama_model or os.getenv("OLLAMA_EMBEDDING_MODEL", "").strip() or DEFAULT_OLLAMA_EMBEDDING_MODEL
    )

    db_name = resolve_database_name(mongo_uri, args.database)
    print(f"→ Mongo (Atlas Vector Search / données) : base={db_name}  |  collection={args.collection}")
    if not args.create_atlas_index_only:
        if ollama_host_rewritten:
            print(
                "ℹ️  Ollama : host.docker.internal → 127.0.0.1 (exécution hors Docker). "
                "OLLAMA_FORCE_DOCKER_INTERNAL=true pour garder l’URL du .env."
            )
        print(f"→ Ollama : {ollama_base}  |  modèle={ollama_model}")

    client = get_mongo_client(mongo_uri)
    try:
        client.admin.command("ping")
    except Exception as e:
        print(f"✗ Connexion Mongo impossible: {e}", file=sys.stderr)
        return 1

    db = client[db_name]
    coll = db[args.collection]

    if args.create_atlas_index_only:
        ok = ensure_atlas_vector_search_index(
            coll,
            atlas_index_name,
            configured_dim,
            atlas_similarity,
            vector_path=args.vector_field,
            filter_paths=atlas_filter_paths,
            recreate_if_exists=not args.keep_existing_atlas_index,
            dry_run=args.dry_run,
        )
        return 0 if ok else 3

    # Réindexation des vecteurs + optionnel création index Atlas
    query: dict[str, Any] = {}
    if args.product_id:
        pid = args.product_id.strip()
        if len(pid) == 24:
            query["_id"] = ObjectId(pid)
        else:
            print("✗ --product-id doit être un ObjectId hex 24 caractères.", file=sys.stderr)
            return 1

    cursor = coll.find(
        query,
        {"name": 1, "description": 1, "tags": 1, "specifications": 1},
    )
    products = list(cursor)
    if args.limit and args.limit > 0:
        products = products[: args.limit]

    print(f"→ {len(products)} produit(s) à traiter")
    if args.dry_run:
        print("   [DRY-RUN] aucune écriture Mongo")

    atlas_index_created = False
    bulk_ops: list[UpdateOne] = []
    ok, err = 0, 0

    for i, product in enumerate(products, 1):
        _id = product["_id"]
        text = build_text_to_embed(product)
        try:
            vec = ollama_build_vector(text, ollama_base, ollama_model)
        except Exception as e:
            print(f"   ✗ [{i}] {_id} embedding: {e}")
            err += 1
            continue

        dim = len(vec)
        if want_atlas_index and not atlas_index_created:
            eff_dim = configured_dim if configured_dim > 0 else dim
            if configured_dim > 0 and configured_dim != dim:
                print(
                    f"⚠️  --vector-dim={configured_dim} mais l’embedding a {dim} dimensions ; "
                    f"utilisation de {dim} pour l’index Atlas.",
                    file=sys.stderr,
                )
                eff_dim = dim
            if ensure_atlas_vector_search_index(
                coll,
                atlas_index_name,
                eff_dim,
                atlas_similarity,
                vector_path=args.vector_field,
                filter_paths=atlas_filter_paths,
                recreate_if_exists=not args.keep_existing_atlas_index,
                dry_run=args.dry_run,
            ):
                atlas_index_created = True
            else:
                atlas_index_created = True  # éviter de retenter à chaque produit

        if args.dry_run:
            print(f"   [DRY-RUN] {_id} → dim={dim}")
            ok += 1
        else:
            bulk_ops.append(UpdateOne({"_id": _id}, {"$set": {args.vector_field: vec}}))
            ok += 1
            if len(bulk_ops) >= 50:
                coll.bulk_write(bulk_ops, ordered=False)
                bulk_ops.clear()
                print(f"   … {i}/{len(products)} écrits")

        if args.sleep > 0:
            time.sleep(args.sleep)

    if bulk_ops and not args.dry_run:
        coll.bulk_write(bulk_ops, ordered=False)

    if want_atlas_index and not atlas_index_created and len(products) == 0:
        d = configured_dim if configured_dim > 0 else DEFAULT_VECTOR_DIMENSIONS
        print(f"→ Aucun produit ; tentative création index Atlas avec dimensions={d} (fallback)")
        ensure_atlas_vector_search_index(
            coll,
            atlas_index_name,
            d,
            atlas_similarity,
            vector_path=args.vector_field,
            filter_paths=atlas_filter_paths,
            recreate_if_exists=not args.keep_existing_atlas_index,
            dry_run=args.dry_run,
        )

    print(f"✓ Terminé: {ok} OK, {err} erreurs")
    return 0 if err == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
