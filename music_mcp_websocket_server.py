import asyncio
import json
import os
import logging
import re
import httpx
from aiohttp import web
import websockets

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("xiaozhi-music-mcp")

MCP_ENDPOINT = os.environ.get("MCP_ENDPOINT", "")

async def search_vietnam_music(query: str):
    """Tìm kiếm và lấy link MP3 trực tiếp từ Nhaccuatui (kho nhạc Việt bản gốc)"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://nhaccuatui.com"
    }
    async with httpx.AsyncClient(timeout=15.0, follow_redirects=True, headers=headers) as client:
        try:
            # 1. Tìm kiếm bài hát trên Nhaccuatui
            search_url = "https://nhaccuatui.com"
            res = await client.get(search_url, params={"q": query})
            
            # Lấy link trang chi tiết bài hát đầu tiên
            match = re.search(r'href="(https://www\.nhaccuatui\.com/bai-hat/[^"]+\.html)"', res.text)
            if not match:
                return None
            song_page_url = match.group(1)

            # 2. Lấy XML chứa link MP3 trực tiếp từ trang bài hát
            page_res = await client.get(song_page_url)
            xml_match = re.search(r'player\.peConfig\.xmlURL\s*=\s*"([^"]+)"', page_res.text)
            if not xml_match:
                return None
            xml_url = xml_match.group(1)

            xml_res = await client.get(xml_url)
            mp3_match = re.search(r'<location><!\[CDATA\[(https?://[^\]]+\.mp3[^\]]*)\]\]></location>', xml_res.text)
            title_match = re.search(r'<title><!\[CDATA\[([^\]]+)\]\]></title>', xml_res.text)
            creator_match = re.search(r'<creator><!\[CDATA\[([^\]]+)\]\]></creator>', xml_res.text)

            if mp3_match:
                return {
                    "title": title_match.group(1) if title_match else query,
                    "artist": creator_match.group(1) if creator_match else "V-Pop",
                    "url": mp3_match.group(1)
                }
        except Exception as e:
            logger.error(f"Lỗi tìm nhạc Việt: {e}")
    return None

TOOLS = [
    {
        "name": "music_play",
        "description": "Tìm kiếm và phát bài hát nhạc Việt bản gốc theo tên bài hát và ca sĩ",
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
                "serverInfo": {"name": "xiaozhi-vietnam-music", "version": "3.0.0"}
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
            logger.info(f"Đang tìm nhạc Việt gốc: {song_name}")
            
            song_data = await search_vietnam_music(song_name)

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
