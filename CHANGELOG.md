# Changelog - Wivroo Migration Scripts

## Version 2.0 - 2025-12-13

### ✨ Nouvelle fonctionnalité : Relation One-to-Many User ↔ Store

Le script `migrate_stores.py` a été mis à jour pour supporter une relation **one-to-many** entre les utilisateurs et les stores.

#### 🔄 Changements principaux

**AVANT (v1.0) :**
- Un utilisateur = un store
- Store et user avaient le même `_id`
- Champ `store` (singulier) dans l'utilisateur

**APRÈS (v2.0) :**
- Un utilisateur peut avoir **plusieurs stores**
- Chaque store a son propre `_id` unique
- Champ `user` dans le store pour référencer le propriétaire
- Champ `stores` (tableau) dans l'utilisateur

#### 📊 Nouvelle structure de données

**Collection `stores` :**
```javascript
{
  "_id": ObjectId("675c1a2b3d4e5f6a7b8c9d0e"),    // Nouvel ID unique
  "user": ObjectId("68d17f5f38ad4e280e8bb32a"),   // ✨ NOUVEAU : Référence au propriétaire
  "shop_name": "Lumina Store",
  "address": "Montee Anne Rouge",
  "city": "yaounde",
  "logo": null,
  "createdAt": ISODate("..."),
  "updatedAt": ISODate("...")
}
```

**Collection `users` :**
```javascript
{
  "_id": ObjectId("68d17f5f38ad4e280e8bb32a"),
  "user_type": "partenaire",
  "shop_name": "Lumina Store",
  "stores": [                                      // ✨ NOUVEAU : Tableau d'IDs
    ObjectId("675c1a2b3d4e5f6a7b8c9d0e"),
    ObjectId("675c2b3c4d5e6f7a8b9c0d1f")         // Supporte plusieurs stores
  ]
}
```

#### 🔧 Modifications du code

##### migrate_stores.py

1. **Génération d'ID unique** pour chaque store au lieu de réutiliser l'ID utilisateur
   ```python
   # AVANT
   store_document = {
       '_id': user_id,
       ...
   }
   
   # APRÈS
   store_document = {
       'user': user_id,  # Nouveau champ
       ...
   }
   # MongoDB génère automatiquement un _id unique
   ```

2. **Utilisation de `$addToSet`** au lieu de `$set` pour ajouter le store
   ```python
   # AVANT
   update={'$set': {'store': user_id}}
   
   # APRÈS
   update={'$addToSet': {'stores': store_id}}  # Supporte plusieurs stores
   ```

3. **Détection des doublons** mise à jour
   ```python
   # AVANT
   existing_store = manager.find_one('stores', {'_id': user_id})
   
   # APRÈS
   existing_store = manager.find_one('stores', {'user': user_id})
   ```

#### 📦 Nouveaux fichiers

- **`add_store_example.py`** : Script d'exemple pour ajouter des stores supplémentaires
  - Fonction `add_store_to_user()` : Ajoute un nouveau store à un utilisateur
  - Fonction `list_user_stores()` : Liste tous les stores d'un utilisateur

#### 📖 Documentation mise à jour

- **README.md** :
  - Section "Gestion des stores multiples" ajoutée
  - Exemples de code pour ajouter des stores
  - Diagramme de la relation User ↔ Store
  - Structure des données mise à jour

#### ⚙️ Compatibilité

- ✅ **Rétrocompatible** : Les stores existants continuent de fonctionner
- ✅ **Migration sûre** : Vérifie les doublons avant de créer un store
- ✅ **Évolutif** : Supporte l'ajout de stores supplémentaires après la migration initiale

#### 🧪 Tests recommandés

1. Vérifier qu'un utilisateur peut avoir plusieurs stores
2. Tester l'ajout d'un store supplémentaire avec `add_store_example.py`
3. Vérifier que les requêtes MongoDB fonctionnent correctement avec la nouvelle structure

---

## Version 1.0 - 2025-12-13

### 🎉 Version initiale

- Script de migration des fichiers produits (`script.py`)
- Script de migration des utilisateurs vers stores (`migrate_stores.py`)
- Documentation complète (README.md)
- Fichier de dépendances (requirements.txt)

