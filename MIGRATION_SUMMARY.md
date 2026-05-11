# 📊 Résumé des changements - Version 2.0

## 🎯 Changement principal : Relation bidirectionnelle One-to-Many

### Avant (v1.0)
```
┌──────────────────┐                    ┌──────────────────┐
│      User        │                    │      Store       │
├──────────────────┤                    ├──────────────────┤
│ _id: ABC123      │                    │ _id: ABC123      │
│ store: ABC123 ───┼───────────────────►│ (même ID)        │
│                  │                    │                  │
│                  │                    │                  │
└──────────────────┘                    └──────────────────┘
    One-to-One - Un utilisateur = un store
```

### Après (v2.0)
```
┌──────────────────┐                    ┌──────────────────┐
│      User        │                    │     Store #1     │
├──────────────────┤                    ├──────────────────┤
│ _id: ABC123      │◄───────────────────│ user: ABC123     │
│ stores: [        │                    │ _id: XYZ789      │
│   XYZ789 ───────►│                    │                  │
│   DEF456         │                    └──────────────────┘
│ ]                │                    ┌──────────────────┐
└──────────────────┘                    │     Store #2     │
       │                                ├──────────────────┤
       └────────────────────────────────│ user: ABC123     │
                                        │ _id: DEF456      │
                                        │                  │
                                        └──────────────────┘
    Bidirectionnel One-to-Many - Un utilisateur peut avoir plusieurs stores
```

## 📝 Code amélioré

### Créer un store

#### AVANT (v1.0)
```python
# Store avec le même _id que l'utilisateur
db.stores.insert_one({
    '_id': user_id,  # Même ID !
    'shop_name': 'Mon Store'
})

# Limité à un seul store par utilisateur
```

#### APRÈS (v2.0)
```python
# 1. Créer le store avec son propre _id
result = db.stores.insert_one({
    'user': user_id,
    'shop_name': 'Mon Store'
})
store_id = result.inserted_id

# 2. Ajouter au tableau stores de l'utilisateur
db.users.update_one(
    {'_id': user_id},
    {'$addToSet': {'stores': store_id}}
)

# Supporte plusieurs stores !
```

### Récupérer les stores d'un utilisateur

#### AVANT (v1.0)
```python
# Un seul store par utilisateur
store = db.stores.find_one({'_id': user_id})
```

#### APRÈS (v2.0)
```python
# Option 1: Via le tableau stores (rapide)
user = db.users.find_one({'_id': user_id})
store_ids = user.get('stores', [])
stores = list(db.stores.find({'_id': {'$in': store_ids}}))

# Option 2: Via le champ user
stores = list(db.stores.find({'user': user_id}))

# Multiple stores supportés !
```

## ✅ Avantages de v2.0

| Aspect | v1.0 | v2.0 |
|--------|------|------|
| **Stores par user** | 1 seul | Illimités |
| **IDs uniques** | Réutilise user_id | Génère des _id uniques |
| **Flexibilité** | Limitée | Grande |
| **Accès aux stores** | `user_id` seulement | Tableau `stores` OU champ `user` |
| **Scalabilité** | Non | Excellente |
| **Relation** | One-to-One | One-to-Many |

## 🚀 Première migration

Pour migrer de v1.0 vers v2.0 :

```bash
# Lancer le script de migration
python migrate_stores.py
```

**Résultat attendu :**
```
📊 Found 16 partenaire users to migrate

[1/16] Processing user: 68d17f5f38ad4e280e8bb32a
   ✓ Store created: Lumina Store
   ✓ Store linked to user (store_id: 675c1a2b3d4e5f6a7b8c9d0e)

...

============================================================
   ✅ STORE MIGRATION COMPLETE!
============================================================
   - Stores created: 16
   - Users updated: 16
   - Errors: 0
   - Total processed: 16
============================================================
```

## 📚 Structure des données finale

### Collection `users`
```json
{
  "_id": ObjectId("68d17f5f38ad4e280e8bb32a"),
  "whatsapp_number": "+237698664822",
  "user_type": "partenaire",
  "shop_name": "Lumina Store",
  "city": "yaounde",
  "adress": "Montee Anne Rouge",
  "stores": [                                      // 👈 Tableau des IDs de stores
    ObjectId("675c1a2b3d4e5f6a7b8c9d0e"),
    ObjectId("675c2b3c4d5e6f7a8b9c0d1f")
  ]
}
```

### Collection `stores`
```json
{
  "_id": ObjectId("675c1a2b3d4e5f6a7b8c9d0e"),
  "user": ObjectId("68d17f5f38ad4e280e8bb32a"),  // 👈 Seule référence
  "shop_name": "Lumina Store",
  "address": "Montee Anne Rouge",
  "city": "yaounde",
  "logo": null,
  "createdAt": ISODate("2025-09-22T16:54:55.961Z"),
  "updatedAt": ISODate("2025-11-21T08:24:01.939Z")
}
```

## 🔍 Requêtes courantes

### Trouver tous les stores d'un utilisateur
```javascript
db.stores.find({ user: ObjectId("68d17f5f38ad4e280e8bb32a") })
```

### Compter les stores d'un utilisateur
```javascript
db.stores.countDocuments({ user: ObjectId("68d17f5f38ad4e280e8bb32a") })
```

### Trouver les utilisateurs qui ont des stores
```javascript
// Utiliser une agrégation
db.users.aggregate([
  {
    $lookup: {
      from: "stores",
      localField: "_id",
      foreignField: "user",
      as: "user_stores"
    }
  },
  {
    $match: {
      "user_stores": { $ne: [] }
    }
  }
])
```

### Trouver un store avec les infos de l'utilisateur
```javascript
db.stores.aggregate([
  {
    $lookup: {
      from: "users",
      localField: "user",
      foreignField: "_id",
      as: "owner"
    }
  },
  {
    $unwind: "$owner"
  }
])
```

## 🎯 Recommandations

1. ✅ **Utilisez v2.1** pour toutes les nouvelles migrations
2. ✅ **Migrez vers v2.1** si vous utilisez v2.0
3. ✅ **Utilisez des indexes** pour optimiser les requêtes :
   ```javascript
   db.stores.createIndex({ user: 1 })
   ```
4. ✅ **Utilisez $lookup** pour les jointures si nécessaire
5. ✅ **Ne stockez pas les IDs de stores** dans les utilisateurs

## 📞 Questions fréquentes

### Q: Quelle différence entre v1.0 et v2.0 ?
**R:** v1.0 = un store par utilisateur avec le même _id. v2.0 = plusieurs stores possible avec des _id uniques.

### Q: Comment savoir combien de stores a un utilisateur ?
**R:** Option 1: `len(user['stores'])` ou Option 2: `db.stores.countDocuments({ user: user_id })`

### Q: Dois-je maintenir les deux références (user.stores ET store.user) ?
**R:** Oui ! La relation bidirectionnelle permet un accès rapide dans les deux sens.

### Q: Que se passe-t-il si les références ne sont pas synchronisées ?
**R:** Utilisez toujours `$addToSet` lors de l'ajout d'un store pour maintenir la cohérence.

### Q: Je peux avoir des stores sans utilisateur ?
**R:** Non, le champ `user` est obligatoire dans chaque store.

