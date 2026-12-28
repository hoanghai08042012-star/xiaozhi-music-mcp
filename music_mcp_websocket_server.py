import asyncio
import json
import os
import logging
import re
import uuid
import httpx
from aiohttp import web
import yt_dlp
import websockets

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("xiaozhi-music-mcp")

MCP_ENDPOINT = os.environ.get("MCP_ENDPOINT", "")
# Địa chỉ server Render của bạn để tạo link phát trực tiếp ngắn gọn cho ESP32
RENDER_PUBLIC_URL = os.environ.get("RENDER_EXTERNAL_URL", "https://onrender.com").rstrip("/")

CHINESE_CHAR_PATTERN = re.compile(r'[\u4e00-\u9fff]')
AUDIO_CACHE = {}

def search_vietnam_audio(query: str):
    """Tìm bài hát tiếng Việt đầy đủ và lưu URL gốc vào bộ nhớ đệm"""
    ydl_opts = {
        'format': 'bestaudio[ext=mp3]/bestaudio/best',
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

                if CHINESE_CHAR_PATTERN.search(title) or CHINESE_CHAR_PATTERN.search(uploader):
                    continue
                if duration and duration < 60:
                    continue

                # Ưu tiên link tải thẳng (http/https), nếu không có mới lấy link mặc định
                chosen_url = ""
                for f in track.get("formats", []):
                    f_url = f.get("url", "")
                    if f_url and f.get("protocol") in ("http", "https") and "m3u8" not in f_url and "preview" not in f_url:
                        chosen_url = f_url
                        break
                
                if not chosen_url:
                    default_url = track.get("url", "")
                    if default_url and "m3u8" not in default_url and "preview" not in default_url:
                        chosen_url = default_url

                if chosen_url:
                    track_id = str(uuid.uuid4())[:8]
                    AUDIO_CACHE[track_id] = chosen_url
                    # Giữ tối đa 20 bài trong cache để tiết kiệm RAM
                    if len(AUDIO_CACHE) > 20:
                        oldest_key = next(iter(AUDIO_CACHE))
                        del AUDIO_CACHE[oldest_key]
                    return {
                        "title": title,
                        "artist": uploader,
                        "url": f"{RENDER_PUBLIC_URL}/stream/{track_id}.mp3"
                    }
    except Exception as e:
        logger.error(f"Lỗi tìm nhạc: {e}")
    return None

async def stream_audio_proxy(request):
    """Chuyển tiếp luồng âm thanh sạch và đơn giản nhất xuống cho ESP32-S3"""
    track_id = request.match_info.get("track_id", "").replace(".mp3", "")
    real_url = AUDIO_CACHE.get(track_id)
    if not real_url:
        return web.Response(status=404, text="Audio not found")

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    response = web.StreamResponse(status=200, reason='OK', headers={'Content-Type': 'audio/mpeg'})
    await response.prepare(request)

    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            async with client.stream("GET", real_url, headers=headers) as r:
                async for chunk in r.aiter_bytes(chunk_size=16384):
                    await response.write(chunk)
    except Exception as e:
        logger.warning(f"Ngắt luồng phát: {e}")
    finally:
        await response.write_eof()
    return response

TOOLS = [
    {
        "name": "music_play",
        "description": "Tìm kiếm và phát bài hát nhạc Việt qua loa thiết bị",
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
                "serverInfo": {"name": "xiaozhi-vietnam-music", "version": "4.0.0"}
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
            logger.info(f"Đang tìm và tạo luồng phát cho bài: {song_name}")
            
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
                text_result = f"Không tìm thấy bài hát {song_name}."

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
    app.router.add_get('/stream/{track_id}', stream_audio_proxy)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 10000))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    logger.info(f"Web server chay tai cong {port}")
    await connect_mcp()

if __name__ == "__main__":
    asyncio.run(main())
