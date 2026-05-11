import os
import threading
from pymongo import MongoClient
from pymongo.errors import ConnectionFailure, ServerSelectionTimeoutError
from bson import ObjectId
from typing import List, Dict, Any
from minio import Minio
from minio.error import S3Error
from minio.commonconfig import CopySource
from io import BytesIO
import time
from urllib.parse import urlparse
import re


class MongoDBReader:
    """
    A helper class to connect to MongoDB and fetch documents.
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

    def disconnect(self):
        """Close the MongoDB connection."""
        if self.client:
            self.client.close()
            print("✓ Disconnected from MongoDB")

    def fetch_one(self, collection_name: str, query: Dict = None) -> Dict:
        """
        Fetch a single document.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter (defaults to {})

        Returns:
            dict: The first matching document or None
        """
        if query is None:
            query = {}

        collection = self.db[collection_name]
        result = collection.find_one(query)
        return result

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

    def fetch_by_id(self, collection_name: str, doc_id: str) -> Dict:
        """
        Fetch a document by its ObjectId.

        Args:
            collection_name: Name of the collection
            doc_id: MongoDB ObjectId as string

        Returns:
            dict: The matching document or None
        """
        try:
            collection = self.db[collection_name]
            result = collection.find_one({"_id": ObjectId(doc_id)})
            return result
        except Exception as e:
            print(f"✗ Invalid ObjectId: {e}")
            return None

    def fetch_with_sort(self, collection_name: str, query: Dict = None,
                        sort_by: str = None, ascending: bool = True, limit: int = None) -> List[Dict]:
        """
        Fetch documents with sorting.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter
            sort_by: Field to sort by
            ascending: Sort direction (True for ascending, False for descending)
            limit: Maximum number of documents

        Returns:
            list: List of sorted matching documents
        """
        if query is None:
            query = {}

        collection = self.db[collection_name]
        cursor = collection.find(query)

        if sort_by:
            sort_direction = 1 if ascending else -1
            cursor = cursor.sort(sort_by, sort_direction)

        if limit:
            cursor = cursor.limit(limit)

        return list(cursor)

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

    def fetch_with_projection(self, collection_name: str, query: Dict = None,
                              fields: List[str] = None) -> List[Dict]:
        """
        Fetch documents with specific fields only.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter
            fields: List of field names to include

        Returns:
            list: List of documents with only specified fields
        """
        if query is None:
            query = {}

        if fields is None:
            fields = []

        projection = {field: 1 for field in fields}
        projection['_id'] = 1  # Always include _id

        collection = self.db[collection_name]
        results = list(collection.find(query, projection))
        return results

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

    def update_many(self, collection_name: str, query: Dict, update: Dict) -> int:
        """
        Update multiple documents.

        Args:
            collection_name: Name of the collection
            query: MongoDB query filter
            update: Update operations to apply

        Returns:
            int: Number of documents modified
        """
        try:
            collection = self.db[collection_name]
            result = collection.update_many(query, update)
            return result.modified_count
        except Exception as e:
            print(f"✗ Error updating documents: {e}")
            return 0


class MinIOManager:
    """
    A helper class to interact with MinIO for creating directories and managing buckets.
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

    def create_bucket(self, bucket_name: str) -> bool:
        """
        Create a new bucket.

        Args:
            bucket_name: Name of the bucket to create

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            if self.bucket_exists(bucket_name):
                print(f"✓ Bucket '{bucket_name}' already exists")
                return True

            self.client.make_bucket(bucket_name)
            print(f"✓ Bucket '{bucket_name}' created successfully")
            return True
        except S3Error as e:
            print(f"✗ Error creating bucket: {e}")
            return False

    def create_directory(self, bucket_name: str, directory_path: str) -> bool:
        """
        Create a directory (folder) in MinIO by uploading an empty object.

        Args:
            bucket_name: Name of the bucket
            directory_path: Path of the directory (e.g., 'uploads/images')

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Ensure bucket exists
            if not self.bucket_exists(bucket_name):
                print(f"✗ Bucket '{bucket_name}' does not exist")
                return False

            # Normalize directory path (ensure trailing slash)
            if not directory_path.endswith('/'):
                directory_path += '/'

            # Upload empty object to create directory
            self.client.put_object(
                bucket_name,
                directory_path,
                BytesIO(b''),
                0
            )
            print(f"✓ Directory '{directory_path}' created in bucket '{bucket_name}'")
            return True
        except S3Error as e:
            print(f"✗ Error creating directory: {e}")
            return False

    def create_nested_directory(self, bucket_name: str, *paths) -> bool:
        """
        Create nested directories (e.g., 'uploads/2024/videos/').

        Args:
            bucket_name: Name of the bucket
            *paths: Variable length directory names (e.g., 'uploads', '2024', 'videos')

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            if not self.bucket_exists(bucket_name):
                print(f"✗ Bucket '{bucket_name}' does not exist")
                return False

            # Build full path
            full_path = '/'.join(str(p) for p in paths)
            if not full_path.endswith('/'):
                full_path += '/'

            # Create the nested directory
            self.client.put_object(
                bucket_name,
                full_path,
                BytesIO(b''),
                0
            )
            print(f"✓ Nested directory '{full_path}' created")
            return True
        except S3Error as e:
            print(f"✗ Error creating nested directory: {e}")
            return False

    def list_directories_safe(self, bucket_name: str, prefix: str = '') -> list:
        """
        List directories with timeout protection.

        Args:
            bucket_name: Name of the bucket
            prefix: Optional prefix to filter directories

        Returns:
            list: List of directory paths
        """
        directories = []
        result = {'directories': [], 'error': None}

        def list_operation():
            try:
                objects = self.client.list_objects(bucket_name, prefix=prefix, recursive=False)
                for obj in objects:
                    if obj.is_dir:
                        result['directories'].append(obj.object_name)
            except Exception as e:
                result['error'] = str(e)

        # Run list operation in a thread with timeout
        thread = threading.Thread(target=list_operation, daemon=True)
        thread.start()
        thread.join(timeout=5)  # 5 second timeout

        if thread.is_alive():
            print(f"⚠ Listing directories timed out (5s)")
            return []

        if result['error']:
            print(f"✗ Error listing directories: {result['error']}")
            return []

        return result['directories']

    def upload_file_to_directory(self, bucket_name: str, directory_path: str,
                                 file_path: str, file_name: str = None) -> bool:
        """
        Upload a file to a specific directory.

        Args:
            bucket_name: Name of the bucket
            directory_path: Path of the directory (e.g., 'uploads/images')
            file_path: Local file path to upload
            file_name: Optional custom name for the file in MinIO

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            if not os.path.exists(file_path):
                print(f"✗ File '{file_path}' does not exist")
                return False

            # Use provided file name or extract from file path
            if file_name is None:
                file_name = os.path.basename(file_path)

            # Normalize directory path
            if not directory_path.endswith('/'):
                directory_path += '/'

            # Build object name
            object_name = directory_path + file_name

            # Upload file
            file_size = os.path.getsize(file_path)
            self.client.fput_object(
                bucket_name,
                object_name,
                file_path
            )
            print(f"✓ File '{file_name}' uploaded to '{directory_path}' ({file_size} bytes)")
            return True
        except S3Error as e:
            print(f"✗ Error uploading file: {e}")
            return False

    def delete_directory(self, bucket_name: str, directory_path: str) -> bool:
        """
        Delete a directory (empty directory only).

        Args:
            bucket_name: Name of the bucket
            directory_path: Path of the directory (e.g., 'uploads/images')

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Ensure bucket exists
            if not self.bucket_exists(bucket_name):
                print(f"✗ Bucket '{bucket_name}' does not exist")
                return False

            # Normalize directory path (ensure trailing slash)
            if not directory_path.endswith('/'):
                directory_path += '/'

            # Delete the directory object itself
            try:
                self.client.remove_object(bucket_name, directory_path)
                print(f"✓ Directory '{directory_path}' deleted from bucket '{bucket_name}'")
                return True
            except S3Error as e:
                # If directory doesn't exist, still return True
                if 'NoSuchKey' in str(e):
                    print(f"⚠ Directory '{directory_path}' does not exist (already deleted)")
                    return True
                raise e

        except S3Error as e:
            print(f"✗ Error deleting directory: {e}")
            return False
        except Exception as e:
            print(f"✗ Unexpected error deleting directory: {e}")
            return False

    def delete_directory_recursive(self, bucket_name: str, directory_path: str) -> bool:
        """
        Delete a directory and all objects within it recursively.

        Args:
            bucket_name: Name of the bucket
            directory_path: Path of the directory (e.g., 'uploads/images')

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Ensure bucket exists
            if not self.bucket_exists(bucket_name):
                print(f"✗ Bucket '{bucket_name}' does not exist")
                return False

            # Normalize directory path
            if not directory_path.endswith('/'):
                directory_path += '/'

            # List all objects within the directory
            objects = self.client.list_objects(bucket_name, prefix=directory_path, recursive=True)

            deleted_count = 0
            errors = []

            # Delete all objects in the directory
            for obj in objects:
                try:
                    self.client.remove_object(bucket_name, obj.object_name)
                    deleted_count += 1
                except S3Error as e:
                    errors.append(f"Failed to delete {obj.object_name}: {str(e)}")

            # Delete the directory object itself
            try:
                self.client.remove_object(bucket_name, directory_path)
                deleted_count += 1
            except:
                pass  # Directory marker may not exist

            if errors:
                print(f"⚠ Directory '{directory_path}' deleted with {len(errors)} error(s)")
                for error in errors:
                    print(f"  - {error}")
            else:
                print(f"✓ Directory '{directory_path}' and {deleted_count} object(s) deleted")

            return len(errors) == 0

        except S3Error as e:
            print(f"✗ Error deleting directory recursively: {e}")
            return False
        except Exception as e:
            print(f"✗ Unexpected error deleting directory recursively: {e}")
            return False

    def delete_nested_directory(self, bucket_name: str, *paths) -> bool:
        """
        Delete a nested directory and all its contents recursively.

        Args:
            bucket_name: Name of the bucket
            *paths: Variable length directory names (e.g., 'products', 'user_id', 'images')

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            if not self.bucket_exists(bucket_name):
                print(f"✗ Bucket '{bucket_name}' does not exist")
                return False

            # Build full path
            full_path = '/'.join(str(p) for p in paths)
            if not full_path.endswith('/'):
                full_path += '/'

            return self.delete_directory_recursive(bucket_name, full_path)

        except Exception as e:
            print(f"✗ Error deleting nested directory: {e}")
            return False

    def delete_object(self, bucket_name: str, object_path: str) -> bool:
        """
        Delete a specific object/file from MinIO.

        Args:
            bucket_name: Name of the bucket
            object_path: Full path to the object (e.g., 'uploads/images/photo.jpg')

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            if not self.bucket_exists(bucket_name):
                print(f"✗ Bucket '{bucket_name}' does not exist")
                return False

            self.client.remove_object(bucket_name, object_path)
            print(f"✓ Object '{object_path}' deleted from bucket '{bucket_name}'")
            return True

        except S3Error as e:
            if 'NoSuchKey' in str(e):
                print(f"⚠ Object '{object_path}' does not exist")
                return True
            print(f"✗ Error deleting object: {e}")
            return False
        except Exception as e:
            print(f"✗ Unexpected error deleting object: {e}")
            return False

    def list_directory_contents(self, bucket_name: str, directory_path: str, recursive: bool = False) -> dict:
        """
        List all objects and subdirectories within a directory.

        Args:
            bucket_name: Name of the bucket
            directory_path: Path of the directory (e.g., 'uploads/images')
            recursive: If True, list all nested objects; if False, only direct children

        Returns:
            dict: Dictionary with 'directories' and 'files' lists
        """
        try:
            if not self.bucket_exists(bucket_name):
                print(f"✗ Bucket '{bucket_name}' does not exist")
                return {'directories': [], 'files': []}

            # Normalize directory path
            if not directory_path.endswith('/'):
                directory_path += '/'

            directories = []
            files = []
            objects = self.client.list_objects(bucket_name, prefix=directory_path, recursive=recursive)

            for obj in objects:
                if obj.is_dir:
                    directories.append(obj.object_name)
                else:
                    files.append({
                        'name': obj.object_name,
                        'size': obj.size,
                        'modified': obj.last_modified
                    })

            return {
                'directories': directories,
                'files': files
            }

        except S3Error as e:
            print(f"✗ Error listing directory contents: {e}")
            return {'directories': [], 'files': []}
        except Exception as e:
            print(f"✗ Unexpected error listing directory contents: {e}")
            return {'directories': [], 'files': []}

    def copy_object(self, source_bucket: str, source_path: str,
                    dest_bucket: str, dest_path: str) -> bool:
        """
        Copy a single object from source to destination.

        Args:
            source_bucket: Source bucket name
            source_path: Source object path (e.g., 'uploads/images/photo.jpg')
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

            print(f"✓ Object copied: {source_bucket}/{source_path} → {dest_bucket}/{dest_path}")
            return True

        except S3Error as e:
            print(f"✗ Error copying object: {e}")
            return False
        except Exception as e:
            print(f"✗ Unexpected error copying object: {e}")
            return False

    def copy_directory(self, source_bucket: str, source_directory: str,
                       dest_bucket: str, dest_directory: str) -> bool:
        """
        Copy an entire directory and all its contents.

        Args:
            source_bucket: Source bucket name
            source_directory: Source directory path (e.g., 'uploads/images')
            dest_bucket: Destination bucket name
            dest_directory: Destination directory path

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Verify buckets exist
            if not self.bucket_exists(source_bucket):
                print(f"✗ Source bucket '{source_bucket}' does not exist")
                return False

            if not self.bucket_exists(dest_bucket):
                print(f"✗ Destination bucket '{dest_bucket}' does not exist")
                return False

            # Normalize paths
            if not source_directory.endswith('/'):
                source_directory += '/'

            if not dest_directory.endswith('/'):
                dest_directory += '/'

            # List all objects in source directory
            objects = self.client.list_objects(source_bucket, prefix=source_directory, recursive=True)

            copied_count = 0
            errors = []

            # Copy all objects
            for obj in objects:
                try:
                    # Calculate relative path and destination path
                    relative_path = obj.object_name[len(source_directory):]
                    dest_path = dest_directory + relative_path

                    # Copy the object
                    copy_source = CopySource(source_bucket, obj.object_name)
                    self.client.copy_object(dest_bucket, dest_path, copy_source)
                    copied_count += 1

                except S3Error as e:
                    errors.append(f"Failed to copy {obj.object_name}: {str(e)}")

            if errors:
                print(f"⚠ Directory copy completed with {len(errors)} error(s)")
                for error in errors:
                    print(f"  - {error}")
            else:
                print(f"✓ Directory '{source_directory}' copied to '{dest_directory}' ({copied_count} objects)")

            return len(errors) == 0

        except S3Error as e:
            print(f"✗ Error copying directory: {e}")
            return False
        except Exception as e:
            print(f"✗ Unexpected error copying directory: {e}")
            return False

    def copy_nested_directory(self, source_bucket: str, source_paths: List,
                              dest_bucket: str, dest_paths: List) -> bool:
        """
        Copy a nested directory using variable length paths.

        Args:
            source_bucket: Source bucket name
            source_paths: List of path components (e.g., ['products', 'user_id', 'images'])
            dest_bucket: Destination bucket name
            dest_paths: List of path components for destination

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Build full paths
            source_path = '/'.join(str(p) for p in source_paths)
            dest_path = '/'.join(str(p) for p in dest_paths)

            return self.copy_directory(source_bucket, source_path, dest_bucket, dest_path)

        except Exception as e:
            print(f"✗ Error copying nested directory: {e}")
            return False

    def move_object(self, source_bucket: str, source_path: str,
                    dest_bucket: str, dest_path: str) -> bool:
        """
        Move an object (copy then delete).

        Args:
            source_bucket: Source bucket name
            source_path: Source object path
            dest_bucket: Destination bucket name
            dest_path: Destination object path

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Copy the object first
            if not self.copy_object(source_bucket, source_path, dest_bucket, dest_path):
                print(f"✗ Failed to copy object during move operation")
                return False

            # Delete the source object
            if not self.delete_object(source_bucket, source_path):
                print(f"⚠ Object copied but failed to delete source")
                return False

            print(f"✓ Object moved: {source_bucket}/{source_path} → {dest_bucket}/{dest_path}")
            return True

        except Exception as e:
            print(f"✗ Error moving object: {e}")
            return False

    def move_directory(self, source_bucket: str, source_directory: str,
                       dest_bucket: str, dest_directory: str) -> bool:
        """
        Move an entire directory (copy then delete).

        Args:
            source_bucket: Source bucket name
            source_directory: Source directory path
            dest_bucket: Destination bucket name
            dest_directory: Destination directory path

        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Copy the directory first
            if not self.copy_directory(source_bucket, source_directory, dest_bucket, dest_directory):
                print(f"✗ Failed to copy directory during move operation")
                return False

            # Delete the source directory
            if not self.delete_directory_recursive(source_bucket, source_directory):
                print(f"⚠ Directory copied but failed to delete source")
                return False

            print(f"✓ Directory moved: {source_bucket}/{source_directory} → {dest_bucket}/{dest_directory}")
            return True

        except Exception as e:
            print(f"✗ Error moving directory: {e}")
            return False


def analyze_images_with_ip(reader: MongoDBReader):
    """
    Analyze all product images and videos to find URLs with IP addresses.
    
    Args:
        reader: MongoDBReader instance
        
    Returns:
        dict: Statistics about images with IP addresses
    """
    try:
        # Regex pattern to detect IP addresses in URLs
        ip_pattern = re.compile(r'https?://(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(:\d+)?/')
        
        print("\n" + "="*60)
        print("   🔍 ANALYSE DES IMAGES AVEC ADRESSE IP")
        print("="*60 + "\n")
        
        # Get all products
        products = reader.fetch_all('products')
        print(f"📦 Total des produits à analyser: {len(products)}\n")
        
        stats = {
            'total_products': len(products),
            'products_with_ip_images': 0,
            'products_with_ip_videos': 0,
            'total_ip_images': 0,
            'total_ip_videos': 0,
            'ip_addresses_found': set(),
            'examples': []
        }
        
        for product in products:
            product_id = str(product['_id'])
            has_ip_image = False
            has_ip_video = False
            
            # Check images
            if 'images' in product and product['images']:
                for image_url in product['images']:
                    if image_url:
                        match = ip_pattern.search(str(image_url))
                        if match:
                            has_ip_image = True
                            stats['total_ip_images'] += 1
                            stats['ip_addresses_found'].add(match.group(1))
                            
                            # Add to examples (limit to 10)
                            if len(stats['examples']) < 10:
                                stats['examples'].append({
                                    'type': 'image',
                                    'product_id': product_id,
                                    'url': str(image_url),
                                    'ip': match.group(1)
                                })
            
            # Check video
            if 'video' in product and product['video']:
                match = ip_pattern.search(str(product['video']))
                if match:
                    has_ip_video = True
                    stats['total_ip_videos'] += 1
                    stats['ip_addresses_found'].add(match.group(1))
                    
                    # Add to examples (limit to 10)
                    if len(stats['examples']) < 10:
                        stats['examples'].append({
                            'type': 'video',
                            'product_id': product_id,
                            'url': str(product['video']),
                            'ip': match.group(1)
                        })
            
            if has_ip_image:
                stats['products_with_ip_images'] += 1
            if has_ip_video:
                stats['products_with_ip_videos'] += 1
        
        # Display results
        print("📊 RÉSULTATS DE L'ANALYSE:")
        print("-" * 60)
        print(f"   Total produits: {stats['total_products']}")
        print(f"   Produits avec images IP: {stats['products_with_ip_images']}")
        print(f"   Produits avec vidéos IP: {stats['products_with_ip_videos']}")
        print(f"   Total images avec IP: {stats['total_ip_images']}")
        print(f"   Total vidéos avec IP: {stats['total_ip_videos']}")
        print(f"\n   Adresses IP trouvées:")
        for ip in sorted(stats['ip_addresses_found']):
            print(f"      - {ip}")
        
        if stats['examples']:
            print(f"\n   📝 Exemples d'URLs avec IP (max 10):")
            print("-" * 60)
            for idx, example in enumerate(stats['examples'], 1):
                print(f"\n   [{idx}] {example['type'].upper()}")
                print(f"       Produit: {example['product_id']}")
                print(f"       IP: {example['ip']}")
                print(f"       URL: {example['url']}")
        
        print("\n" + "="*60 + "\n")
        
        return stats
        
    except Exception as e:
        print(f"✗ Erreur lors de l'analyse: {e}")
        return None


def replace_ip_with_cdn(reader: MongoDBReader, target_cdn: str = "cdn.wivroo.com", dry_run: bool = True, batch_size: int = 10):
    """
    Replace IP addresses in image and video URLs with CDN domain.
    
    Args:
        reader: MongoDBReader instance
        target_cdn: Target CDN domain (e.g., 'cdn.wivroo.com')
        dry_run: If True, only show what would be changed without updating
        batch_size: Number of products to process per batch
        
    Returns:
        dict: Statistics about replacements
    """
    try:
        # Regex pattern to detect IP addresses in URLs
        ip_pattern = re.compile(r'(https?://)(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(:\d+)?/')
        
        mode_text = "MODE TEST (DRY RUN)" if dry_run else "MODE RÉEL"
        print("\n" + "="*60)
        print(f"   🔄 REMPLACEMENT IP PAR CDN - {mode_text}")
        print("="*60 + "\n")
        print(f"   CDN cible: {target_cdn}\n")
        
        # Get all products
        products = reader.fetch_all('products')
        print(f"📦 Total des produits à traiter: {len(products)}\n")
        
        stats = {
            'total_products': len(products),
            'products_updated': 0,
            'images_updated': 0,
            'videos_updated': 0,
            'errors': 0
        }
        
        for index, product in enumerate(products, 1):
            product_id = str(product['_id'])
            updates = {}
            
            try:
                # Process images
                if 'images' in product and product['images']:
                    new_images = []
                    images_changed = False
                    
                    for image_url in product['images']:
                        if image_url:
                            match = ip_pattern.search(str(image_url))
                            if match:
                                # Replace IP with CDN
                                new_url = ip_pattern.sub(r'\1' + target_cdn + '/', str(image_url))
                                new_images.append(new_url)
                                images_changed = True
                                stats['images_updated'] += 1
                                
                                if index <= 5:  # Show first 5 changes
                                    print(f"   🖼️  Image modifiée:")
                                    print(f"      Avant: {image_url}")
                                    print(f"      Après: {new_url}\n")
                            else:
                                new_images.append(image_url)
                    
                    if images_changed:
                        updates['images'] = new_images
                
                # Process video
                if 'video' in product and product['video']:
                    match = ip_pattern.search(str(product['video']))
                    if match:
                        # Replace IP with CDN
                        new_video_url = ip_pattern.sub(r'\1' + target_cdn + '/', str(product['video']))
                        updates['video'] = new_video_url
                        stats['videos_updated'] += 1
                        
                        if index <= 5:  # Show first 5 changes
                            print(f"   🎥 Vidéo modifiée:")
                            print(f"      Avant: {product['video']}")
                            print(f"      Après: {new_video_url}\n")
                
                # Perform update if there are changes
                if updates:
                    if not dry_run:
                        success = reader.update_one(
                            'products',
                            query={'_id': ObjectId(product_id)},
                            update={'$set': updates}
                        )
                        if success:
                            stats['products_updated'] += 1
                        else:
                            print(f"   ⚠ Échec de mise à jour du produit {product_id}")
                            stats['errors'] += 1
                    else:
                        stats['products_updated'] += 1
                
            except Exception as e:
                print(f"   ✗ Erreur pour le produit {product_id}: {e}")
                stats['errors'] += 1
                continue
            
            # Progress indicator
            if index % batch_size == 0:
                print(f"   ⏳ Traité {index}/{len(products)} produits...\n")
                if not dry_run:
                    time.sleep(0.5)  # Small delay to avoid overwhelming the database
        
        # Display final statistics
        print("\n" + "="*60)
        print("   📊 RÉSULTATS DU REMPLACEMENT")
        print("="*60)
        print(f"   Total produits: {stats['total_products']}")
        print(f"   Produits mis à jour: {stats['products_updated']}")
        print(f"   Images remplacées: {stats['images_updated']}")
        print(f"   Vidéos remplacées: {stats['videos_updated']}")
        print(f"   Erreurs: {stats['errors']}")
        
        if dry_run:
            print("\n   ⚠️  MODE TEST - Aucune modification n'a été appliquée")
            print("   Pour appliquer les changements, exécutez avec dry_run=False")
        else:
            print("\n   ✅ Modifications appliquées avec succès!")
        
        print("="*60 + "\n")
        
        return stats
        
    except Exception as e:
        print(f"✗ Erreur lors du remplacement: {e}")
        return None


def update_database_paths(reader: MongoDBReader, minio_base_url: str, 
                          parent_folder: str = 'store', batch_size: int = 10):
    """
    Update product image and video paths in MongoDB to match new MinIO structure.
    Structure: {parent_folder}/{user_id}/products/{product_id}/images|videos/

    Args:
        reader: MongoDBReader instance
        minio_base_url: Base URL for MinIO (e.g., 'http://147.182.247.191:32020/wivroo-search')
        parent_folder: Parent folder (default: 'store')
        batch_size: Number of users to process per batch
    """
    try:
        docs = reader.fetch_with_projection(
            'users',
            query={'user_type': 'partenaire'},
            fields=['_id', 'user_type']
        )

        print(f"\n📊 Found {len(docs)} users to update paths")
        print(f"📂 New path structure: {parent_folder}/{{user_id}}/products/{{product_id}}/{{images|videos}}/\n")
        
        total_products_updated = 0
        total_images_updated = 0
        total_videos_updated = 0

        for index, doc in enumerate(docs, 1):
            user_id = str(doc['_id'])

            try:
                print(f"[{index}/{len(docs)}] Updating paths for user: {user_id}")

                product_docs = reader.fetch_with_projection(
                    'products',
                    query={'partenaire': ObjectId(user_id)},
                    fields=['_id', 'images', 'video']
                )

                print(f"   📦 Found {len(product_docs)} products for user {user_id}")

                for product in product_docs:
                    product_id = str(product['_id'])
                    updates = {}

                    # Update images paths
                    if 'images' in product and product['images']:
                        new_images = []
                        for image_url in product['images']:
                            if image_url:
                                # Extract filename from URL
                                path = urlparse(str(image_url)).path
                                filename = os.path.basename(path)
                                # Create new path with parent folder
                                new_path = f"{minio_base_url}/{parent_folder}/{user_id}/products/{product_id}/images/{filename}"
                                new_images.append(new_path)
                        
                        if new_images:
                            updates['images'] = new_images
                            total_images_updated += len(new_images)

                    # Update video path
                    if 'video' in product and product['video']:
                        path = urlparse(str(product['video'])).path
                        filename = os.path.basename(path)
                        new_video_path = f"{minio_base_url}/{parent_folder}/{user_id}/products/{product_id}/videos/{filename}"
                        updates['video'] = new_video_path
                        total_videos_updated += 1

                    # Perform update if there are changes
                    if updates:
                        success = reader.update_one(
                            'products',
                            query={'_id': ObjectId(product_id)},
                            update={'$set': updates}
                        )
                        if success:
                            total_products_updated += 1
                            print(f"   ✓ Updated product {product_id}")
                        else:
                            print(f"   ⚠ Failed to update product {product_id}")

            except Exception as e:
                print(f"✗ Error updating paths for user {user_id}: {e}")
                continue

            # Add small delay between batches
            if index % batch_size == 0:
                print(f"\n⏸ Processed {index} users, pausing for 1 second...\n")
                time.sleep(1)

        print(f"\n✅ Database update complete!")
        print(f"   - Products updated: {total_products_updated}")
        print(f"   - Images updated: {total_images_updated}")
        print(f"   - Videos updated: {total_videos_updated}")

    except Exception as e:
        print(f"✗ Error in database path update: {e}")


def process_users_in_batches(reader: MongoDBReader, manager: MinIOManager,
                             dest_bucket_name: str, 
                             source_bucket_name: str = None,
                             parent_folder: str = 'store',
                             batch_size: int = 10):
    """
    Process users and create directories in batches to avoid overwhelming MinIO.
    Structure: {parent_folder}/{user_id}/products/{product_id}/images|videos/
    
    Args:
        reader: MongoDBReader instance
        manager: MinIOManager instance
        dest_bucket_name: MinIO destination bucket name
        source_bucket_name: MinIO source bucket name (if None, uses dest_bucket_name)
        parent_folder: Parent folder (default: 'store')
        batch_size: Number of users to process per batch
    """
    # Si aucun bucket source n'est spécifié, utiliser le bucket de destination
    if source_bucket_name is None:
        source_bucket_name = dest_bucket_name
    
    try:
        docs = reader.fetch_with_projection(
            'users',
            query={'user_type': 'partenaire'},
            fields=['_id', 'whatsapp_number', 'user_type']
        )

        print(f"\n📊 Found {len(docs)} users to process")
        print(f"📂 Structure: {parent_folder}/{{user_id}}/products/{{product_id}}/{{images|videos}}/")
        print(f"📦 Source bucket: {source_bucket_name}")
        print(f"📦 Destination bucket: {dest_bucket_name}\n")

        for index, doc in enumerate(docs, 1):
            user_id = str(doc['_id'])

            try:
                print(f"[{index}/{len(docs)}] Creating directories for user: {user_id}")

                # Créer la structure avec le dossier parent
                manager.delete_nested_directory(dest_bucket_name, parent_folder, user_id, 'products')
                success_folder = manager.create_nested_directory(dest_bucket_name, parent_folder, user_id, 'products')

                if success_folder:
                    print(f"✓ Directories created for user: {user_id}")
                    product_docs = reader.fetch_with_projection(
                        'products',
                        query={'partenaire': ObjectId(user_id)},  # partenaire est un ObjectId
                        fields=['_id', 'images', 'video']
                    )
                    print(f"   📦 {len(product_docs)} products found")
                    for key, product in enumerate(product_docs, 1):
                        product_id = str(product['_id'])

                        # Créer les sous-dossiers pour images et vidéos
                        success_image = manager.create_nested_directory(
                            dest_bucket_name, parent_folder, user_id, 'products', product_id, 'images'
                        )
                        success_video = manager.create_nested_directory(
                            dest_bucket_name, parent_folder, user_id, 'products', product_id, 'videos'
                        )
                        
                        if success_image and success_video:
                            print(f"   ✓ Directories created for product: {product_id}")
                            
                            # Copier les images
                            images = product['images']
                            if images is not None:
                                for image in images:
                                    path = urlparse(str(image)).path
                                    filename = os.path.basename(path)
                                    source_path = f"products/images/{filename}"
                                    dest_path = f"{parent_folder}/{user_id}/products/{product_id}/images/{filename}"
                                    
                                    success = manager.copy_object(
                                        source_bucket_name, source_path,
                                        dest_bucket_name, dest_path
                                    )
                                    if success:
                                        print(f"     ✓ Copied image: {filename}")
                                    else:
                                        print(f"     ⚠ Failed to copy image: {filename}")
                            
                            # Copier la vidéo
                            if 'video' in product.keys() and product['video']:
                                path = urlparse(str(product['video'])).path
                                filename = os.path.basename(path)
                                source_path = f"products/videos/{filename}"
                                dest_path = f"{parent_folder}/{user_id}/products/{product_id}/videos/{filename}"
                                
                                success = manager.copy_object(
                                    source_bucket_name, source_path,
                                    dest_bucket_name, dest_path
                                )
                                if success:
                                    print(f"     ✓ Copied video: {filename}")
                                else:
                                    print(f"     ⚠ Failed to copy video: {filename}")
                        else:
                            print(f"   ⚠ Partial failure for product: {product_id}")
                else:
                    print(f"⚠ Partial failure for user: {user_id}")

            except Exception as e:
                print(f"✗ Error processing user {user_id}: {e}")
                continue

            # Add small delay between batches to avoid overwhelming MinIO
            if index % batch_size == 0:
                print(f"\n⏸ Processed {index} users, pausing for 2 seconds...\n")
                time.sleep(2)

    except Exception as e:
        print(f"✗ Error in batch processing: {e}")


def main():
    """
    Main function - integrates MongoDB and MinIO operations.
    """
    # Initialize services
    reader = MongoDBReader()
    manager = MinIOManager(use_ssl=False)

    # Connect to MongoDB
    if not reader.connect():
        print("Failed to connect to MongoDB")
        return

    if manager.client is None:
        print("Failed to initialize MinIO manager")
        reader.disconnect()
        return

    bucket_name = 'wivroo-search'
    bucket = 'wivroo-search-pr'
    minio_base_url = f"http://{manager.endpoint}/{bucket}"

    try:
        print("\n" + "="*60)
        print("   WIVROO MIGRATION - MENU PRINCIPAL")
        print("="*60 + "\n")
        print("Choisissez une option:")
        print("  1. Migration complète (fichiers + chemins)")
        print("  2. Analyser les images avec adresse IP")
        print("  3. Remplacer IP par CDN (mode test)")
        print("  4. Remplacer IP par CDN (mode réel)")
        print("  5. Quitter")
        print("\n" + "="*60 + "\n")
        
        choice = input("Votre choix (1-5): ").strip()
        
        if choice == '1':
            print("\n" + "="*60)
            print("   WIVROO MIGRATION - PRODUCTS FILES & DATABASE")
            print("="*60 + "\n")
            
            # Step 1: Migrate files in MinIO
            print("📁 STEP 1: Migrating files in MinIO...")
            print("-" * 60)
            process_users_in_batches(reader, manager, 
                                    source_bucket_name=bucket_name,
                                   dest_bucket_name=bucket,
                                   parent_folder='store',
                                   batch_size=10)
            print("\n✓ MinIO file migration completed!")

            # Step 2: Update database paths
            print("\n" + "="*60)
            print("💾 STEP 2: Updating database paths...")
            print("-" * 60)
            update_database_paths(reader, minio_base_url, 
                                parent_folder='store',
                                batch_size=10)

            print("\n" + "="*60)
            print("   ✅ MIGRATION COMPLETE!")
            print("="*60 + "\n")
            
        elif choice == '2':
            # Analyze images with IP addresses
            analyze_images_with_ip(reader)
            
        elif choice == '3':
            # Replace IP with CDN (dry run)
            cdn_domain = input("\nEntrez le domaine CDN (défaut: cdn.wivroo.com): ").strip()
            if not cdn_domain:
                cdn_domain = "cdn.wivroo.com"
            replace_ip_with_cdn(reader, target_cdn=cdn_domain, dry_run=True, batch_size=50)
            
        elif choice == '4':
            # Replace IP with CDN (real)
            cdn_domain = input("\nEntrez le domaine CDN (défaut: cdn.wivroo.com): ").strip()
            if not cdn_domain:
                cdn_domain = "cdn.wivroo.com"
            
            confirm = input("\n⚠️  ATTENTION: Cette action va modifier la base de données!\n"
                          "Voulez-vous continuer? (oui/non): ").strip().lower()
            
            if confirm in ['oui', 'yes', 'y', 'o']:
                replace_ip_with_cdn(reader, target_cdn=cdn_domain, dry_run=False, batch_size=50)
            else:
                print("\n❌ Opération annulée.\n")
                
        elif choice == '5':
            print("\n👋 Au revoir!\n")
        else:
            print("\n❌ Choix invalide!\n")

    except KeyboardInterrupt:
        print("\n\n⚠️  Opération interrompue par l'utilisateur.\n")
    except Exception as e:
        print(f"✗ Error during execution: {e}")
    finally:
        reader.disconnect()


if __name__ == '__main__':
    main()