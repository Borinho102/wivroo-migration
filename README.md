# Wivroo Migration Scripts

Ce dossier contient les scripts de migration pour la base de données et le stockage Wivroo.

## 📋 Scripts disponibles

### 1. `script.py` - Migration des fichiers produits
Réorganise les fichiers de produits (images et vidéos) dans MinIO et met à jour les chemins dans MongoDB.

**Fonctionnalités :**
- Crée une structure hiérarchique : `products/{user_id}/{product_id}/images|videos/`
- Copie les fichiers depuis l'ancienne structure vers la nouvelle
- Met à jour automatiquement les chemins dans MongoDB

**Avant :**
```
products/images/photo.jpg
products/videos/video.mp4
```

**Après :**
```
products/{user_id}/{product_id}/images/photo.jpg
products/{user_id}/{product_id}/videos/video.mp4
```

### 2. `migrate_stores.py` - Migration des utilisateurs vers stores
Crée des documents "stores" (magasins) pour tous les utilisateurs de type "partenaire".

**Fonctionnalités :**
- Crée un document `store` pour chaque utilisateur partenaire
- Génère un nouvel `_id` unique pour chaque store
- Ajoute un champ `user` dans le store pour lier au propriétaire
- Ajoute le `store_id` dans un tableau `stores` dans l'utilisateur
- **Relation bidirectionnelle one-to-many** : un utilisateur peut avoir plusieurs stores
- Récupération rapide : `user.stores` ou `db.stores.find({user: user_id})`

**Champs du store créé :**
- `_id` (généré automatiquement par MongoDB)
- `user` (référence vers l'utilisateur propriétaire)
- `shop_name`
- `address` (depuis `adress`)
- `city`
- `logo`
- `createdAt`
- `updatedAt`

## 🚀 Installation

1. Créer un environnement virtuel :
```bash
python -m venv .venv
source .venv/bin/activate  # Sur macOS/Linux
# ou
.venv\Scripts\activate  # Sur Windows
```

2. Installer les dépendances :
```bash
pip install pymongo minio
```

## 🔧 Configuration

Les scripts utilisent les variables d'environnement suivantes (avec valeurs par défaut) :

### MongoDB
- `MONGO_URI` : `mongodb://root:wivroo-mongodb-admin@147.182.247.191:32017/?authSource=admin`
- `MONGO_DB` : `wivroo-db`

### MinIO (pour script.py uniquement)
- `MINIO_ENDPOINT` : `147.182.247.191:32020`
- `MINIO_ACCESS_KEY` : `wivroo-admin`
- `MINIO_SECRET_KEY` : `wivroo-minio-password-2025`

## 📖 Utilisation

### Script 1 : Migration des fichiers produits

```bash
python script.py
```

**Étapes exécutées :**
1. Connexion à MongoDB et MinIO
2. Pour chaque utilisateur partenaire :
   - Crée la structure de dossiers
   - Copie les images et vidéos des produits
3. Met à jour les chemins dans MongoDB

**Durée estimée :** ~2-5 minutes selon le nombre de produits

### Script 2 : Migration des stores

```bash
python migrate_stores.py
```

**Étapes exécutées :**
1. Connexion à MongoDB
2. Inspection de la structure des utilisateurs (optionnel)
3. Délai de sécurité de 5 secondes (possibilité d'annuler avec Ctrl+C)
4. Pour chaque utilisateur partenaire :
   - Crée un document store
   - Lie le store à l'utilisateur

**Durée estimée :** ~1-2 minutes selon le nombre d'utilisateurs

## ⚙️ Options de personnalisation

### Modifier la taille des lots (batch size)

Dans `script.py` :
```python
process_users_in_batches(reader, manager, bucket_name, batch_size=10)
update_database_paths(reader, minio_base_url, batch_size=10)
```

Dans `migrate_stores.py` :
```python
migrate_users_to_stores(manager, batch_size=10)
```

### Désactiver l'inspection préalable

Dans `migrate_stores.py`, commentez cette ligne :
```python
# inspect_user_structure(manager)
```

### Changer le délai de sécurité

Dans `migrate_stores.py` :
```python
time.sleep(5)  # Changez le nombre de secondes
```

## 📊 Résultats attendus

### Script 1 (script.py)
```
✓ MinIO file migration completed!
✅ Database update complete!
   - Products updated: 254
   - Images updated: 508
   - Videos updated: 42
```

### Script 2 (migrate_stores.py)
```
🔍 Inspecting partenaire user structure...
📊 Statistics:
   - Total partenaire users: 16
   - Existing stores: 0
   - Users with stores linked: 0

🏪 Starting store migration...
============================================================
   ✅ STORE MIGRATION COMPLETE!
============================================================
   - Stores created: 16
   - Users updated: 16
   - Errors: 0
   - Total processed: 16
============================================================
```

## 🏪 Gestion des stores multiples

### Ajouter un nouveau store pour un utilisateur existant

Après la migration initiale, vous pouvez ajouter d'autres stores pour un utilisateur :

```python
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime

# Connexion
client = MongoClient('mongodb://...')
db = client['wivroo-db']

# ID de l'utilisateur
user_id = ObjectId('68d17f5f38ad4e280e8bb32a')

# Créer un nouveau store
new_store = {
    'user': user_id,  # Référence vers l'utilisateur
    'shop_name': 'Nouveau Store',
    'address': 'Adresse du nouveau store',
    'city': 'Yaoundé',
    'logo': None,
    'createdAt': datetime.utcnow(),
    'updatedAt': datetime.utcnow()
}

# Insérer le store
result = db.stores.insert_one(new_store)
store_id = result.inserted_id

# Ajouter le store_id au tableau 'stores' de l'utilisateur
db.users.update_one(
    {'_id': user_id},
    {'$addToSet': {'stores': store_id}}
)

print(f"Store créé avec l'ID: {store_id}")
```

### Récupérer tous les stores d'un utilisateur

```python
# Option 1: Via le champ 'stores' de l'utilisateur (plus rapide)
user = db.users.find_one({'_id': user_id})
store_ids = user.get('stores', [])
stores = list(db.stores.find({'_id': {'$in': store_ids}}))

# Option 2: Via le champ 'user' des stores
stores = list(db.stores.find({'user': user_id}))

print(f"L'utilisateur a {len(stores)} store(s)")
for store in stores:
    print(f"- {store['shop_name']} ({store['city']})")
```

### Compter les stores d'un utilisateur

```python
# Option 1: Via le tableau stores de l'utilisateur
user = db.users.find_one({'_id': user_id})
store_count = len(user.get('stores', []))

# Option 2: Via requête sur la collection stores
store_count = db.stores.count_documents({'user': user_id})

print(f"Nombre de stores: {store_count}")
```

## ⚠️ Avertissements

1. **Sauvegarde** : Faites une sauvegarde de votre base de données avant d'exécuter les scripts
2. **Test** : Testez d'abord sur un environnement de développement
3. **Réseau** : Assurez-vous d'avoir une connexion stable à MongoDB et MinIO
4. **Permissions** : Vérifiez que vous avez les droits d'accès nécessaires
5. **Relation bidirectionnelle** : Les stores sont liés aux utilisateurs via le champ `user` ET le tableau `stores`

## 🐛 Dépannage

### Erreur de connexion MongoDB
```
✗ Failed to connect to MongoDB: ...
```
**Solution :** Vérifiez la chaîne de connexion et que le serveur MongoDB est accessible

### Erreur de connexion MinIO
```
✗ Failed to initialize MinIO client: ...
```
**Solution :** Vérifiez l'endpoint, les clés d'accès et que MinIO est accessible

### Store déjà existant
```
⚠ Store already exists for user ..., skipping...
```
**Solution :** Normal, le script saute les stores déjà créés. Pas d'action requise.

### Aucun produit trouvé
```
📦 0 products found
```
**Solution :** Vérifiez que le champ `partenaire` dans la collection `products` correspond bien à l'`_id` de l'utilisateur

## 📝 Structure des données

### Collection `stores`
```json
{
  "_id": ObjectId("675c1a2b3d4e5f6a7b8c9d0e"),  // 👈 Nouvel ID unique généré
  "user": ObjectId("68d17f5f38ad4e280e8bb32a"),  // 👈 Référence vers le propriétaire
  "shop_name": "Lumina Store",
  "address": "Montee Anne Rouge",
  "city": "yaounde",
  "logo": "https://...",
  "createdAt": ISODate("2025-09-22T16:54:55.961Z"),
  "updatedAt": ISODate("2025-11-21T08:24:01.939Z")
}
```

### Collection `users` (après migration)
```json
{
  "_id": ObjectId("68d17f5f38ad4e280e8bb32a"),
  "whatsapp_number": "+237698664822",
  "user_type": "partenaire",
  "shop_name": "Lumina Store",
  "adress": "Montee Anne Rouge",
  "city": "yaounde",
  "stores": [                                    // 👈 Tableau des IDs de stores
    ObjectId("675c1a2b3d4e5f6a7b8c9d0e"),
    ObjectId("675c2b3c4d5e6f7a8b9c0d1f")
  ],
  ...
}
```

### Relation User ↔ Store

**Type :** One-to-Many Bidirectionnelle (1:N)
- Un **utilisateur** peut avoir **plusieurs stores**
- Un **store** appartient à **un seul utilisateur**
- La relation est **bidirectionnelle** : 
  - Store a un champ `user` (référence à l'utilisateur)
  - User a un tableau `stores` (liste des IDs de stores)

```
┌─────────────────┐          ┌─────────────────┐
│     User        │          │     Store #1    │
├─────────────────┤          ├─────────────────┤
│ _id: 68d17f5f   │◄─────────│ user: 68d17f5f  │
│ stores: [       │          │ _id: 675c1a2b   │
│   675c1a2b, ────┼─────────►│ shop_name: "..."│
│   675c2b3c      │          └─────────────────┘
│ ]               │               
└─────────────────┘          ┌─────────────────┐
       │                     │     Store #2    │
       │                     ├─────────────────┤
       └─────────────────────│ user: 68d17f5f  │
                             │ _id: 675c2b3c   │
                             │ shop_name: "..."│
                             └─────────────────┘

Accès rapide : user.stores ou db.stores.find({user: user_id})
```

### Collection `products` (après migration)
```json
{
  "_id": ObjectId("6920286b8ad539e9289cbe12"),
  "name": "iPhone 16 Pro",
  "partenaire": "68d17f5f38ad4e280e8bb32a",
  "images": [
    "http://.../products/68d17f5f38ad4e280e8bb32a/6920286b8ad539e9289cbe12/images/photo.jpg"
  ],
  "video": "http://.../products/68d17f5f38ad4e280e8bb32a/6920286b8ad539e9289cbe12/videos/demo.mp4"
  ...
}
```

## 📞 Support

Pour toute question ou problème, contactez l'équipe de développement.

