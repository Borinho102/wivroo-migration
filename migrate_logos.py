import os
import time
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError
from bson import ObjectId
from typing import List, Dict, Any
from minio import Minio
from minio.error import S3Error
from minio.commonconfig import CopySource
from urllib.parse import urlparse


class MongoDBReader:
    """
    A helper class to connect to MongoDB and fetch documents.
    """

    def __init__(self, connection_string: str = None, database_name: str = None):
        """
        Initialize MongoDB connection.

        Args:
            connection_string: MongoDB connection URI
                             (defaults to env var MONGO_URI or remote)
            database_name: Name of the database to use
        """
        if connection_string is None:
            connection_string = os.getenv('MONGO_URI',
                                          'mongodb://root:wivroo-mongodb-admin@147.182.247.191:32017/?authSource=admin')

        if database_name is None:
            database_name = os.getenv('MONGO_DB', 'wivroo-search')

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

    def fetch_with_projection(self, collection_name: str,
                              query: Dict[str, Any] = None,
                              fields: List[str] = None) -> List[Dict[str, Any]]:
        """
        Fetch documents with field projection.

        Args:
            collection_name: Name of the collection
            query: Query filter (default: {})
            fields: List of field names to include (default: all fields)

        Returns:
            List of documents
        """
        if self.db is None:
            print("✗ No database connection")
            return []

        try:
            collection = self.db[collection_name]
            query = query or {}

            # Build projection
            projection = None
            if fields:
                projection = {field: 1 for field in fields}

            cursor = collection.find(query, projection)
            docs = list(cursor)
            return docs

        except Exception as e:
            print(f"✗ Error fetching documents: {e}")
            return []

    def update_one(self, collection_name: str, query: Dict[str, Any],
                   update: Dict[str, Any]) -> bool:
        """
        Update a single document.

        Args:
            collection_name: Name of the collection
            query: Query filter to find the document
            update: Update operation (e.g., {'$set': {...}})

        Returns:
            bool: True if successful, False otherwise
        """
        if self.db is None:
            print("✗ No database connection")
            return False

        try:
            collection = self.db[collection_name]
            result = collection.update_one(query, update)
            return result.modified_count > 0 or result.matched_count > 0
        except Exception as e:
            print(f"✗ Error updating document: {e}")
            return False

    def disconnect(self):
        """Close MongoDB connection."""
        if self.client:
            self.client.close()
            print("✓ Disconnected from MongoDB")


class MinIOManager:
    """
    A helper class to interact with MinIO for managing files.
    """

    def __init__(self, endpoint: str = None, access_key: str = None,
                 secret_key: str = None, use_ssl: bool = False):
        """
        Initialize MinIO client.

        Args:
            endpoint: MinIO server address (e.g., 'localhost:9000')
                     defaults to env var MINIO_ENDPOINT
            access_key: MinIO access key, defaults to env var MINIO_ACCESS_KEY
            secret_key: MinIO secret key, defaults to env var MINIO_SECRET_KEY
            use_ssl: Use HTTPS (default False for local, True for production)
        """
        self.endpoint = endpoint or os.getenv('MINIO_ENDPOINT', '147.182.247.191:32020')
        self.access_key = access_key or os.getenv('MINIO_ACCESS_KEY', 'wivroo-admin')
        self.secret_key = secret_key or os.getenv('MINIO_SECRET_KEY', 'wivroo-minio-password-2025')
        self.use_ssl = use_ssl

        try:
            self.client = Minio(
                self.endpoint,
                access_key=self.access_key,
                secret_key=self.secret_key,
                secure=self.use_ssl
            )
            print(f"✓ MinIO client initialized at {self.endpoint}")
        except Exception as e:
            print(f"✗ Failed to initialize MinIO client: {e}")
            self.client = None

    def bucket_exists(self, bucket_name: str) -> bool:
        """
        Check if a bucket exists.

        Args:
            bucket_name: Name of the bucket

        Returns:
            bool: True if bucket exists, False otherwise
        """
        try:
            exists = self.client.bucket_exists(bucket_name)
            return exists
        except S3Error as e:
            print(f"✗ Error checking bucket: {e}")
            return False

    def create_nested_directory(self, bucket_name: str, *path_parts) -> bool:
        """
        Create a nested directory structure in MinIO by uploading an empty object.

        Args:
            bucket_name: Name of the bucket
            *path_parts: Variable number of path components

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            if not self.bucket_exists(bucket_name):
                print(f"✗ Bucket '{bucket_name}' does not exist")
                return False

            # Join path parts with '/' and ensure it ends with '/'
            directory_path = '/'.join(path_parts) + '/'

            # Upload an empty object to create the "directory"
            from io import BytesIO
            self.client.put_object(
                bucket_name,
                directory_path,
                BytesIO(b''),
                0
            )
            return True

        except S3Error as e:
            print(f"✗ Error creating directory: {e}")
            return False

    def copy_object(self, source_bucket: str, source_path: str,
                    dest_bucket: str, dest_path: str) -> bool:
        """
        Copy a single object from source to destination.

        Args:
            source_bucket: Source bucket name
            source_path: Source object path (e.g., 'logos/logo.jpg')
            dest_bucket: Destination bucket name
            dest_path: Destination object path

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Verify source and destination buckets exist
            if not self.bucket_exists(source_bucket):
                print(f"✗ Source bucket '{source_bucket}' does not exist")
                return False

            if not self.bucket_exists(dest_bucket):
                print(f"✗ Destination bucket '{dest_bucket}' does not exist")
                return False

            # Create copy source
            copy_source = CopySource(source_bucket, source_path)

            # Copy the object
            self.client.copy_object(
                dest_bucket,
                dest_path,
                copy_source
            )
            return True

        except S3Error as e:
            print(f"✗ Error copying object: {e}")
            return False


def migrate_user_logos(reader: MongoDBReader, manager: MinIOManager,
                       source_bucket_name: str,
                       dest_bucket_name: str,
                       parent_folder: str = 'store',
                       batch_size: int = 10):
    """
    Migrate user logos from source bucket to destination bucket.
    Structure: {parent_folder}/{user_id}/logo/{filename}

    Args:
        reader: MongoDBReader instance
        manager: MinIOManager instance
        source_bucket_name: Source MinIO bucket name
        dest_bucket_name: Destination MinIO bucket name
        parent_folder: Parent folder (default: 'store')
        batch_size: Number of users to process per batch
    """
    try:
        # Fetch all users with logos
        docs = reader.fetch_with_projection(
            'users',
            query={'logo': {'$exists': True, '$ne': None, '$ne': ''}},
            fields=['_id', 'logo', 'user_type']
        )

        print(f"\n📊 Found {len(docs)} users with logos to migrate")
        print(f"📂 Structure: {parent_folder}/{{user_id}}/logo/{{filename}}")
        print(f"📦 Source bucket: {source_bucket_name}")
        print(f"📦 Destination bucket: {dest_bucket_name}\n")

        total_success = 0
        total_failed = 0
        total_skipped = 0

        for index, doc in enumerate(docs, 1):
            user_id = str(doc['_id'])
            logo_url = doc.get('logo')

            try:
                print(f"[{index}/{len(docs)}] Processing user: {user_id}")

                if not logo_url:
                    print(f"  ⊘ User {user_id} has no logo, skipping")
                    total_skipped += 1
                    continue

                # Extract filename from URL
                path = urlparse(str(logo_url)).path
                filename = os.path.basename(path)

                if not filename:
                    print(f"  ⚠ Could not extract filename from URL: {logo_url}")
                    total_failed += 1
                    continue

                # Create user logo directory
                success_dir = manager.create_nested_directory(
                    dest_bucket_name, parent_folder, user_id, 'logo'
                )

                if not success_dir:
                    print(f"  ⚠ Failed to create directory for user {user_id}")
                    total_failed += 1
                    continue

                # Copy logo file
                source_path = f"logos/{filename}"
                dest_path = f"{parent_folder}/{user_id}/logo/{filename}"

                success_copy = manager.copy_object(
                    source_bucket_name, source_path,
                    dest_bucket_name, dest_path
                )

                if success_copy:
                    print(f"  ✓ Copied logo: {filename}")
                    total_success += 1
                else:
                    print(f"  ⚠ Failed to copy logo: {filename}")
                    total_failed += 1

            except Exception as e:
                print(f"  ✗ Error processing user {user_id}: {e}")
                total_failed += 1
                continue

            # Add small delay between batches
            if index % batch_size == 0:
                print(f"\n⏸ Processed {index} users, pausing for 2 seconds...\n")
                time.sleep(2)

        print(f"\n✅ Logo migration complete!")
        print(f"   - Successfully migrated: {total_success}")
        print(f"   - Failed: {total_failed}")
        print(f"   - Skipped: {total_skipped}")

    except Exception as e:
        print(f"✗ Error in logo migration: {e}")


def update_logo_paths_in_database(reader: MongoDBReader,
                                   minio_base_url: str,
                                   parent_folder: str = 'store',
                                   batch_size: int = 10):
    """
    Update user logo paths in MongoDB to match new MinIO structure.
    Structure: {parent_folder}/{user_id}/logo/{filename}

    Args:
        reader: MongoDBReader instance
        minio_base_url: Base URL for MinIO (e.g., 'http://147.182.247.191:32020/wivroo-search')
        parent_folder: Parent folder (default: 'store')
        batch_size: Number of users to process per batch
    """
    try:
        # Fetch all users with logos
        docs = reader.fetch_with_projection(
            'users',
            query={'logo': {'$exists': True, '$ne': None, '$ne': ''}},
            fields=['_id', 'logo']
        )

        print(f"\n📊 Found {len(docs)} users with logos to update")
        print(f"📂 New path structure: {parent_folder}/{{user_id}}/logo/{{filename}}\n")

        total_updated = 0
        total_failed = 0

        for index, doc in enumerate(docs, 1):
            user_id = str(doc['_id'])
            logo_url = doc.get('logo')

            try:
                print(f"[{index}/{len(docs)}] Updating logo path for user: {user_id}")

                if not logo_url:
                    print(f"  ⊘ User {user_id} has no logo, skipping")
                    continue

                # Extract filename from URL
                path = urlparse(str(logo_url)).path
                filename = os.path.basename(path)

                if not filename:
                    print(f"  ⚠ Could not extract filename from URL: {logo_url}")
                    total_failed += 1
                    continue

                # Create new path
                new_logo_path = f"{minio_base_url}/{parent_folder}/{user_id}/logo/{filename}"

                # Update in database
                success = reader.update_one(
                    'users',
                    query={'_id': ObjectId(user_id)},
                    update={'$set': {'logo': new_logo_path}}
                )

                if success:
                    print(f"  ✓ Updated logo path: {filename}")
                    total_updated += 1
                else:
                    print(f"  ⚠ Failed to update logo path for user {user_id}")
                    total_failed += 1

            except Exception as e:
                print(f"  ✗ Error updating user {user_id}: {e}")
                total_failed += 1
                continue

            # Add small delay between batches
            if index % batch_size == 0:
                print(f"\n⏸ Processed {index} users, pausing for 1 second...\n")
                time.sleep(1)

        print(f"\n✅ Database update complete!")
        print(f"   - Successfully updated: {total_updated}")
        print(f"   - Failed: {total_failed}")

    except Exception as e:
        print(f"✗ Error in database update: {e}")


def main():
    """Main execution function."""
    print("\n" + "="*60)
    print("   WIVROO LOGO MIGRATION")
    print("="*60 + "\n")

    # Initialize MongoDB reader
    reader = MongoDBReader()
    if not reader.connect():
        print("✗ Cannot proceed without database connection")
        return

    # Initialize MinIO manager
    manager = MinIOManager()
    if manager.client is None:
        print("✗ Cannot proceed without MinIO connection")
        reader.disconnect()
        return

    # Configuration
    source_bucket = 'wivroo-search'
    dest_bucket = 'wivroo-search-pr'
    parent_folder = 'store'
    minio_base_url = f"http://{manager.endpoint}/{dest_bucket}"

    try:
        print("\n" + "="*60)
        print("   MIGRATION MENU")
        print("="*60)
        print("\n1. Migrate logos (MinIO) + Update database paths")
        print("2. Migrate logos only (MinIO)")
        print("3. Update database paths only")
        print("4. Exit")
        print("\n" + "-"*60)

        choice = input("\nEnter your choice (1-4): ").strip()

        if choice == '1':
            print("\n" + "="*60)
            print("   FULL LOGO MIGRATION")
            print("="*60 + "\n")

            # Step 1: Migrate files in MinIO
            print("📁 STEP 1: Migrating logos in MinIO...")
            print("-" * 60)
            migrate_user_logos(
                reader, manager,
                source_bucket_name=source_bucket,
                dest_bucket_name=dest_bucket,
                parent_folder=parent_folder,
                batch_size=10
            )
            print("\n✓ MinIO logo migration completed!")

            # Step 2: Update database paths
            print("\n" + "="*60)
            print("💾 STEP 2: Updating database paths...")
            print("-" * 60)
            update_logo_paths_in_database(
                reader, minio_base_url,
                parent_folder=parent_folder,
                batch_size=10
            )

            print("\n" + "="*60)
            print("   ✅ LOGO MIGRATION COMPLETE!")
            print("="*60 + "\n")

        elif choice == '2':
            print("\n" + "="*60)
            print("   MIGRATE LOGOS (MinIO ONLY)")
            print("="*60 + "\n")

            migrate_user_logos(
                reader, manager,
                source_bucket_name=source_bucket,
                dest_bucket_name=dest_bucket,
                parent_folder=parent_folder,
                batch_size=10
            )

            print("\n✓ Logo migration completed!")

        elif choice == '3':
            print("\n" + "="*60)
            print("   UPDATE DATABASE PATHS ONLY")
            print("="*60 + "\n")

            update_logo_paths_in_database(
                reader, minio_base_url,
                parent_folder=parent_folder,
                batch_size=10
            )

            print("\n✓ Database update completed!")

        elif choice == '4':
            print("\n👋 Exiting...")

        else:
            print("\n⚠ Invalid choice. Please run the script again.")

    except KeyboardInterrupt:
        print("\n\n⚠ Migration interrupted by user")
    except Exception as e:
        print(f"\n✗ Unexpected error: {e}")
    finally:
        reader.disconnect()
        print("\n" + "="*60)
        print("   SCRIPT FINISHED")
        print("="*60 + "\n")


if __name__ == "__main__":
    main()

