# 🚀 Guide de démarrage rapide - Migration Wivroo

## 📦 Installation (une seule fois)

```bash
# 1. Activer l'environnement virtuel
source .venv/bin/activate

# 2. Installer les dépendances
pip install -r requirements.txt
```

## 🎯 Ordre d'exécution des scripts

### Étape 1 : Migration des fichiers produits
```bash
python script.py
```
- ⏱️ Durée : ~2-5 minutes
- 📁 Réorganise les fichiers dans MinIO
- 💾 Met à jour les chemins dans MongoDB

### Étape 2 : Migration des stores
```bash
python migrate_stores.py
```
- ⏱️ Durée : ~1-2 minutes
- 🏪 Crée un store pour chaque utilisateur partenaire
- 🔗 Lie les stores aux utilisateurs via le champ `user`


## 📊 Résultats attendus

### Script 1 (script.py)
```
✅ MIGRATION COMPLETE!
   - Products updated: 254
   - Images updated: 508
   - Videos updated: 42
```

### Script 2 (migrate_stores.py)
```
✅ STORE MIGRATION COMPLETE!
   - Stores created: 16
   - Errors: 0
   - Total processed: 16
```


## 🔍 Vérification post-migration

### Vérifier les stores créés
```javascript
// Dans MongoDB
use wivroo-db

// Compter les stores
db.stores.count()

// Voir un exemple de store
db.stores.findOne()

// Résultat attendu :
{
  "_id": ObjectId("..."),
  "user": ObjectId("68d17f5f38ad4e280e8bb32a"),
  "shop_name": "Lumina Store",
  "address": "Montee Anne Rouge",
  "city": "yaounde",
  ...
}
```

### Vérifier les fichiers produits
```javascript
// Voir un exemple de produit
db.products.findOne()

// Les chemins doivent être au nouveau format :
{
  "_id": ObjectId("..."),
  "images": [
    "http://.../products/{user_id}/{product_id}/images/photo.jpg"
  ],
  "video": "http://.../products/{user_id}/{product_id}/videos/demo.mp4"
}
```

## 🛠️ Scripts utilitaires

### Ajouter un store supplémentaire
```bash
python add_store_example.py
```

Ou manuellement :
```python
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime

client = MongoClient('mongodb://...')
db = client['wivroo-db']

# Créer un nouveau store
db.stores.insert_one({
    'user': ObjectId('68d17f5f38ad4e280e8bb32a'),
    'shop_name': 'Nouveau Store',
    'address': 'Adresse',
    'city': 'Yaoundé',
    'logo': None,
    'createdAt': datetime.utcnow(),
    'updatedAt': datetime.utcnow()
})
```

### Lister les stores d'un utilisateur
```python
user_id = ObjectId('68d17f5f38ad4e280e8bb32a')
stores = list(db.stores.find({'user': user_id}))

print(f"L'utilisateur a {len(stores)} store(s)")
for store in stores:
    print(f"- {store['shop_name']} ({store['city']})")
```

## ⚠️ Attention

### Avant de lancer les scripts
- ✅ Faire une **sauvegarde** de la base de données
- ✅ Tester sur un environnement de **développement** d'abord
- ✅ Vérifier la **connexion** à MongoDB et MinIO

### Pendant l'exécution
- ⏸️ Les scripts font des pauses entre les lots (normal)
- ⏱️ Ne pas interrompre pendant la migration
- 📊 Surveiller les logs pour détecter les erreurs

### Après la migration
- ✅ Vérifier les résultats dans MongoDB
- ✅ Tester l'accès aux fichiers dans MinIO
- ✅ Mettre à jour votre API si nécessaire

## 🐛 Problèmes courants

### Erreur de connexion MongoDB
```
✗ Failed to connect to MongoDB
```
**Solution :** Vérifier la chaîne de connexion dans les variables d'environnement

### Erreur de connexion MinIO
```
✗ Failed to initialize MinIO client
```
**Solution :** Vérifier l'endpoint et les clés d'accès MinIO

### Aucun produit trouvé
```
📦 0 products found
```
**Solution :** Vérifier que le champ `partenaire` dans les produits est bien un String

### Store déjà existant
```
⚠ Store already exists for user ...
```
**Solution :** Normal, le script saute les doublons. Pas d'action requise.

## 📚 Documentation complète

- **README.md** : Documentation détaillée de tous les scripts
- **CHANGELOG.md** : Historique des versions et changements
- **MIGRATION_SUMMARY.md** : Résumé visuel des changements v2.1
- **QUICK_START.md** : Ce guide (démarrage rapide)

## 📞 Besoin d'aide ?

Si vous rencontrez des problèmes :
1. Consultez la section "Dépannage" du README.md
2. Vérifiez les logs d'erreur
3. Contactez l'équipe de développement

## ✅ Checklist de migration

- [ ] Sauvegarde de la base de données effectuée
- [ ] Environnement virtuel activé
- [ ] Dépendances installées
- [ ] Connexion MongoDB vérifiée
- [ ] Connexion MinIO vérifiée
- [ ] Script 1 (script.py) exécuté avec succès
- [ ] Script 2 (migrate_stores.py) exécuté avec succès
- [ ] Vérification post-migration effectuée
- [ ] API mise à jour (si nécessaire)
- [ ] Tests fonctionnels passés

---

**Dernière mise à jour :** 13 Décembre 2025 (Version 2.0)

