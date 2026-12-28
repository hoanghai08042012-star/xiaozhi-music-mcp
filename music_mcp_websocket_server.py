import asyncio
import json
import os
import logging
import re
from aiohttp import web
import yt_dlp
import websockets

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("xiaozhi-music-mcp")

MCP_ENDPOINT = os.environ.get("MCP_ENDPOINT", "")

CHINESE_CHAR_PATTERN = re.compile(r'[\u4e00-\u9fff]')

def search_vietnam_audio(query: str):
    """Chỉ lấy link file âm thanh trực tiếp (.mp3/.m4a) tương thích 100% với ESP32-S3"""
    ydl_opts = {
        'noplaylist': True,
        'quiet': True,
        'no_warnings': True,
        'default_search': 'scsearch15',
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(query, download=False)
            entries = info.get('entries', [])
            
            for track in entries:
                title = track.get("title", "")
                uploader = track.get("uploader", "")
                duration = track.get("duration", 0)

                # Bỏ qua tiếng Trung và các đoạn ngắn dưới 60s
                if CHINESE_CHAR_PATTERN.search(title) or CHINESE_CHAR_PATTERN.search(uploader):
                    continue
                if duration and duration < 60:
                    continue

                # Quét danh sách định dạng của bài hát, chỉ chọn link tải thẳng (không dùng m3u8)
                formats = track.get("formats", [])
                for f in formats:
                    f_url = f.get("url", "")
                    protocol = f.get("protocol", "")
                    ext = f.get("ext", "")
                    if f_url and protocol in ("http", "https") and "m3u8" not in f_url and "preview" not in f_url:
                        if ext in ("mp3", "m4a", "ogg", "wav"):
                            return {
                                "title": title,
                                "artist": uploader,
                                "url": f_url
                            }
    except Exception as e:
        logger.error(f"Lỗi tìm nhạc: {e}")
    return None

TOOLS = [
    {
        "name": "music_play",
        "description": "Tìm kiếm và phát bài hát nhạc Việt tương thích với loa ESP32",
        "inputSchema": {
            "type": "object",
            "properties": {
                "song": {
                    "type": "string",
                    "description": "Tên bài hát và tên ca sĩ cần nghe"
                }
            },
            "required": ["song"]
        }
    }
]

async def handle_message(ws, message_str):
    try:
        msg = json.loads(message_str)
    except Exception:
        return

    msg_id = msg.get("id")
    method = msg.get("method")

    if method == "initialize":
        response = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "xiaozhi-vietnam-music", "version": "3.2.0"}
            }
        }
        await ws.send(json.dumps(response))

    elif method == "tools/list":
        response = {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {"tools": TOOLS}
        }
        await ws.send(json.dumps(response))

    elif method == "tools/call":
        params = msg.get("params", {})
        tool_name = params.get("name")
        args = params.get("arguments", {})

        if tool_name == "music_play":
            song_name = args.get("song", "")
            logger.info(f"Đang tìm file MP3 trực tiếp cho bài: {song_name}")
            
            loop = asyncio.get_event_loop()
            song_data = await loop.run_in_executor(None, search_vietnam_audio, song_name)

            if song_data and song_data["url"]:
                text_result = (
                    f"Tìm thấy bài hát: {song_data['title']} - {song_data['artist']}\n"
                    f"Hãy gọi ngay công cụ self.music.play_url trên thiết bị để phát:\n"
                    f"  url={song_data['url']}\n"
                    f"  title={song_data['title']}\n"
                    f"  artist={song_data['artist']}"
                )
            else:
                text_result = f"Không tìm thấy bản phát trực tiếp cho bài {song_name}."

            response = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": text_result}]
                }
            }
            await ws.send(json.dumps(response))

async def connect_mcp():
    if not MCP_ENDPOINT:
        logger.error("CHUA CO BIEN MCP_ENDPOINT TREN RENDER!")
        return

    while True:
        try:
            logger.info("Dang ket noi toi Xiaozhi MCP Endpoint...")
            async with websockets.connect(MCP_ENDPOINT, ping_interval=20, ping_timeout=20) as ws:
                logger.info("DA KET NOI THANH CONG VOI XIAOZHI!")
                async for message in ws:
                    asyncio.create_task(handle_message(ws, message))
        except Exception as e:
            logger.error(f"Mat ket noi ({e}), thu lai sau 5 giay...")
            await asyncio.sleep(5)

async def health_check(request):
    return web.Response(text="OK")

async def main():
    app = web.Application()
    app.router.add_get('/', health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 10000))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    logger.info(f"Web server chay tai cong {port}")
    await connect_mcp()

if __name__ == "__main__":
    asyncio.run(main())
