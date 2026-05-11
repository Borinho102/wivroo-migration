# 🔧 Script de gestion des images avec adresse IP

## 📝 Description

Ce script permet d'analyser et de remplacer automatiquement les adresses IP dans les URLs d'images et vidéos de produits par le domaine CDN `cdn.wivroo.com`.

## 🚀 Installation

Aucune installation supplémentaire nécessaire si vous avez déjà les dépendances du projet :
- `pymongo`
- `bson`

## 📖 Utilisation

### Lancer le script

```bash
python check_ip_images.py
```

### Menu principal

Le script propose 4 options :

#### 1. 🔍 Analyser et lister les produits avec IP

Cette option parcourt tous les produits et identifie ceux qui contiennent des URLs avec adresses IP.

**Affiche :**
- Nombre total de produits
- Nombre de produits avec images/vidéos contenant des IP
- Liste des adresses IP uniques trouvées
- Détails complets de chaque produit concerné

**Options d'export :**
- Console uniquement
- JSON : `products_with_ip_YYYYMMDD_HHMMSS.json`
- CSV : `products_with_ip_YYYYMMDD_HHMMSS.csv`
- JSON + CSV

#### 2. 🧪 Remplacer IP par CDN (mode test)

**Mode simulation sans modification de la base de données.**

Cette option permet de :
- Voir exactement quelles URLs seront modifiées
- Obtenir les statistiques des changements qui seraient appliqués
- Vérifier que tout est correct avant de lancer le remplacement réel

**Exemple de transformation :**
```
Avant: http://147.182.247.191:32020/wivroo-search/products/images/photo.jpg
Après: http://cdn.wivroo.com/wivroo-search/products/images/photo.jpg
```

#### 3. 🔴 Remplacer IP par CDN (mode réel)

**⚠️ ATTENTION : Cette option modifie réellement la base de données !**

- Remplace toutes les adresses IP par le domaine CDN spécifié
- Nécessite une confirmation en tapant 'OUI' en majuscules
- Affiche la progression en temps réel
- Génère un rapport JSON optionnel des modifications

**Sécurité :**
- Traitement par batch pour ne pas surcharger la base de données
- Gestion des erreurs pour chaque produit
- Rapport détaillé à la fin

#### 4. ❌ Quitter

Ferme le script proprement.

## 📊 Format des exports

### JSON
```json
{
  "timestamp": "20231216_143052",
  "summary": {
    "total_products": 1000,
    "products_with_ip": 250,
    "unique_ip_addresses": ["147.182.247.191:32020"]
  },
  "products": [
    {
      "product_id": "507f1f77bcf86cd799439011",
      "name": "Produit exemple",
      "partenaire": "user123",
      "ip_images": [...],
      "ip_videos": [...]
    }
  ]
}
```

### CSV
```csv
Product ID,Name,Partenaire,Type,URL,IP Address,Port
507f1f77bcf86cd799439011,Produit exemple,user123,image,http://...,147.182.247.191,32020
```

## 🔒 Sécurité

- **Mode test par défaut** : Toujours tester avant de modifier
- **Confirmation obligatoire** : Pour le mode réel, nécessite de taper 'OUI'
- **Sauvegarde recommandée** : Faites un backup de votre base de données avant utilisation
- **Traitement progressif** : Pauses automatiques pour ne pas surcharger le serveur

## 📈 Statistiques affichées

Le script affiche en temps réel :
- ✅ Produits mis à jour
- 🖼️ Images remplacées
- 🎥 Vidéos remplacées
- ❌ Erreurs rencontrées
- 🌐 Liste des adresses IP remplacées

## ⚡ Performance

- Traitement par batch de 50 produits
- Pauses automatiques entre les batchs (mode réel)
- Indicateur de progression en pourcentage
- Gestion des erreurs sans interruption du processus

## 🆘 En cas de problème

1. **Erreur de connexion MongoDB** :
   - Vérifiez vos variables d'environnement `MONGO_URI` et `MONGO_DB`
   - Vérifiez que le serveur MongoDB est accessible

2. **Interruption pendant le remplacement** :
   - Utilisez Ctrl+C pour interrompre proprement
   - Les modifications déjà effectuées sont conservées
   - Relancez le script pour continuer

3. **Erreurs sur certains produits** :
   - Le script continue malgré les erreurs
   - Les erreurs sont comptabilisées dans les statistiques
   - Vérifiez les logs pour identifier les problèmes

## 💡 Conseils

1. **Toujours tester d'abord** : Utilisez l'option 2 (mode test) avant l'option 3
2. **Vérifier les résultats** : Examinez quelques produits après le remplacement
3. **Exporter les rapports** : Gardez une trace des modifications effectuées
4. **Faire des backups** : Sauvegardez votre base avant les modifications importantes

## 📞 Support

Pour toute question ou problème, consultez les logs d'erreur affichés par le script.

