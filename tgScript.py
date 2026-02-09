import os
import re
import asyncio
import sys
import signal
import json
import time
import argparse
import math
import shutil
import glob
import subprocess
import tempfile
import pyrogram
from datetime import datetime
from pyrogram import Client, filters, enums
from pyrogram.types import Message
from pyrogram.errors import FloodWait, SessionPasswordNeeded, RPCError, PersistentTimestampOutdated
from tqdm import tqdm
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()

# === CONFIGURATION FROM ENVIRONMENT ===
API_ID = int(os.getenv("API_ID", 'api_id'))
API_HASH = os.getenv("API_HASH", 'api_hash')
SESSION_NAME = os.getenv("SESSION_NAME", 'tgScript')
MAX_FILE_SIZE = float(os.getenv("MAX_FILE_SIZE", 1.9)) * 1024 * 1024 * 1024
THUMBNAIL_TIME = os.getenv("THUMBNAIL_TIME", '00:00:05')
MAX_RETRIES = int(os.getenv("MAX_RETRIES", 5))
RETRY_DELAY = int(os.getenv("RETRY_DELAY", 10))
VIDEO_EXTENSIONS = os.getenv("VIDEO_EXTENSIONS", ".mp4,.mkv,.avi,.mov,.m4v,.flv,.wmv").split(",")
AUDIO_EXTENSIONS = os.getenv("AUDIO_EXTENSIONS", ".mp3,.wav,.flac,.aac,.ogg,.m4a,.wma").split(",")
PHOTO_EXTENSIONS = os.getenv("PHOTO_EXTENSIONS", ".jpg,.jpeg,.png,.gif,.bmp,.webp,.tiff").split(",")
DOCUMENT_EXTENSIONS = os.getenv("DOCUMENT_EXTENSIONS", ".pdf,.doc,.docx,.txt,.zip,.rar,.7z").split(",")
DOWNLOAD_DIR = os.getenv("DOWNLOAD_DIR", "tg_downloads")
# =====================================

# Global variables
client = None
state_file = "transfer_state.json"
temp_dirs = []
state = {
    "source_chat": None,
    "source_topic": None,
    "target_chat": None,
    "target_topic": None,
    "start_id": None,
    "end_id": None,
    "processed_messages": {},
    "last_processed": 0,
    "message_types": ["all"],  # New field to specify message types to transfer
    "completed": False        # Track if transfer completed successfully
}

# === SESSION FILE CHECK ===
def check_and_kill_session_process():
    """Check if session file is in use and kill the process using it"""
    session_file = f"{SESSION_NAME}.session"
    
    if not os.path.exists(session_file):
        print(f"✅ Session file '{session_file}' not found, no process to kill")
        return True
    
    try:
        # Try to use fuser to find processes using the session file
        result = subprocess.run(['fuser', session_file], capture_output=True, text=True)
        
        if result.returncode == 0:
            # fuser found processes, extract PIDs
            pids = result.stdout.strip().split()
            print(f"🔍 Found {len(pids)} process(es) using session file")
            
            for pid in pids:
                try:
                    pid = pid.strip()
                    if pid.isdigit():
                        print(f"🔄 Killing process with PID: {pid}")
                        subprocess.run(['kill', '-9', pid], check=True)
                        print(f"✅ Successfully killed process {pid}")
                except subprocess.CalledProcessError as e:
                    print(f"⚠️ Failed to kill process {pid}: {e}")
                except Exception as e:
                    print(f"⚠️ Error killing process {pid}: {e}")
            
            # Wait a moment for processes to terminate
            time.sleep(2)
            return True
        else:
            print("✅ No processes found using session file")
            return True
            
    except FileNotFoundError:
        print("⚠️ 'fuser' command not found, trying alternative method...")
        return check_session_alternative()
    except Exception as e:
        print(f"⚠️ Error checking session file with fuser: {e}")
        return check_session_alternative()

def check_session_alternative():
    """Alternative method to check session file usage (cross-platform)"""
    session_file = f"{SESSION_NAME}.session"
    
    try:
        # Try to open the file in exclusive mode
        with open(session_file, 'r+b') as f:
            print("✅ Session file is not locked by another process")
            return True
    except IOError:
        print("❌ Session file is locked by another process")
        print("💡 Please close any other instances of this script or Telegram clients")
        return False
    except Exception as e:
        print(f"⚠️ Error checking session file: {e}")
        return True

# === UTILITY FUNCTIONS ===
def load_state():
    """Load transfer state from file"""
    global state
    try:
        if os.path.exists(state_file):
            with open(state_file, 'r') as f:
                loaded_state = json.load(f)
                # Merge with default state to ensure all keys exist
                state.update(loaded_state)
                print(f"✅ Loaded state from {state_file}")
    except Exception as e:
        print(f"⚠️ Error loading state: {e}")

def save_state():
    """Save transfer state to file"""
    try:
        with open(state_file, 'w') as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        print(f"⚠️ Error saving state: {e}")

def delete_state_file():
    """Delete the state file after successful completion"""
    try:
        if os.path.exists(state_file):
            os.remove(state_file)
            print(f"🧹 Deleted state file: {state_file}")
            return True
    except Exception as e:
        print(f"⚠️ Error deleting state file: {e}")
    return False

def cleanup_temp_dirs():
    """Clean up all temporary directories"""
    for temp_dir in temp_dirs:
        try:
            shutil.rmtree(temp_dir, ignore_errors=True)
        except Exception:
            pass

async def cleanup_client():
    """Safely disconnect the client"""
    global client
    if client and client.is_connected:
        try:
            await client.stop()
            print("\n🔌 Client disconnected safely.")
        except Exception as e:
            print(f"\n⚠️ Error during cleanup: {e}")
    cleanup_temp_dirs()

def signal_handler(signum, frame):
    """Handle Ctrl+C gracefully with session process killing"""
    print("\n\n⚠️ Interrupt received. Saving state and cleaning up...")
    save_state()
    
    # Kill any processes using the session file
    print("🔫 Killing processes using session file...")
    check_and_kill_session_process()
    
    if client:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            loop.create_task(cleanup_client())
        else:
            loop.run_until_complete(cleanup_client())
    
    print("State saved and processes killed. Exiting.")
    sys.exit(0)

def normalize_name(name):
    """Normalize names for better matching"""
    name = name.lower()
    name = re.sub(r'[^\w\s]', '', name)
    name = re.sub(r'\s+', ' ', name)
    return name.strip()

def get_message_type(message):
    """Determine the type of message"""
    if not message:
        return "empty"
    
    if message.media:
        if message.media == enums.MessageMediaType.PHOTO:
            return "photo"
        elif message.media == enums.MessageMediaType.VIDEO:
            return "video"
        elif message.media == enums.MessageMediaType.AUDIO:
            return "audio"
        elif message.media == enums.MessageMediaType.VOICE:
            return "voice"
        elif message.media == enums.MessageMediaType.VIDEO_NOTE:
            return "video_note"
        elif message.media == enums.MessageMediaType.ANIMATION:
            return "animation"
        elif message.media == enums.MessageMediaType.STICKER:
            return "sticker"
        elif message.media == enums.MessageMediaType.DOCUMENT:
            return "document"
        elif message.media == enums.MessageMediaType.LOCATION:
            return "location"
        elif message.media == enums.MessageMediaType.VENUE:
            return "venue"
        elif message.media == enums.MessageMediaType.CONTACT:
            return "contact"
        elif message.media == enums.MessageMediaType.POLL:
            return "poll"
        elif message.media == enums.MessageMediaType.GAME:
            return "game"
        elif message.media == enums.MessageMediaType.DICE:
            return "dice"
        else:
            return "media_other"
    
    if message.text:
        return "text"
    
    return "other"

def should_process_message(message, allowed_types):
    """Check if message should be processed based on type filters"""
    if not message:
        return False
    
    if "all" in allowed_types:
        return True
    
    msg_type = get_message_type(message)
    return msg_type in allowed_types

def get_file_extension(message):
    """Get appropriate file extension based on message type"""
    if not message or not message.media:
        return ""
    
    msg_type = get_message_type(message)
    
    if msg_type == "photo":
        return ".jpg"
    elif msg_type == "video":
        if message.video and message.video.file_name:
            return os.path.splitext(message.video.file_name)[1] or ".mp4"
        return ".mp4"
    elif msg_type == "audio":
        if message.audio and message.audio.file_name:
            return os.path.splitext(message.audio.file_name)[1] or ".mp3"
        return ".mp3"
    elif msg_type == "voice":
        return ".ogg"
    elif msg_type == "video_note":
        return ".mp4"
    elif msg_type == "animation":
        return ".gif"
    elif msg_type == "sticker":
        return ".webp"
    elif msg_type == "document":
        if message.document and message.document.file_name:
            return os.path.splitext(message.document.file_name)[1] or ".bin"
        return ".bin"
    
    return ""

def get_video_metadata(filepath):
    """Extract video metadata using ffprobe"""
    try:
        cmd = [
            'ffprobe',
            '-v', 'error',
            '-select_streams', 'v:0',
            '-show_entries', 'stream=width,height,duration',
            '-of', 'json',
            filepath
        ]
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=True)
        data = json.loads(result.stdout)

        if 'streams' in data and data['streams']:
            stream = data['streams'][0]
            width = int(stream['width'])
            height = int(stream['height'])
            duration = int(float(stream['duration']))
            return width, height, duration
    except Exception as e:
        print(f"⚠️ Couldn't extract metadata: {str(e)}")
    return None, None, None

def generate_thumbnail(video_path):
    """Generate a thumbnail from video using FFmpeg"""
    try:
        temp_dir = tempfile.mkdtemp()
        temp_dirs.append(temp_dir)
        thumbnail_path = os.path.join(temp_dir, os.path.basename(video_path) + '.jpg')

        cmd = [
            'ffmpeg',
            '-ss', THUMBNAIL_TIME,
            '-i', video_path,
            '-vframes', '1',
            '-q:v', '2',
            thumbnail_path
        ]
        subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True)
        return thumbnail_path
    except Exception as e:
        print(f"⚠️ Thumbnail generation error: {str(e)}")
        return None

def split_large_file(filepath):
    """Split large files into chunks under MAX_FILE_SIZE"""
    filesize = os.path.getsize(filepath)
    if filesize <= MAX_FILE_SIZE:
        return [filepath]
    
    print(f"\n⚠️ File too large ({filesize/1024/1024/1024:.2f}GB), splitting into chunks...")
    base_name = os.path.basename(filepath)
    temp_dir = tempfile.mkdtemp()
    temp_dirs.append(temp_dir)
    
    try:
        _, _, duration = get_video_metadata(filepath)
        if not duration:
            duration = 1
        
        num_chunks = max(2, math.ceil(filesize / MAX_FILE_SIZE))
        chunk_duration = duration / num_chunks
        
        cmd = [
            'ffmpeg',
            '-i', filepath,
            '-c', 'copy',
            '-map', '0',
            '-f', 'segment',
            '-segment_time', str(math.floor(chunk_duration)),
            '-reset_timestamps', '1',
            os.path.join(temp_dir, f"{base_name}_part%03d.mp4")
        ]
        
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if result.returncode != 0:
            raise subprocess.CalledProcessError(result.returncode, cmd, result.stdout, result.stderr)
        
        chunks = sorted(glob.glob(os.path.join(temp_dir, f"{base_name}_part*.mp4")))
        if not chunks:
            raise Exception("No chunks were created")
            
        print(f"✅ Split into {len(chunks)} chunks")
        return chunks
        
    except Exception as e:
        print(f"❌ Error during splitting: {str(e)}")
        return [filepath]

def parse_chat_identifier(identifier_str):
    """Parse chat identifier from various formats"""
    if not identifier_str:
        return None
        
    # Handle private channel URLs (https://t.me/c/1234567890) with optional parameters
    private_channel_match = re.match(r'https?://t\.me/c/(\d+)(?:/.*)?', identifier_str, re.IGNORECASE)
    if private_channel_match:
        channel_id = private_channel_match.group(1)
        if channel_id.isdigit():
            return int(f'-100{channel_id}')
    
    # Handle public channel/group URLs
    if identifier_str.startswith('https://t.me/'):
        parts = identifier_str.split('/')
        username = parts[-1]
        if not username:  # Handle trailing slash
            username = parts[-2]
        return username
    
    # Handle usernames with @ prefix
    if identifier_str.startswith('@'):
        return identifier_str[1:]
    
    # Handle numeric IDs - return as-is for Pyrogram
    try:
        chat_id = int(identifier_str)
        return chat_id
    except ValueError:
        pass
    
    # Return as-is for usernames without @
    return identifier_str

def find_json_file(folder_path):
    """Find the first JSON file in the folder"""
    json_files = glob.glob(os.path.join(folder_path, '*.json'))
    if not json_files:
        return None, None
    json_path = json_files[0]
    print(f"📋 Found JSON file: {os.path.basename(json_path)}")
    try:
        with open(json_path, 'r') as f:
            data = json.load(f)
        if not isinstance(data, list):
            print("❌ JSON root should be an array")
            return json_path, None
        names = [item['name'] for item in data if isinstance(item, dict) and 'name' in item]
        return json_path, names
    except Exception as e:
        print(f"❌ Error parsing JSON: {e}")
        return json_path, None

def find_file_in_folder(folder, filename):
    """Search for a file by name in the folder recursively"""
    target = filename.lower()
    for root, _, files in os.walk(folder):
        for file in files:
            if file.lower() == target:
                return os.path.join(root, file)
    return None

def match_files_with_json(found_files, json_names, input_folder):
    """Match files to JSON names with user confirmation"""
    if not json_names:
        return found_files

    file_map = {}
    for file_path in found_files:
        filename = os.path.basename(file_path)
        name_without_ext = os.path.splitext(filename)[0]
        normalized_name = normalize_name(name_without_ext)
        file_map[normalized_name] = file_path

    ordered_files = []
    missing_files = []
    used_files = set()

    print("\n🔍 Matching Files to JSON Entries:")
    for name in json_names:
        normalized_json_name = normalize_name(name)

        if normalized_json_name in file_map:
            file_path = file_map[normalized_json_name]
            if file_path in used_files:
                print(f"⚠️ File already matched: {os.path.basename(file_path)}")
                continue
            filename = os.path.basename(file_path)
            print(f"✅ Exact match: '{name}' -> '{filename}'")
            ordered_files.append(file_path)
            used_files.add(file_path)
        else:
            print(f"\n❓ No match found for '{name}'. You can:")
            print("1. Enter a filename to search for")
            print("2. Enter 's' to skip this entry")
            
            while True:
                choice = input(f"Enter filename for '{name}' or 's' to skip: ").strip()
                if choice.lower() == 's':
                    print(f"⏭️ Skipping '{name}'")
                    missing_files.append(name)
                    break
                found_path = find_file_in_folder(input_folder, choice)
                if found_path:
                    if found_path in found_files and found_path not in used_files:
                        print(f"✅ Selected: '{name}' -> '{choice}'")
                        ordered_files.append(found_path)
                        used_files.add(found_path)
                        break
                    elif found_path in used_files:
                        print(f"⚠️ File '{choice}' is already matched to another entry")
                    else:
                        print(f"⚠️ File '{choice}' is not a valid file")
                else:
                    print(f"❌ File '{choice}' not found in the folder")

    print("\n📊 Matching Summary:")
    print(f"  Total JSON entries: {len(json_names)}")
    print(f"  Successfully matched: {len(ordered_files)}")
    print(f"  Skipped entries: {len(missing_files)}")
    
    if missing_files:
        print("\n⚠️ Skipped JSON entries:")
        for name in missing_files:
            print(f"  - {name}")

    return ordered_files

# === DOWNLOAD FUNCTIONS ===
async def download_single_message(chat_id, topic_id, message_id, download_path, allowed_types=["all"]):
    """Download a single message with enhanced peer resolution"""
    retry_count = 0
    base_delay = 5  # Base delay in seconds
    
    while retry_count <= MAX_RETRIES:
        try:
            # Get the message
            msg = await client.get_messages(chat_id, message_ids=message_id)
            if not msg:
                print(f"❌ Message {message_id} not found")
                return None, None, None
            
            # Check if we should process this message type
            if not should_process_message(msg, allowed_types):
                return None, None, None
            
            # Check if message is in the right topic
            if topic_id and hasattr(msg, 'reply_to_message_id'):
                if msg.reply_to_message_id != topic_id:
                    return None, None, None

            msg_type = get_message_type(msg)
            
            # Handle text messages (save as .txt file)
            if msg_type == "text":
                if msg.text:
                    filename = f"text_message_{message_id}.txt"
                    filepath = os.path.join(download_path, filename)
                    
                    # Handle duplicate filenames
                    counter = 1
                    while os.path.exists(filepath):
                        filename = f"text_message_{message_id}_{counter}.txt"
                        filepath = os.path.join(download_path, filename)
                        counter += 1
                    
                    with open(filepath, 'w', encoding='utf-8') as f:
                        f.write(f"Message ID: {message_id}\n")
                        f.write(f"Date: {msg.date}\n")
                        f.write(f"From: {msg.from_user.first_name if msg.from_user else 'Unknown'}\n")
                        f.write("-" * 50 + "\n")
                        f.write(msg.text)
                    
                    print(f"✅ Saved text message: {os.path.basename(filepath)}")
                    return filepath, msg.text, msg_type
                return None, None, None
            
            # Handle location messages
            if msg_type == "location":
                if msg.location:
                    content = f"Location: {msg.location.latitude}, {msg.location.longitude}"
                    filename = f"location_{message_id}.txt"
                    filepath = os.path.join(download_path, filename)
                    
                    with open(filepath, 'w', encoding='utf-8') as f:
                        f.write(f"Message ID: {message_id}\n")
                        f.write(f"Date: {msg.date}\n")
                        f.write(f"Latitude: {msg.location.latitude}\n")
                        f.write(f"Longitude: {msg.location.longitude}\n")
                        if msg.caption:
                            f.write(f"Caption: {msg.caption}\n")
                    
                    print(f"✅ Saved location: {os.path.basename(filepath)}")
                    return filepath, content, msg_type
                return None, None, None
            
            # Handle contact messages
            if msg_type == "contact":
                if msg.contact:
                    content = f"Contact: {msg.contact.first_name} {msg.contact.last_name or ''} - {msg.contact.phone_number}"
                    filename = f"contact_{message_id}.txt"
                    filepath = os.path.join(download_path, filename)
                    
                    with open(filepath, 'w', encoding='utf-8') as f:
                        f.write(f"Message ID: {message_id}\n")
                        f.write(f"Date: {msg.date}\n")
                        f.write(f"First Name: {msg.contact.first_name}\n")
                        f.write(f"Last Name: {msg.contact.last_name or 'N/A'}\n")
                        f.write(f"Phone: {msg.contact.phone_number}\n")
                        if msg.contact.user_id:
                            f.write(f"User ID: {msg.contact.user_id}\n")
                    
                    print(f"✅ Saved contact: {os.path.basename(filepath)}")
                    return filepath, content, msg_type
                return None, None, None
            
            # Handle media messages
            if not msg.media:
                return None, None, None

            # Get original filename based on media type
            filename = None
            if hasattr(msg, get_message_type(msg)) and getattr(msg, get_message_type(msg)):
                media_obj = getattr(msg, get_message_type(msg))
                if hasattr(media_obj, 'file_name') and media_obj.file_name:
                    filename = media_obj.file_name

            # Generate filename if not available
            if not filename:
                if msg.caption:
                    caption = msg.caption.split('\n')[0].strip()
                else:
                    caption = f"{msg_type}_{message_id}"
                
                if not caption:
                    caption = f"{msg_type}_{message_id}"
                
                caption = re.sub(r'[^\w\-_\. ]', '', caption)
                caption = re.sub(r'\.\w+$', '', caption)
                
                if len(caption) > 100:
                    caption = caption[:100]
                
                ext = get_file_extension(msg)
                filename = f"{caption}{ext}"

            # Sanitize filename
            filename = re.sub(r'[^\w\-_\. ]', '', filename)
            
            # Create full filepath
            filepath = os.path.join(download_path, filename)

            # Handle duplicate filenames
            counter = 1
            while os.path.exists(filepath):
                name_part, ext_part = os.path.splitext(filename)
                new_filename = f"{name_part}_{counter}{ext_part}"
                filepath = os.path.join(download_path, new_filename)
                counter += 1

            # Get file size for progress tracking
            file_size = 0
            media_obj = getattr(msg, get_message_type(msg), None)
            if media_obj and hasattr(media_obj, 'file_size'):
                file_size = media_obj.file_size

            # Download the media
            if file_size > 0:
                print(f"📥 Downloading {msg_type} message {message_id}...")
                with tqdm(total=file_size, unit='B', unit_scale=True,
                          unit_divisor=1024, desc=filename, ascii=True) as pbar:
                    
                    last_update = [0]
                    
                    def progress_callback(current, total):
                        now = time.time()
                        if now - last_update[0] >= 1:
                            pbar.update(current - pbar.n)
                            last_update[0] = now
                    
                    await client.download_media(
                        msg,
                        file_name=filepath,
                        progress=progress_callback
                    )
                    
                    if pbar.n < file_size:
                        pbar.update(file_size - pbar.n)
            else:
                print(f"📥 Downloading {msg_type} message {message_id}...")
                await client.download_media(msg, file_name=filepath)
            
            print(f"✅ Downloaded: {os.path.basename(filepath)}")
            return filepath, msg.caption, msg_type
            
        except FloodWait as e:
            wait_time = e.value + 5
            print(f"⏳ Flood wait: sleeping for {wait_time} seconds...")
            await asyncio.sleep(wait_time)
            # Don't count flood waits against retry limit
            
        except PersistentTimestampOutdated as e:
            retry_count += 1
            if retry_count > MAX_RETRIES:
                print(f"❌ Persistent timestamp error after {MAX_RETRIES} retries for message {message_id}")
                return None, None, None
            delay = base_delay * (2 ** retry_count)  # Exponential backoff
            print(f"⚠️ Persistent timestamp outdated. Retry {retry_count}/{MAX_RETRIES} in {delay} seconds...")
            await asyncio.sleep(delay)
            
        except (KeyError, ValueError) as e:
            # Peer resolution error - refresh cache
            retry_count += 1
            if retry_count > MAX_RETRIES:
                print(f"❌ Peer resolution failed after {MAX_RETRIES} retries for message {message_id}")
                return None, None, None
            print(f"⚠️ Peer cache error: {e}. Refreshing peer cache (retry {retry_count}/{MAX_RETRIES})...")
            
            # Force peer cache refresh
            try:
                await resolve_peer_with_cache_refresh(client, chat_id)
                await asyncio.sleep(2)  # Short delay before retry
            except Exception as refresh_error:
                print(f"  ❌ Cache refresh failed: {refresh_error}")
                
        except Exception as e:
            print(f"❌ Critical error downloading message {message_id}: {str(e)}")
            return None, None, None
            
    print(f"❌ Failed to download message {message_id} after {MAX_RETRIES} retries")
    return None, None, None

async def download_messages(source_id, source_topic, start_id, end_id, message_types=["all"]):
    """Download messages without uploading"""
    # Create download directory
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    print(f"📁 Download directory: {DOWNLOAD_DIR}")
    
    # Process each message
    for msg_id in range(start_id, end_id + 1):
        print(f"\n=== Processing Message {msg_id} ===")
        
        # Download message
        file_path, content, msg_type = await download_single_message(
            source_id, 
            source_topic, 
            msg_id, 
            DOWNLOAD_DIR,
            message_types
        )
        
        if not file_path:
            print(f"❌ Failed to download message {msg_id} or message type not allowed")

    print("\n✅ Download completed successfully!")

# === UPLOAD FUNCTIONS ===
async def upload_single_media(filepath, chat_id, thread_id=None, caption="", original_msg_type="video"):
    """Upload a single media file with progress tracking"""
    filename = os.path.basename(filepath)
    filesize = os.path.getsize(filepath)
    retry_count = 0
    base_delay = 5  # Base delay in seconds

    # Use filename as caption if none provided
    if not caption:
        if "_part" in filename:
            base_caption = os.path.splitext(filename.split("_part")[0])[0]
        else:
            base_caption = os.path.splitext(filename)[0]
        caption = base_caption

    # Truncate caption to Telegram's limit
    caption = caption[:1024] if caption else ""

    while retry_count <= MAX_RETRIES:
        try:
            with tqdm(total=filesize, unit='B', unit_scale=True,
                      unit_divisor=1024, desc=filename, ascii=True) as pbar:

                last_update = [0]

                def progress(current, total):
                    now = time.time()
                    if now - last_update[0] >= 1:
                        pbar.update(current - pbar.n)
                        last_update[0] = now

                send_options = {
                    "chat_id": chat_id,
                    "caption": caption,
                    "progress": progress
                }

                # Add reply_to_message_id for forum topics
                if thread_id and thread_id != 1:
                    send_options["reply_to_message_id"] = thread_id

                # Determine file type and use appropriate method
                file_ext = os.path.splitext(filename)[1].lower()
                
                if original_msg_type == "photo" or file_ext in PHOTO_EXTENSIONS:
                    send_options["photo"] = filepath
                    await client.send_photo(**send_options)
                elif original_msg_type == "audio" or file_ext in AUDIO_EXTENSIONS:
                    send_options["audio"] = filepath
                    await client.send_audio(**send_options)
                elif original_msg_type == "video" or file_ext in VIDEO_EXTENSIONS:
                    # Extract video metadata
                    width, height, duration = get_video_metadata(filepath)
                    thumbnail_path = generate_thumbnail(filepath)
                    
                    send_options.update({
                        "video": filepath,
                        "supports_streaming": True,
                        "thumb": thumbnail_path
                    })
                    
                    if width and height and duration:
                        send_options.update({
                            "width": width,
                            "height": height,
                            "duration": duration
                        })
                    
                    await client.send_video(**send_options)
                    
                    # Clean up thumbnail
                    if thumbnail_path and os.path.exists(thumbnail_path):
                        shutil.rmtree(os.path.dirname(thumbnail_path), ignore_errors=True)
                else:
                    # Send as document
                    send_options["document"] = filepath
                    await client.send_document(**send_options)

                if pbar.n < filesize:
                    pbar.update(filesize - pbar.n)

            print(f"✅ Uploaded: {caption} ({filesize/1024/1024:.2f} MB)")
            return True

        except FloodWait as e:
            wait_time = e.value + 10
            print(f"⏳ Flood control: Waiting {wait_time} seconds")
            await asyncio.sleep(wait_time)
            
        except PersistentTimestampOutdated as e:
            retry_count += 1
            if retry_count > MAX_RETRIES:
                print(f"❌ Failed after {MAX_RETRIES} attempts: {filename}")
                return False
            delay = base_delay * (2 ** retry_count)  # Exponential backoff
            print(f"⚠️ Persistent timestamp outdated. Retry {retry_count}/{MAX_RETRIES} in {delay} seconds...")
            await asyncio.sleep(delay)
            
        except (KeyError, ValueError) as e:
            # Peer resolution error - refresh cache
            retry_count += 1
            if retry_count > MAX_RETRIES:
                print(f"❌ Peer resolution failed after {MAX_RETRIES} retries for {filename}")
                return False
            print(f"⚠️ Peer cache error: {e}. Refreshing peer cache (retry {retry_count}/{MAX_RETRIES})...")
            
            try:
                await resolve_peer_with_cache_refresh(client, chat_id)
                await asyncio.sleep(2)  # Short delay before retry
            except Exception as refresh_error:
                print(f"  ❌ Cache refresh failed: {refresh_error}")
                
        except (RPCError, ConnectionError, TimeoutError) as e:
            retry_count += 1
            print(f"⚠️ Retry {retry_count}/{MAX_RETRIES} for {filename}: {e}")
            await asyncio.sleep(RETRY_DELAY)

        except Exception as e:
            print(f"❌ Unexpected error for {filename}: {type(e).__name__} - {e}")
            return False

    print(f"❌ Failed after {MAX_RETRIES} attempts: {filename}")
    return False

async def send_text_message(chat_id, thread_id, content, message_id):
    """Send a text message"""
    retry_count = 0
    base_delay = 5
    
    while retry_count <= MAX_RETRIES:
        try:
            send_options = {
                "chat_id": chat_id,
                "text": content
            }
            
            if thread_id and thread_id != 1:
                send_options["reply_to_message_id"] = thread_id
            
            await client.send_message(**send_options)
            print(f"✅ Sent text message {message_id}")
            return True
            
        except PersistentTimestampOutdated as e:
            retry_count += 1
            if retry_count > MAX_RETRIES:
                print(f"❌ Failed to send text message {message_id} after {MAX_RETRIES} retries")
                return False
            delay = base_delay * (2 ** retry_count)
            print(f"⚠️ Persistent timestamp outdated. Retry {retry_count}/{MAX_RETRIES} in {delay} seconds...")
            await asyncio.sleep(delay)
            
        except (KeyError, ValueError) as e:
            retry_count += 1
            if retry_count > MAX_RETRIES:
                print(f"❌ Peer resolution failed after {MAX_RETRIES} retries for text message {message_id}")
                return False
            print(f"⚠️ Peer cache error: {e}. Refreshing peer cache (retry {retry_count}/{MAX_RETRIES})...")
            
            try:
                await resolve_peer_with_cache_refresh(client, chat_id)
                await asyncio.sleep(2)
            except Exception as refresh_error:
                print(f"  ❌ Cache refresh failed: {refresh_error}")
                
        except Exception as e:
            print(f"❌ Error sending text message {message_id}: {e}")
            return False
            
    return False

async def send_location_message(chat_id, thread_id, latitude, longitude, message_id):
    """Send a location message"""
    retry_count = 0
    base_delay = 5
    
    while retry_count <= MAX_RETRIES:
        try:
            send_options = {
                "chat_id": chat_id,
                "latitude": latitude,
                "longitude": longitude
            }
            
            if thread_id and thread_id != 1:
                send_options["reply_to_message_id"] = thread_id
            
            await client.send_location(**send_options)
            print(f"✅ Sent location message {message_id}")
            return True
            
        except PersistentTimestampOutdated as e:
            retry_count += 1
            if retry_count > MAX_RETRIES:
                print(f"❌ Failed to send location message {message_id} after {MAX_RETRIES} retries")
                return False
            delay = base_delay * (2 ** retry_count)
            print(f"⚠️ Persistent timestamp outdated. Retry {retry_count}/{MAX_RETRIES} in {delay} seconds...")
            await asyncio.sleep(delay)
            
        except (KeyError, ValueError) as e:
            retry_count += 1
            if retry_count > MAX_RETRIES:
                print(f"❌ Peer resolution failed after {MAX_RETRIES} retries for location message {message_id}")
                return False
            print(f"⚠️ Peer cache error: {e}. Refreshing peer cache (retry {retry_count}/{MAX_RETRIES})...")
            
            try:
                await resolve_peer_with_cache_refresh(client, chat_id)
                await asyncio.sleep(2)
            except Exception as refresh_error:
                print(f"  ❌ Cache refresh failed: {refresh_error}")
                
        except Exception as e:
            print(f"❌ Error sending location message {message_id}: {e}")
            return False
            
    return False

async def send_contact_message(chat_id, thread_id, phone_number, first_name, last_name, message_id):
    """Send a contact message"""
    retry_count = 0
    base_delay = 5
    
    while retry_count <= MAX_RETRIES:
        try:
            send_options = {
                "chat_id": chat_id,
                "phone_number": phone_number,
                "first_name": first_name
            }
            
            if last_name:
                send_options["last_name"] = last_name
            
            if thread_id and thread_id != 1:
                send_options["reply_to_message_id"] = thread_id
            
            await client.send_contact(**send_options)
            print(f"✅ Sent contact message {message_id}")
            return True
            
        except PersistentTimestampOutdated as e:
            retry_count += 1
            if retry_count > MAX_RETRIES:
                print(f"❌ Failed to send contact message {message_id} after {MAX_RETRIES} retries")
                return False
            delay = base_delay * (2 ** retry_count)
            print(f"⚠️ Persistent timestamp outdated. Retry {retry_count}/{MAX_RETRIES} in {delay} seconds...")
            await asyncio.sleep(delay)
            
        except (KeyError, ValueError) as e:
            retry_count += 1
            if retry_count > MAX_RETRIES:
                print(f"❌ Peer resolution failed after {MAX_RETRIES} retries for contact message {message_id}")
                return False
            print(f"⚠️ Peer cache error: {e}. Refreshing peer cache (retry {retry_count}/{MAX_RETRIES})...")
            
            try:
                await resolve_peer_with_cache_refresh(client, chat_id)
                await asyncio.sleep(2)
            except Exception as refresh_error:
                print(f"  ❌ Cache refresh failed: {refresh_error}")
                
        except Exception as e:
            print(f"❌ Error sending contact message {message_id}: {e}")
            return False
            
    return False

async def upload_from_folder(target_id, target_topic, folder_path):
    """Upload all files from a folder"""
    # Find all supported files
    supported_files = []
    all_extensions = VIDEO_EXTENSIONS + AUDIO_EXTENSIONS + PHOTO_EXTENSIONS + DOCUMENT_EXTENSIONS
    
    for root, _, files in os.walk(folder_path):
        for file in files:
            if any(file.lower().endswith(ext) for ext in all_extensions):
                supported_files.append(os.path.join(root, file))
    
    if not supported_files:
        print("❌ No supported files found in the folder")
        return
    
    # Check for JSON file for ordering
    json_path, json_names = find_json_file(folder_path)
    if json_names:
        print("🔍 Using JSON for file ordering...")
        supported_files = match_files_with_json(supported_files, json_names, folder_path)
    
    # Print upload list
    print("\n📝 Files to upload:")
    for i, file_path in enumerate(supported_files, 1):
        print(f"  {i}. {os.path.basename(file_path)}")
    
    # Ask for confirmation
    confirm = input("\nProceed with upload? (y/n): ").strip().lower()
    if confirm != 'y':
        print("Upload cancelled.")
        return
    
    # Upload each file
    for file_path in supported_files:
        print(f"\n📤 Uploading: {os.path.basename(file_path)}")
        
        # Determine file type based on extension
        file_ext = os.path.splitext(file_path)[1].lower()
        if file_ext in VIDEO_EXTENSIONS:
            file_type = "video"
        elif file_ext in AUDIO_EXTENSIONS:
            file_type = "audio"
        elif file_ext in PHOTO_EXTENSIONS:
            file_type = "photo"
        else:
            file_type = "document"
        
        await upload_single_media(file_path, target_id, target_topic, original_msg_type=file_type)
    
    print("\n✅ Upload completed successfully!")

# === PEER RESOLUTION ===
async def resolve_peer_with_cache_refresh(client, chat_id):
    """
    Resolve peer with cache refresh for Pyrogram
    """
    try:
        # First try direct resolution
        return await client.get_chat(chat_id)
    except Exception as e:
        print(f"  Direct resolution failed: {e}")
        
        # Try to refresh peer cache by getting dialogs
        print("  🔄 Refreshing peer cache...")
        try:
            # Get recent dialogs to populate peer cache
            dialogs = []
            async for dialog in client.get_dialogs(limit=100):
                dialogs.append(dialog)
                # Check if this is our target chat
                if dialog.chat.id == chat_id:
                    print(f"  ✅ Found target chat in dialogs: {dialog.chat.title}")
                    return dialog.chat
            
            print(f"  📋 Loaded {len(dialogs)} dialogs into cache")
            
            # Try resolution again after cache refresh
            return await client.get_chat(chat_id)
            
        except Exception as e2:
            print(f"  Cache refresh failed: {e2}")
            
            # Final attempt: try to resolve using the channel access hash method
            print("  🔄 Attempting manual peer resolution...")
            try:
                # This forces Pyrogram to resolve the peer
                await client.resolve_peer(chat_id)
                return await client.get_chat(chat_id)
            except Exception as e3:
                print(f"  Manual resolution failed: {e3}")
                raise e  # Re-raise original error

# === CORE TRANSFER FUNCTION ===
async def transfer_messages():
    """Main transfer workflow with support for all message types"""
    global state
    
    # Create download directory
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    print(f"📁 Download directory: {DOWNLOAD_DIR}")
    
    # Parse chat identifiers
    source_id = parse_chat_identifier(state["source_chat"])
    target_id = parse_chat_identifier(state["target_chat"])
    
    print(f"Parsed identifiers:")
    print(f"  Source: {state['source_chat']} -> {source_id}")
    print(f"  Target: {state['target_chat']} -> {target_id}")
    
    # Enhanced chat resolution with cache refresh
    print("\n🔍 Attempting to resolve chats...")
    
    # Try to resolve source chat
    source_chat = None
    try:
        print(f"  Resolving source chat: {source_id}")
        source_chat = await resolve_peer_with_cache_refresh(client, source_id)
        print(f"  ✅ Source chat resolved: {source_chat.title if source_chat.title else 'Unknown'}")
        print(f"     Type: {source_chat.type}")
        print(f"     ID: {source_chat.id}")
        if hasattr(source_chat, 'username') and source_chat.username:
            print(f"     Username: @{source_chat.username}")
    except Exception as e:
        print(f"  ❌ Source chat error: {type(e).__name__}: {e}")
        print(f"❌ Cannot resolve source chat. This could mean:")
        print(f"   1. The channel doesn't exist or has been deleted")
        print(f"   2. The channel is private and you don't have access")
        print(f"   3. There's an issue with your session file")
        print(f"   4. The channel URL is incorrect")
        print(f"\n💡 Try these solutions:")
        print(f"   1. Delete the session file '{SESSION_NAME}.session' and re-authenticate")
        print(f"   2. Verify the channel URL is correct by visiting it in Telegram")
        print(f"   3. Make sure you're still a member of the channel")
        return
    
    # Try to resolve target chat
    target_chat = None
    try:
        print(f"  Resolving target chat: {target_id}")
        target_chat = await resolve_peer_with_cache_refresh(client, target_id)
        print(f"  ✅ Target chat resolved: {target_chat.title if target_chat.title else 'Unknown'}")
        print(f"     Type: {target_chat.type}")
        print(f"     ID: {target_chat.id}")
        if hasattr(target_chat, 'username') and target_chat.username:
            print(f"     Username: @{target_chat.username}")
    except Exception as e:
        print(f"  ❌ Target chat error: {type(e).__name__}: {e}")
        print(f"❌ Cannot resolve target chat. This could mean:")
        print(f"   1. The channel doesn't exist or has been deleted")
        print(f"   2. The channel is private and you don't have access")
        print(f"   3. There's an issue with your session file")
        print(f"   4. The channel URL is incorrect")
        return
    
    # Check if we have admin rights in target
    try:
        me = await client.get_me()
        target_member = await client.get_chat_member(target_id, me.id)
        print(f"  📋 Your status in target chat: {target_member.status}")
        if target_member.status not in ['administrator', 'creator']:
            print(f"  ⚠️ Warning: You may not have permission to send messages")
    except Exception as e:
        print(f"  ⚠️ Could not check permissions: {e}")
    
    # Get message range and types
    start_id = state["start_id"]
    end_id = state["end_id"]
    source_topic = state["source_topic"]
    target_topic = state["target_topic"]
    message_types = state.get("message_types", ["all"])
    
    print(f"\n🔁 Transfer configuration:")
    print(f"   From: {source_chat.title if source_chat and source_chat.title else 'Unknown'} "
          f"(Topic: {source_topic if source_topic else 'Main'})")
    print(f"   To: {target_chat.title if target_chat and target_chat.title else 'Unknown'} "
          f"(Topic: {target_topic if target_topic else 'Main'})")
    print(f"   Messages: {start_id} to {end_id} ({end_id - start_id + 1} messages)")
    print(f"   Types: {', '.join(message_types)}")
    
    # Ask for confirmation
    print(f"\n❓ Continue with transfer? (y/n): ", end="")
    confirm = input().strip().lower()
    if confirm != 'y':
        print("Transfer cancelled.")
        return
    
    print(f"\n🚀 Starting transfer...")
    
    # Statistics tracking
    stats = {
        "processed": 0,
        "skipped": 0,
        "failed": 0,
        "by_type": {}
    }
    
    # Process each message
    for msg_id in range(start_id, end_id + 1):
        # Skip if already processed
        if str(msg_id) in state["processed_messages"]:
            status = state["processed_messages"][str(msg_id)]["status"]
            print(f"⏭️ Skipping message {msg_id} ({status})")
            continue
        
        print(f"\n=== Processing Message {msg_id} ===")
        state["last_processed"] = msg_id
        save_state()
        
        # Get the original message for type detection
        try:
            original_msg = await client.get_messages(source_id, message_ids=msg_id)
            if not original_msg:
                print(f"❌ Message {msg_id} not found")
                state["processed_messages"][str(msg_id)] = {
                    "status": "not_found",
                    "timestamp": datetime.now().isoformat()
                }
                stats["failed"] += 1
                save_state()
                continue
            
            msg_type = get_message_type(original_msg)
            
            # Check if we should process this message type
            if not should_process_message(original_msg, message_types):
                print(f"⏭️ Skipping message {msg_id} (type: {msg_type} not in allowed types)")
                state["processed_messages"][str(msg_id)] = {
                    "status": "type_filtered",
                    "type": msg_type,
                    "timestamp": datetime.now().isoformat()
                }
                stats["skipped"] += 1
                save_state()
                continue
            
            # Update type statistics
            stats["by_type"][msg_type] = stats["by_type"].get(msg_type, 0) + 1
            
        except Exception as e:
            print(f"❌ Error getting message {msg_id}: {e}")
            state["processed_messages"][str(msg_id)] = {
                "status": "error_getting_message",
                "error": str(e),
                "timestamp": datetime.now().isoformat()
            }
            stats["failed"] += 1
            save_state()
            continue
        
        success = False
        
        # Handle different message types
        if msg_type == "text":
            # Send text message directly
            try:
                success = await send_text_message(target_id, target_topic, original_msg.text, msg_id)
            except Exception as e:
                print(f"❌ Error sending text message {msg_id}: {e}")
                
        elif msg_type == "location":
            # Send location message
            try:
                success = await send_location_message(
                    target_id, target_topic, 
                    original_msg.location.latitude, 
                    original_msg.location.longitude, 
                    msg_id
                )
            except Exception as e:
                print(f"❌ Error sending location message {msg_id}: {e}")
                
        elif msg_type == "contact":
            # Send contact message
            try:
                success = await send_contact_message(
                    target_id, target_topic,
                    original_msg.contact.phone_number,
                    original_msg.contact.first_name,
                    original_msg.contact.last_name,
                    msg_id
                )
            except Exception as e:
                print(f"❌ Error sending contact message {msg_id}: {e}")
                
        elif msg_type == "poll":
            # For polls, send as text (can't recreate exact poll)
            try:
                poll_text = f"Poll: {original_msg.poll.question}\n"
                for i, option in enumerate(original_msg.poll.options):
                    poll_text += f"{i+1}. {option.text}\n"
                success = await send_text_message(target_id, target_topic, poll_text, msg_id)
            except Exception as e:
                print(f"❌ Error sending poll message {msg_id}: {e}")
                
        else:
            # Handle media messages (download then upload)
            file_path, caption, _ = await download_single_message(
                source_id, 
                source_topic, 
                msg_id, 
                DOWNLOAD_DIR,
                message_types
            )
            
            if not file_path:
                state["processed_messages"][str(msg_id)] = {
                    "status": "download_failed",
                    "type": msg_type,
                    "timestamp": datetime.now().isoformat()
                }
                stats["failed"] += 1
                save_state()
                continue
            
            # Upload media
            success = await upload_single_media(
                file_path,
                target_id,
                target_topic,
                caption,
                msg_type
            )
            
            # Cleanup downloaded file
            try:
                os.remove(file_path)
            except Exception as e:
                print(f"⚠️ Error deleting file: {e}")
        
        # Update state based on success
        if success:
            state["processed_messages"][str(msg_id)] = {
                "status": "completed",
                "type": msg_type,
                "timestamp": datetime.now().isoformat()
            }
            stats["processed"] += 1
        else:
            state["processed_messages"][str(msg_id)] = {
                "status": "upload_failed" if msg_type in ["video", "photo", "audio", "document"] else "send_failed",
                "type": msg_type,
                "timestamp": datetime.now().isoformat()
            }
            stats["failed"] += 1
        
        save_state()
    
    # Mark transfer as completed
    state["completed"] = True
    save_state()
    
    # Print final statistics
    print("\n" + "="*50)
    print("✅ Transfer completed!")
    print(f"📊 Statistics:")
    print(f"   Total processed: {stats['processed']}")
    print(f"   Skipped: {stats['skipped']}")
    print(f"   Failed: {stats['failed']}")
    print(f"\n📋 By message type:")
    for msg_type, count in stats["by_type"].items():
        print(f"   {msg_type}: {count}")
    
    # Final cleanup
    try:
        shutil.rmtree(DOWNLOAD_DIR, ignore_errors=True)
        print("🧹 Cleaned up download directory")
    except Exception as e:
        print(f"⚠️ Error cleaning up: {e}")
    
    # Delete state file after successful completion
    if delete_state_file():
        print("🧹 Cleanup complete - state file deleted")

# === MAIN FUNCTION ===
async def main():
    global client, state
    
    # Check and kill any existing session processes
    print("🔍 Checking for existing session processes...")
    if not check_and_kill_session_process():
        print("❌ Cannot proceed - session file is locked by another process")
        return
    
    # Parse arguments
    parser = argparse.ArgumentParser(description='Universal Telegram Message Transfer Tool')
    parser.add_argument('--source-chat', help='Source chat ID, username, or URL')
    parser.add_argument('--source-topic', type=int, help='Source topic ID (optional)')
    parser.add_argument('--start', type=int, help='Start message ID')
    parser.add_argument('--end', type=int, help='End message ID')
    parser.add_argument('--target-chat', help='Target chat ID, username, or URL')
    parser.add_argument('--target-topic', type=int, help='Target topic ID (optional)')
    parser.add_argument('--folder', help='Folder path for upload-only mode')
    parser.add_argument('--types', nargs='+', 
                       choices=['all', 'text', 'photo', 'video', 'audio', 'voice', 'video_note', 
                               'animation', 'sticker', 'document', 'location', 'venue', 'contact', 
                               'poll', 'game', 'dice'], 
                       default=['all'],
                       help='Message types to process (default: all)')
    args = parser.parse_args()
    
    # Determine mode based on provided arguments
    if (args.source_chat and args.start is not None and args.end is not None and 
        args.target_chat and args.target_topic is not None):
        # Transfer mode
        mode = "transfer"
        state.update({
            "source_chat": args.source_chat,
            "source_topic": args.source_topic,
            "target_chat": args.target_chat,
            "target_topic": args.target_topic,
            "start_id": args.start,
            "end_id": args.end,
            "message_types": args.types
        })
    elif args.source_chat and args.start is not None and args.end is not None:
        # Download-only mode
        mode = "download"
    elif args.target_chat and args.folder:
        # Upload-only mode
        mode = "upload"
    else:
        print("❌ Invalid combination of arguments")
        print("\nExamples:")
        print("Transfer mode:")
        print("  python tgScript.py --source-chat @source --target-chat @target --target-topic 1 --start 100 --end 200")
        print("  python tgScript.py --source-chat @source --target-chat @target --target-topic 1 --start 100 --end 200 --types text photo video")
        print("\nDownload mode:")
        print("  python tgScript.py --source-chat @source --start 100 --end 200")
        print("  python tgScript.py --source-chat @source --start 100 --end 200 --types video audio")
        print("\nUpload mode:")
        print("  python tgScript.py --target-chat @target --target-topic 1 --folder /path/to/files")
        parser.print_help()
        return
    
    # Load previous state for transfer mode
    if mode == "transfer":
        load_state()
        # Update message types from command line if provided
        if args.types != ['all']:
            state["message_types"] = args.types
    
    # Print selected message types
    message_types = args.types if mode != "transfer" else state.get("message_types", ["all"])
    print(f"🎯 Processing message types: {', '.join(message_types)}")
    
    # Initialize client with no updates
    client = Client(
        SESSION_NAME,
        api_id=API_ID,
        api_hash=API_HASH,
        workdir=".",
        no_updates=True  # Disable background updates to prevent timestamp errors
    )
    
    try:
        await client.start()
        print("✅ Client initialized")
        
        # Get user info
        me = await client.get_me()
        print(f"👤 Logged in as: {me.first_name} {me.last_name or ''}")
        
        # Execute the appropriate mode
        if mode == "transfer":
            print("\n🚀 Starting transfer mode...")
            await transfer_messages()
        elif mode == "download":
            print("\n🚀 Starting download mode...")
            source_id = parse_chat_identifier(args.source_chat)
            await download_messages(source_id, args.source_topic, args.start, args.end, message_types)
        elif mode == "upload":
            print("\n🚀 Starting upload mode...")
            target_id = parse_chat_identifier(args.target_chat)
            await upload_from_folder(target_id, args.target_topic, args.folder)
        
    except SessionPasswordNeeded:
        print("❌ Two-factor authentication required")
    except Exception as e:
        print(f"❌ Critical error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        # Only save state if transfer wasn't completed
        if mode == "transfer" and not state.get("completed", False):
            save_state()
            print("💾 State saved for resuming")
            
        await cleanup_client()

if __name__ == "__main__":
    # Register signal handlers
    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)
    
    # Run main function
    asyncio.run(main())
