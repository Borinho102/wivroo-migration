import os
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError, DuplicateKeyError
from bson import ObjectId
from typing import List, Dict, Any
import time


class MongoDBManager:
    """
    A helper class to connect to MongoDB and perform read/write operations.
    """

    def __init__(self, connection_string: str = None, database_name: str = None):
        """
        Initialize MongoDB connection.

        Args:
            connection_string: MongoDB connection URI
                             (defaults to env var MONGO_URI or local)
            database_name: Name of the database to use
        """
        if connection_string is None:
            connection_string = os.getenv('MONGO_URI',
                                          'mongodb://root:wivroo-mongodb-admin@147.182.247.191:32017/?authSource=admin')

        if database_name is None:
            database_name = os.getenv('MONGO_DB', 'wivroo')

        self.connection_string = connection_string
        self.database_name = database_name
        self.client = None
        self.db = None

    def connect(self) -> bool:
        """
        Establish connection to MongoDB.

        Returns:
            bool: True if connection successful, False otherwise
        """
        try:
            self.client = MongoClient(
                self.connection_string,
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=10000
            )
            # Verify connection
            self.client.admin.command('ping')
            self.db = self.client[self.database_name]
            print(f"✓ Connected to MongoDB at {self.connection_string}")
            return True
        except (ConnectionFailure, ServerSelectionTimeoutError) as e:
            print(f"✗ Failed to connect to MongoDB: {e}")
            return False

    def disconnect(self):
        """Close the MongoDB connection."""
        if self.client:
            self.client.close()
            print("✓ Disconnected from MongoDB")

    def fetch_all(self, collection_name: str, query: Dict = None, limit: int = None) -> List[Dict]:
        """
        Fetch multiple documents.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter (defaults to {})
            limit: Maximum number of documents to return

        Returns:
            list: List of matching documents
        """
        if query is None:
            query = {}

        collection = self.db[collection_name]
        cursor = collection.find(query)

        if limit:
            cursor = cursor.limit(limit)

        results = list(cursor)
        return results

    def count_documents(self, collection_name: str, query: Dict = None) -> int:
        """
        Count documents matching a query.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter

        Returns:
            int: Number of matching documents
        """
        if query is None:
            query = {}

        collection = self.db[collection_name]
        return collection.count_documents(query)

    def insert_one(self, collection_name: str, document: Dict) -> bool:
        """
        Insert a single document.

        Args:
            collection_name: Name of the collection
            document: Document to insert

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            collection = self.db[collection_name]
            result = collection.insert_one(document)
            return result.inserted_id is not None
        except DuplicateKeyError:
            print(f"⚠ Document with _id {document.get('_id')} already exists")
            return False
        except Exception as e:
            print(f"✗ Error inserting document: {e}")
            return False

    def update_one(self, collection_name: str, query: Dict, update: Dict) -> bool:
        """
        Update a single document.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter to find the document
            update: Update operations to apply

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            collection = self.db[collection_name]
            result = collection.update_one(query, update)
            return result.modified_count > 0 or result.matched_count > 0
        except Exception as e:
            print(f"✗ Error updating document: {e}")
            return False

    def find_one(self, collection_name: str, query: Dict) -> Dict:
        """
        Find a single document.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter

        Returns:
            dict: The matching document or None
        """
        try:
            collection = self.db[collection_name]
            return collection.find_one(query)
        except Exception as e:
            print(f"✗ Error finding document: {e}")
            return None


def migrate_users_to_stores(manager: MongoDBManager, batch_size: int = 10):
    """
    Migrate users with user_type 'partenaire' to stores as children array.
    Creates store objects and adds them as a 'children' array in the user document.
    Users can have multiple stores stored as an array of objects.

    Args:
        manager: MongoDBManager instance
        batch_size: Number of users to process per batch
    """
    try:
        # Fetch all partenaire users
        users = manager.fetch_all(
            'users',
            query={'user_type': 'partenaire'}
        )

        print(f"\n📊 Found {len(users)} partenaire users to migrate\n")

        stores_created = 0
        users_updated = 0
        errors = 0

        for index, user in enumerate(users, 1):
            user_id = user['_id']

            try:
                print(f"[{index}/{len(users)}] Processing user: {user_id}")

                # Check if user already has children array with stores
                existing_children = user.get('children', [])
                if existing_children and len(existing_children) > 0:
                    print(f"   ⚠ User already has {len(existing_children)} store(s) in children array, skipping...")
                    continue

                # Create store object with new ObjectId
                store_object = {
                    '_id': ObjectId(),  # Generate new ObjectId for the store
                    'shop_name': user.get('shop_name', ''),
                    'address': user.get('adress', ''),  # Note: 'adress' typo in source
                    'city': user.get('city', ''),
                    'logo': user.get('logo', None),
                    'createdAt': user.get('createdAt'),
                    'updatedAt': user.get('updatedAt'),
                }

                # Add store object to user's children array
                user_update_success = manager.update_one(
                    'users',
                    query={'_id': user_id},
                    update={'$set': {'children': [store_object]}}  # Set children array with the store object
                )

                if user_update_success:
                    stores_created += 1
                    users_updated += 1
                    shop_name = store_object.get('shop_name', 'N/A')
                    print(f"   ✓ Store added to user's children array: {shop_name} (store_id: {store_object['_id']})")
                else:
                    errors += 1
                    print(f"   ✗ Failed to add store to user's children array for user {user_id}")

            except Exception as e:
                errors += 1
                print(f"✗ Error processing user {user_id}: {e}")
                continue

            # Add small delay between batches
            if index % batch_size == 0:
                print(f"\n⏸ Processed {index} users, pausing for 1 second...\n")
                time.sleep(1)

        print("\n" + "="*60)
        print("   ✅ STORE MIGRATION COMPLETE!")
        print("="*60)
        print(f"   - Stores created: {stores_created}")
        print(f"   - Users updated: {users_updated}")
        print(f"   - Errors: {errors}")
        print(f"   - Total processed: {len(users)}")
        print("="*60 + "\n")

    except Exception as e:
        print(f"✗ Error in store migration: {e}")


def inspect_user_structure(manager: MongoDBManager):
    """
    Inspect a sample partenaire user to verify fields.

    Args:
        manager: MongoDBManager instance
    """
    print("\n🔍 Inspecting partenaire user structure...\n")

    sample_user = manager.find_one('users', {'user_type': 'partenaire'})

    if sample_user:
        print(f"📋 Available fields in a partenaire user:")
        for key, value in sample_user.items():
            # Show value for small fields, type for large ones
            if key in ['_id', 'whatsapp_number', 'user_type', 'shop_name', 'city', 'adress', 'logo', 'children']:
                if key == 'children' and isinstance(value, list):
                    print(f"   - {key}: {len(value)} store(s) in array (type: {type(value).__name__})")
                    if value and len(value) > 0:
                        print(f"     Sample store fields: {list(value[0].keys()) if isinstance(value[0], dict) else 'N/A'}")
                else:
                    print(f"   - {key}: {value} (type: {type(value).__name__})")
            else:
                print(f"   - {key}: (type: {type(value).__name__})")
    else:
        print("✗ No partenaire user found")

    total_partenaires = manager.count_documents('users', {'user_type': 'partenaire'})
    users_with_children = manager.count_documents('users', {'children': {'$exists': True, '$ne': []}})
    
    # Count total stores in children arrays
    users_with_children_list = manager.fetch_all('users', {'children': {'$exists': True, '$ne': []}})
    total_stores_in_children = sum(len(user.get('children', [])) for user in users_with_children_list)

    print(f"\n📊 Statistics:")
    print(f"   - Total partenaire users: {total_partenaires}")
    print(f"   - Users with children (stores) array: {users_with_children}")
    print(f"   - Total stores in children arrays: {total_stores_in_children}")
    print()


def main():
    """
    Main function - migrate partenaire users to stores as children array.
    """
    # Initialize MongoDB manager
    manager = MongoDBManager()

    # Connect to MongoDB
    if not manager.connect():
        print("Failed to connect to MongoDB")
        return

    try:
        print("\n" + "="*60)
        print("   WIVROO MIGRATION - USERS TO STORES (AS CHILDREN ARRAY)")
        print("="*60 + "\n")

        # Step 1: Inspect structure (optional, comment out if not needed)
        inspect_user_structure(manager)

        # Step 2: Confirm before proceeding
        print("⚠️  This will add store objects to 'children' array for all partenaire users.")
        print("    Press Ctrl+C to cancel or wait 5 seconds to continue...\n")
        time.sleep(5)

        # Step 3: Migrate users to stores
        print("🏪 Starting store migration (as children array)...")
        print("-" * 60)
        migrate_users_to_stores(manager, batch_size=10)

    except KeyboardInterrupt:
        print("\n\n⚠️  Migration cancelled by user")
    except Exception as e:
        print(f"✗ Error during execution: {e}")
    finally:
        manager.disconnect()


if __name__ == '__main__':
    main()

