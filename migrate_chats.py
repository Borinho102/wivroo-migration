import os
import re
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
            database_name: Name of the database to use
        """
        if connection_string is None:
            connection_string = os.getenv('MONGO_URI_DEV',
                                          'mongodb://root:wivroo-mongodb-admin@147.182.247.191:32017/?authSource=admin')

        if database_name is None:
            database_name = os.getenv('MONGO_DB_DEV', 'wivroo')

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
            print(f"✓ Connected to MongoDB database: {self.database_name}")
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
            endpoint: MinIO server address
            access_key: MinIO access key
            secret_key: MinIO secret key
            use_ssl: Use HTTPS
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
        """Check if a bucket exists."""
        try:
            exists = self.client.bucket_exists(bucket_name)
            return exists
        except S3Error as e:
            print(f"✗ Error checking bucket: {e}")
            return False

    def create_nested_directory(self, bucket_name: str, *path_parts) -> bool:
        """Create a nested directory structure in MinIO."""
        try:
            if not self.bucket_exists(bucket_name):
                print(f"✗ Bucket '{bucket_name}' does not exist")
                return False

            directory_path = '/'.join(path_parts) + '/'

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
        """Copy a single object from source to destination."""
        try:
            if not self.bucket_exists(source_bucket):
                print(f"✗ Source bucket '{source_bucket}' does not exist")
                return False

            if not self.bucket_exists(dest_bucket):
                print(f"✗ Destination bucket '{dest_bucket}' does not exist")
                return False

            copy_source = CopySource(source_bucket, source_path)
            self.client.copy_object(dest_bucket, dest_path, copy_source)
            return True

        except S3Error as e:
            print(f"✗ Error copying object: {e}")
            return False


def detect_file_type(url: str) -> str:
    """
    Detect file type from URL.
    
    Args:
        url: File URL
        
    Returns:
        str: 'audio', 'image', or 'file'
    """
    if not url:
        return 'file'
    
    url_lower = url.lower()
    
    # Audio extensions
    audio_exts = ['.mp3', '.wav', '.ogg', '.m4a', '.aac', '.flac', '.wma']
    if any(url_lower.endswith(ext) for ext in audio_exts):
        return 'audio'
    
    # Image extensions
    image_exts = ['.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.svg']
    if any(url_lower.endswith(ext) for ext in image_exts):
        return 'image'
    
    # Default to file
    return 'file'


def replace_ip_with_cdn(url: str, cdn_domain: str = "cdn.wivroo.com") -> str:
    """
    Replace IP address in URL with CDN domain.
    
    Args:
        url: Original URL
        cdn_domain: CDN domain to use
        
    Returns:
        str: URL with CDN domain
    """
    if not url:
        return url
    
    # Pattern to match IP addresses in URLs
    ip_pattern = re.compile(r'(https?://)(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(:\d+)?/')
    
    # Replace IP with CDN
    new_url = ip_pattern.sub(r'\1' + cdn_domain + '/', str(url))
    return new_url


def migrate_chat_files(reader: MongoDBReader, manager: MinIOManager,
                       source_bucket_name: str,
                       dest_bucket_name: str,
                       cdn_domain: str = 'cdn.wivroo.com',
                       batch_size: int = 10):
    """
    Migrate chat files and regroup by chatroom.
    Structure: chat/{roomId}/{audio|file|image}/{filename}
    
    Args:
        reader: MongoDBReader instance
        manager: MinIOManager instance
        source_bucket_name: Source MinIO bucket name
        dest_bucket_name: Destination MinIO bucket name
        cdn_domain: CDN domain to replace IP addresses
        batch_size: Number of rooms to process per batch
    """
    try:
        # Fetch all chatrooms
        chatrooms = reader.fetch_with_projection(
            'chatrooms',
            query={},
            fields=['_id']
        )

        print(f"\n📊 Found {len(chatrooms)} chatrooms to process")
        print(f"📂 Structure: chat/{{roomId}}/{{audio|file|image}}/{{filename}}")
        print(f"📦 Source bucket: {source_bucket_name}")
        print(f"📦 Destination bucket: {dest_bucket_name}")
        print(f"🌐 CDN domain: {cdn_domain}\n")

        total_messages = 0
        total_files_migrated = 0
        total_files_failed = 0
        total_rooms_processed = 0

        for index, room in enumerate(chatrooms, 1):
            room_id = str(room['_id'])

            try:
                print(f"[{index}/{len(chatrooms)}] Processing chatroom: {room_id}")

                # Fetch messages for this room with file URLs
                messages = reader.fetch_with_projection(
                    'chatmessages',
                    query={
                        'roomId': room_id,
                        'fileUrl': {'$exists': True, '$ne': None, '$ne': ''}
                    },
                    fields=['_id', 'fileUrl']
                )

                if len(messages) == 0:
                    print(f"  ⊘ No messages with files in room {room_id}")
                    continue

                total_rooms_processed += 1
                total_messages += len(messages)
                print(f"  📨 Found {len(messages)} messages with files")

                # Group messages by file type
                files_by_type = {'audio': [], 'image': [], 'file': []}
                
                for msg in messages:
                    file_url = msg.get('fileUrl')
                    if file_url:
                        file_type = detect_file_type(file_url)
                        files_by_type[file_type].append(msg)

                # Create directories for each file type
                for file_type, type_messages in files_by_type.items():
                    if len(type_messages) > 0:
                        success_dir = manager.create_nested_directory(
                            dest_bucket_name, 'chat', room_id, file_type
                        )
                        
                        if not success_dir:
                            print(f"  ⚠ Failed to create directory: chat/{room_id}/{file_type}")
                            continue

                # Migrate each file
                for msg in messages:
                    message_id = str(msg['_id'])
                    file_url = msg.get('fileUrl')

                    if not file_url:
                        continue

                    try:
                        # Extract filename from URL
                        path = urlparse(str(file_url)).path
                        filename = os.path.basename(path)

                        if not filename:
                            print(f"    ⚠ Could not extract filename from: {file_url}")
                            total_files_failed += 1
                            continue

                        # Detect file type
                        file_type = detect_file_type(file_url)

                        # Extract source path (assuming old structure)
                        # Try different possible source paths
                        possible_sources = [
                            f"chat/{filename}",
                            f"chats/{filename}",
                            f"uploads/chat/{filename}",
                            f"uploads/chats/{filename}",
                            filename
                        ]

                        # Try to copy from each possible source
                        copied = False
                        source_path = None
                        
                        for src in possible_sources:
                            dest_path = f"chat/{room_id}/{file_type}/{filename}"
                            
                            if manager.copy_object(source_bucket_name, src, dest_bucket_name, dest_path):
                                copied = True
                                source_path = src
                                break

                        if copied:
                            print(f"    ✓ Copied {file_type}: {filename}")
                            total_files_migrated += 1
                        else:
                            print(f"    ⚠ Failed to copy: {filename} (not found in any location)")
                            total_files_failed += 1

                    except Exception as e:
                        print(f"    ✗ Error processing message {message_id}: {e}")
                        total_files_failed += 1
                        continue

            except Exception as e:
                print(f"  ✗ Error processing room {room_id}: {e}")
                continue

            # Add small delay between batches
            if index % batch_size == 0:
                print(f"\n⏸ Processed {index} rooms, pausing for 2 seconds...\n")
                time.sleep(2)

        print(f"\n✅ Chat files migration complete!")
        print(f"   - Rooms processed: {total_rooms_processed}/{len(chatrooms)}")
        print(f"   - Messages with files: {total_messages}")
        print(f"   - Files migrated: {total_files_migrated}")
        print(f"   - Files failed: {total_files_failed}")

    except Exception as e:
        print(f"✗ Error in chat files migration: {e}")


def update_chat_paths_in_database(reader: MongoDBReader,
                                   minio_base_url: str,
                                   cdn_domain: str = 'cdn.wivroo.com',
                                   batch_size: int = 10):
    """
    Update chat message file paths in MongoDB.
    Structure: chat/{roomId}/{audio|file|image}/{filename}
    
    Args:
        reader: MongoDBReader instance
        minio_base_url: Base URL for MinIO
        cdn_domain: CDN domain to replace IP addresses
        batch_size: Number of rooms to process per batch
    """
    try:
        # Fetch all chatrooms
        chatrooms = reader.fetch_with_projection(
            'chatrooms',
            query={},
            fields=['_id']
        )

        print(f"\n📊 Found {len(chatrooms)} chatrooms to update")
        print(f"📂 New path structure: chat/{{roomId}}/{{audio|file|image}}/{{filename}}")
        print(f"🌐 CDN domain: {cdn_domain}\n")

        total_messages_updated = 0
        total_messages_failed = 0

        for index, room in enumerate(chatrooms, 1):
            room_id = str(room['_id'])

            try:
                print(f"[{index}/{len(chatrooms)}] Updating messages for room: {room_id}")

                # Fetch messages with file URLs
                messages = reader.fetch_with_projection(
                    'chatmessages',
                    query={
                        'roomId': room_id,
                        'fileUrl': {'$exists': True, '$ne': None, '$ne': ''}
                    },
                    fields=['_id', 'fileUrl']
                )

                if len(messages) == 0:
                    print(f"  ⊘ No messages with files")
                    continue

                print(f"  📨 Found {len(messages)} messages to update")

                for msg in messages:
                    message_id = str(msg['_id'])
                    file_url = msg.get('fileUrl')

                    if not file_url:
                        continue

                    try:
                        # Extract filename
                        path = urlparse(str(file_url)).path
                        filename = os.path.basename(path)

                        if not filename:
                            print(f"    ⚠ Could not extract filename from: {file_url}")
                            total_messages_failed += 1
                            continue

                        # Detect file type
                        file_type = detect_file_type(file_url)

                        # Create new path with CDN
                        new_file_url = f"https://{cdn_domain}/{minio_base_url.split('/')[-1]}/chat/{room_id}/{file_type}/{filename}"

                        # Update in database
                        success = reader.update_one(
                            'chatmessages',
                            query={'_id': ObjectId(message_id)},
                            update={'$set': {'fileUrl': new_file_url}}
                        )

                        if success:
                            total_messages_updated += 1
                        else:
                            print(f"    ⚠ Failed to update message {message_id}")
                            total_messages_failed += 1

                    except Exception as e:
                        print(f"    ✗ Error updating message {message_id}: {e}")
                        total_messages_failed += 1
                        continue

                print(f"  ✓ Updated {len(messages)} messages")

            except Exception as e:
                print(f"  ✗ Error processing room {room_id}: {e}")
                continue

            # Add small delay between batches
            if index % batch_size == 0:
                print(f"\n⏸ Processed {index} rooms, pausing for 1 second...\n")
                time.sleep(1)

        print(f"\n✅ Database update complete!")
        print(f"   - Messages updated: {total_messages_updated}")
        print(f"   - Messages failed: {total_messages_failed}")

    except Exception as e:
        print(f"✗ Error in database update: {e}")


def main():
    """Main execution function."""
    print("\n" + "="*60)
    print("   WIVROO CHAT FILES MIGRATION")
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
    dest_bucket = 'wivroo-search'
    cdn_domain = 'cdn.wivroo.com'
    minio_base_url = f"http://{manager.endpoint}/{dest_bucket}"

    try:
        print("\n" + "="*60)
        print("   MIGRATION MENU")
        print("="*60)
        print("\n1. Full migration (MinIO + Database + CDN)")
        print("2. Migrate files only (MinIO)")
        print("3. Update database paths only (with CDN)")
        print("4. Exit")
        print("\n" + "-"*60)

        choice = input("\nEnter your choice (1-4): ").strip()

        if choice == '1':
            print("\n" + "="*60)
            print("   FULL CHAT MIGRATION")
            print("="*60 + "\n")

            # Step 1: Migrate files in MinIO
            print("📁 STEP 1: Migrating chat files in MinIO...")
            print("-" * 60)
            migrate_chat_files(
                reader, manager,
                source_bucket_name=source_bucket,
                dest_bucket_name=dest_bucket,
                cdn_domain=cdn_domain,
                batch_size=10
            )
            print("\n✓ MinIO chat files migration completed!")

            # Step 2: Update database paths
            print("\n" + "="*60)
            print("💾 STEP 2: Updating database paths with CDN...")
            print("-" * 60)
            update_chat_paths_in_database(
                reader, minio_base_url,
                cdn_domain=cdn_domain,
                batch_size=10
            )

            print("\n" + "="*60)
            print("   ✅ CHAT MIGRATION COMPLETE!")
            print("="*60 + "\n")

        elif choice == '2':
            print("\n" + "="*60)
            print("   MIGRATE CHAT FILES (MinIO ONLY)")
            print("="*60 + "\n")

            migrate_chat_files(
                reader, manager,
                source_bucket_name=source_bucket,
                dest_bucket_name=dest_bucket,
                cdn_domain=cdn_domain,
                batch_size=10
            )

            print("\n✓ Chat files migration completed!")

        elif choice == '3':
            print("\n" + "="*60)
            print("   UPDATE DATABASE PATHS ONLY")
            print("="*60 + "\n")

            update_chat_paths_in_database(
                reader, minio_base_url,
                cdn_domain=cdn_domain,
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

