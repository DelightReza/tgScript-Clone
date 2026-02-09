# Telegram Video Transfer Tool

This tool allows you to:
1. Transfer videos from one Telegram chat/topic to another (with state tracking)
2. Download videos from a Telegram chat/topic
3. Upload videos from a local folder to a Telegram chat/topic

## Prerequisites

- Python 3.7+
- FFmpeg (for video processing)

## Installation

1. **Clone the repository:**
   ```bash
   git clone https://github.com/DelightReza/tgScript
   cd tgScript
   ```

2. **Create a virtual environment (optional but recommended):**
   ```bash
   python -m venv venv
   ```
   #### On Linux:
   ```bash
   source venv/bin/activate
   ```
   #### On Windows:
   ```
   venv\Scripts\activate
   ```

4. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

5. **Set up environment variables:**
   - Copy `__sample.env` to `.env`
   - Fill in your Telegram API credentials and adjust settings as needed
   ```bash
   cp __sample.env .env
   ```
   - Edit `.env` with your favorite text editor

## Configuration

The following settings are available in the `.env` file:

| Variable           | Description                                                                 |
|--------------------|-----------------------------------------------------------------------------|
| `API_ID`           | Your Telegram API ID (get from https://my.telegram.org)                     |
| `API_HASH`         | Your Telegram API hash                                                      |
| `SESSION_NAME`     | Session file name (default: 'tgScript)                                       |
| `MAX_FILE_SIZE`    | Maximum file size in GB (files larger than this will be split)              |
| `THUMBNAIL_TIME`   | Time in the video to capture for thumbnail (format: HH:MM:SS)               |
| `MAX_RETRIES`      | Maximum number of retries for failed uploads                                |
| `RETRY_DELAY`      | Seconds to wait between retries                                             |
| `VIDEO_EXTENSIONS` | Comma-separated list of video file extensions to process                    |
| `DOWNLOAD_DIR`     | Directory to store downloaded files (default: 'tg_downloads')               |

## Usage

### 1. Transfer Mode (Download + Upload)
Transfer videos from a source chat/topic to a target chat/topic:

```bash
python script.py \
  --source-chat SOURCE_CHAT_ID \
  --source-topic SOURCE_TOPIC_ID \
  --start START_MESSAGE_ID \
  --end END_MESSAGE_ID \
  --target-chat TARGET_CHAT_ID \
  --target-topic TARGET_TOPIC_ID
```

- `SOURCE_CHAT_ID` and `TARGET_CHAT_ID` can be:
  - Channel/group username (with or without '@')
  - Channel/group URL (e.g., `https://t.me/channel_username`)
  - Private channel ID (e.g., `-1001234567890`)
  - For private channels: use URL in format `https://t.me/c/1234567890` (the numbers are the channel ID without the `-100` prefix)

- `SOURCE_TOPIC_ID` and `TARGET_TOPIC_ID` are optional (omit for non-forum chats)
- `START_MESSAGE_ID` and `END_MESSAGE_ID` define the range of messages to process

### 2. Download-Only Mode
Download videos from a source chat/topic to the local directory:

```bash
python script.py \
  --source-chat SOURCE_CHAT_ID \
  --source-topic SOURCE_TOPIC_ID \
  --start START_MESSAGE_ID \
  --end END_MESSAGE_ID
```

### 3. Upload-Only Mode
Upload videos from a local folder to a target chat/topic:

```bash
python script.py \
  --target-chat TARGET_CHAT_ID \
  --target-topic TARGET_TOPIC_ID \
  --folder UPLOAD_FOLDER
```

- The script will look for a JSON file in the folder for ordering (optional)
- If a JSON file is found, you'll be prompted to match files

## Features

- **Resumable transfers**: Progress is saved in `transfer_state.json`
- **Large file handling**: Files >1.8GB are automatically split
- **Thumbnail generation**: Auto-generated from videos
- **JSON-based ordering**: For sequential uploads
- **Progress tracking**: Visual progress bars for downloads/uploads
- **Flood control**: Automatic handling of Telegram rate limits

## Notes

- First run will prompt you to log in to your Telegram account
- For private channels, make sure your account has access
- Press Ctrl+C to safely stop and save state (transfer mode)
- Downloaded files are stored in `tg_downloads` by default

## FFmpeg Installation

### Linux
```bash
sudo apt update
sudo apt install ffmpeg
```

### macOS (using Homebrew)
```bash
brew install ffmpeg
```

### Windows
1. Download from https://ffmpeg.org/download.html
2. Extract the ZIP file
3. Add the `bin` folder to your system PATH


This documentation provides clear setup instructions, configuration details, and usage examples for all three modes of operation. Users can easily understand how to configure the tool through the .env file and how to run it for different scenarios
