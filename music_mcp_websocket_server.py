import asyncio
import json
import os
import logging
import httpx
from aiohttp import web
import yt_dlp
import websockets

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("xiaozhi-music-mcp")

MCP_ENDPOINT = os.environ.get("MCP_ENDPOINT", "")

# Các máy chủ API Piped thật đang hoạt động
PIPED_INSTANCES = [
    "https://kavin.rocks",
    "https://adminforge.de",
    "https://private.coffee"
]

async def search_piped_audio(query: str):
    async with httpx.AsyncClient(timeout=10.0) as client:
        for instance in PIPED_INSTANCES:
            try:
                res = await client.get(f"{instance}/search", params={"q": query, "filter": "music_songs"})
                if res.status_code != 200:
                    continue
                items = res.json().get("items", [])
                if not items:
                    continue
                
                video_url = items[0].get("url", "")
                if "/watch?v=" not in video_url:
                    continue
                video_id = video_url.split("v=")[1].split("&")[0]
                title = items[0].get("title", query)
                artist = items[0].get("uploaderName", "Music")

                stream_res = await client.get(f"{instance}/streams/{video_id}")
                if stream_res.status_code != 200:
                    continue
                audio_streams = stream_res.json().get("audioStreams", [])
                for stream in audio_streams:
                    if "mp4" in stream.get("mimeType", "") or "m4a" in stream.get("format", "").lower():
                        return {"title": title, "artist": artist, "url": stream.get("url")}
                if audio_streams:
                    return {"title": title, "artist": artist, "url": audio_streams[0].get("url")}
            except Exception as e:
                logger.warning(f"Bỏ qua node {instance}: {e}")
    return None

def search_soundcloud_fallback(query: str):
    # Tìm 5 kết quả đầu trên SoundCloud để lọc tránh bản cover tiếng Trung
    ydl_opts = {
        'format': 'bestaudio[ext=mp3]/bestaudio/best',
        'noplaylist': True,
        'quiet': True,
        'no_warnings': True,
        'default_search': 'scsearch5',
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"{query} official", download=False)
            entries = info.get('entries', [])
            for track in entries:
                url = track.get("url", "")
                # Bỏ qua các bản chỉ cho nghe thử 30 giây (preview)
                if url and "preview" not in url:
                    return {
                        "title": track.get("title", query),
                        "artist": track.get("uploader", "SoundCloud"),
                        "url": url
                    }
            if entries and entries[0].get("url"):
                return {
                    "title": entries[0].get("title", query),
                    "artist": entries[0].get("uploader", "SoundCloud"),
                    "url": entries[0].get("url")
                }
    except Exception as e:
        logger.error(f"Lỗi SoundCloud: {e}")
    return None

TOOLS = [
    {
        "name": "music_play",
        "description": "Tìm kiếm và phát bài hát bản gốc theo tên bài hát và tên ca sĩ",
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
                "serverInfo": {"name": "xiaozhi-vietnam-music", "version": "2.1.0"}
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
            logger.info(f"Đang tìm bản gốc: {song_name}")
            
            song_data = await search_piped_audio(song_name)
            
            if not song_data or not song_data.get("url"):
                loop = asyncio.get_event_loop()
                song_data = await loop.run_in_executor(None, search_soundcloud_fallback, song_name)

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
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 10000))
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    logger.info(f"Web server chay tai cong {port}")
    await connect_mcp()

if __name__ == "__main__":
    asyncio.run(main())
