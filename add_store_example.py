"""
Exemple : Ajouter un nouveau store à un utilisateur existant

Ce script montre comment ajouter un store supplémentaire à un utilisateur
qui possède déjà un ou plusieurs stores.
"""

import os
from pymongo import MongoClient
from bson import ObjectId
from datetime import datetime


def add_store_to_user(user_id: str, shop_name: str, address: str, city: str, logo: str = None):
    """
    Ajoute un nouveau store à un utilisateur existant.
    
    Args:
        user_id: ID de l'utilisateur (string)
        shop_name: Nom du magasin
        address: Adresse du magasin
        city: Ville
        logo: URL du logo (optionnel)
    
    Returns:
        ObjectId du store créé ou None en cas d'erreur
    """
    # Configuration MongoDB
    connection_string = os.getenv('MONGO_URI',
                                   'mongodb://root:wivroo-mongodb-admin@147.182.247.191:32017/?authSource=admin')
    database_name = os.getenv('MONGO_DB', 'wivroo-db')
    
    try:
        # Connexion
        client = MongoClient(connection_string, serverSelectionTimeoutMS=5000)
        db = client[database_name]
        
        # Convertir user_id en ObjectId
        user_object_id = ObjectId(user_id)
        
        # Vérifier que l'utilisateur existe
        user = db.users.find_one({'_id': user_object_id})
        if not user:
            print(f"✗ Utilisateur {user_id} non trouvé")
            return None
        
        print(f"✓ Utilisateur trouvé: {user.get('whatsapp_number', 'N/A')}")
        
        # Compter les stores existants
        existing_stores_count = db.stores.count_documents({'user': user_object_id})
        print(f"  Stores existants: {existing_stores_count}")
        
        # Créer le nouveau store
        new_store = {
            'user': user_object_id,
            'shop_name': shop_name,
            'address': address,
            'city': city,
            'logo': logo,
            'createdAt': datetime.utcnow(),
            'updatedAt': datetime.utcnow()
        }
        
        # Insérer le store
        result = db.stores.insert_one(new_store)
        store_id = result.inserted_id
        print(f"✓ Store créé: {shop_name} (ID: {store_id})")
        
        # Ajouter le store_id au tableau 'stores' de l'utilisateur
        db.users.update_one(
            {'_id': user_object_id},
            {'$addToSet': {'stores': store_id}}  # addToSet évite les doublons
        )
        print(f"✓ Store ajouté au tableau 'stores' de l'utilisateur")
        
        # Afficher tous les stores de l'utilisateur
        all_stores = list(db.stores.find({'user': user_object_id}))
        print(f"\n📊 L'utilisateur a maintenant {len(all_stores)} store(s):")
        for idx, store in enumerate(all_stores, 1):
            print(f"  {idx}. {store['shop_name']} - {store['city']} (ID: {store['_id']})")
        
        client.close()
        return store_id
        
    except Exception as e:
        print(f"✗ Erreur: {e}")
        return None


def list_user_stores(user_id: str):
    """
    Liste tous les stores d'un utilisateur.
    
    Args:
        user_id: ID de l'utilisateur (string)
    """
    connection_string = os.getenv('MONGO_URI',
                                   'mongodb://root:wivroo-mongodb-admin@147.182.247.191:32017/?authSource=admin')
    database_name = os.getenv('MONGO_DB', 'wivroo-db')
    
    try:
        client = MongoClient(connection_string, serverSelectionTimeoutMS=5000)
        db = client[database_name]
        
        user_object_id = ObjectId(user_id)
        
        # Récupérer l'utilisateur
        user = db.users.find_one({'_id': user_object_id})
        if not user:
            print(f"✗ Utilisateur {user_id} non trouvé")
            return
        
        print(f"\n👤 Utilisateur: {user.get('shop_name', 'N/A')}")
        print(f"   WhatsApp: {user.get('whatsapp_number', 'N/A')}")
        
        # Récupérer tous les stores
        stores = list(db.stores.find({'user': user_object_id}))
        
        print(f"\n🏪 Stores ({len(stores)}):")
        if stores:
            for idx, store in enumerate(stores, 1):
                print(f"\n  {idx}. {store['shop_name']}")
                print(f"     ID: {store['_id']}")
                print(f"     Adresse: {store.get('address', 'N/A')}")
                print(f"     Ville: {store.get('city', 'N/A')}")
                print(f"     Créé le: {store.get('createdAt', 'N/A')}")
        else:
            print("   Aucun store trouvé")
        
        client.close()
        
    except Exception as e:
        print(f"✗ Erreur: {e}")


def main():
    """
    Exemples d'utilisation
    """
    print("="*60)
    print("   EXEMPLE : Ajouter un store supplémentaire")
    print("="*60 + "\n")
    
    # Exemple 1 : Lister les stores d'un utilisateur
    print("📋 Exemple 1 : Lister les stores existants\n")
    user_id = "68d17f5f38ad4e280e8bb32a"  # Remplacez par un ID valide
    list_user_stores(user_id)
    
    print("\n" + "-"*60 + "\n")
    
    # Exemple 2 : Ajouter un nouveau store
    print("➕ Exemple 2 : Ajouter un nouveau store\n")
    
    # Décommentez les lignes suivantes pour ajouter un store
    """
    new_store_id = add_store_to_user(
        user_id="68d17f5f38ad4e280e8bb32a",  # ID de l'utilisateur
        shop_name="Nouveau Store 2",
        address="123 Rue Exemple",
        city="Douala",
        logo="https://example.com/logo.png"
    )
    
    if new_store_id:
        print(f"\n✅ Store ajouté avec succès! ID: {new_store_id}")
    """
    
    print("\n💡 Pour ajouter un store, décommentez le code ci-dessus")
    print("   et modifiez les paramètres selon vos besoins.\n")


if __name__ == '__main__':
    main()

