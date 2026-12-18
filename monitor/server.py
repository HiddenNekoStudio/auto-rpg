"""
monitor/server.py — web dashboard for Telegram AutoRPG.
Proxies API requests to the bot and queries Docker socket for container status.
"""
import asyncio
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.error import URLError
from urllib.request import urlopen

from aiohttp import ClientConnectorError, ClientSession, ClientTimeout, web

API_URL = os.getenv("API_URL", "http://localhost:8081")
COMPOSE_PROJECT = os.getenv("COMPOSE_PROJECT_NAME", "tg_autorpg")
_API_TOKEN = os.getenv("API_TOKEN")
DOCKER_API_URL = os.getenv("DOCKER_API_URL", "http://docker_api_proxy:2375").rstrip("/")
logging.basicConfig(level=logging.INFO)
log = logging.getLogger("monitor")


async def _fetch_json(url):
    last_exc = None
    headers = {"Authorization": f"Bearer {_API_TOKEN}"} if _API_TOKEN else None
    for attempt in range(1, 4):
        try:
            async with ClientSession() as session:
                async with session.get(url, headers=headers, timeout=ClientTimeout(total=5)) as resp:
                    body = await resp.json(content_type=None)
                    return resp.status, body
        except (TimeoutError, ClientConnectorError, OSError) as exc:
            last_exc = exc
            if attempt < 3:
                await asyncio.sleep(0.5 * attempt)
    return 502, {"error": f"Upstream unavailable: {last_exc}"}


async def proxy_stats(request):
    status, data = await _fetch_json(f"{API_URL}/api/stats")
    return web.json_response(data, status=status)


async def proxy_players(request):
    search = request.query.get("search", "")
    url = f"{API_URL}/api/players"
    if search:
        url += "?" + urlencode({"search": search})
    status, data = await _fetch_json(url)
    return web.json_response(data, status=status)


async def proxy_player_detail(request):
    uid = request.match_info.get("uid")
    status, data = await _fetch_json(f"{API_URL}/api/players/{uid}")
    if status == 404:
        return web.json_response({"error": "Player not found"}, status=404)
    return web.json_response(data, status=status)


async def proxy_clan_bosses(request):
    status, data = await _fetch_json(f"{API_URL}/api/clan_bosses")
    return web.json_response(data, status=status)


async def proxy_raid_boss(request):
    status, data = await _fetch_json(f"{API_URL}/api/raid_boss")
    return web.json_response(data, status=status)


async def proxy_arena_top(request):
    status, data = await _fetch_json(f"{API_URL}/api/arena/top")
    return web.json_response(data, status=status)


def _docker_get(path: str):
    """Fetch JSON from the restricted Docker read-only proxy."""
    try:
        with urlopen(f"{DOCKER_API_URL}{path}", timeout=3) as response:
            return json.loads(response.read().decode("utf-8"))
    except (OSError, URLError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"docker proxy request failed: {exc}") from exc


def _query_docker_containers():
    """Query the restricted Docker proxy for compose project containers."""
    try:
        containers_raw = _docker_get("/containers/json?all=1")
    except Exception as e:
        return [{"error": f"docker query failed: {e}"}]

    if not isinstance(containers_raw, list):
        return [{"error": f"unexpected payload type: {type(containers_raw).__name__}"}]

    now_ts = int(time.time())
    out = []
    for c in containers_raw:
        labels = c.get("Labels") or {}
        project = labels.get("com.docker.compose.project", "")
        if project != COMPOSE_PROJECT:
            continue

        name = (c.get("Names") or ["?"])[0].lstrip("/")
        state = c.get("State", "unknown")
        status = c.get("Status", "")
        created = c.get("Created", 0)
        image = c.get("Image", "")

        health_status = None
        try:
            cid = c.get("Id", "")
            if cid:
                insp = _docker_get(f"/containers/{cid}/json")
                health = (insp.get("State") or {}).get("Health") or {}
                health_status = health.get("Status")
        except Exception:
            pass

        uptime_seconds = max(0, now_ts - int(created)) if created else 0

        out.append({
            "name": name,
            "service": labels.get("com.docker.compose.service", ""),
            "image": image,
            "state": state,
            "status": status,
            "health": health_status,
            "uptime_seconds": uptime_seconds,
        })

    out.sort(key=lambda x: x.get("service") or x.get("name", ""))
    return out


async def handle_status(request):
    """Composite status: bot (from upstream) + containers (from Docker socket)."""
    bot_status, bot_data = await _fetch_json(f"{API_URL}/api/bot")
    if bot_status != 200:
        detail = bot_data.get("error") if isinstance(bot_data, dict) else None
        bot_data = {
            "status": "unreachable", "alive": False, "db_connected": False,
            "error": detail or f"Bot API returned HTTP {bot_status}",
        }

    containers = await asyncio.get_event_loop().run_in_executor(
        None, _query_docker_containers
    )

    return web.json_response({
        "bot": bot_data,
        "containers": containers,
    })


async def handle_api_root(request):
    return web.json_response({
        "endpoints": {
            "/api/stats": "Global statistics",
            "/api/status": "Bot + container status",
            "/api/players": "Player list (?search=name)",
            "/api/players/{uid}": "Player detail",
            "/api/clan_bosses": "Active clan bosses",
            "/api/raid_boss": "Active world raid boss",
            "/api/arena/top": "Arena leaderboard by best wave",
        }
    })


def main():
    app = web.Application()
    app.router.add_get("/api", handle_api_root)
    app.router.add_get("/api/stats", proxy_stats)
    app.router.add_get("/api/status", handle_status)
    app.router.add_get("/api/players", proxy_players)
    app.router.add_get("/api/players/{uid}", proxy_player_detail)
    app.router.add_get("/api/clan_bosses", proxy_clan_bosses)
    app.router.add_get("/api/raid_boss", proxy_raid_boss)
    app.router.add_get("/api/arena/top", proxy_arena_top)
    app.router.add_static("/", path=str(Path(__file__).parent / "static"), show_index=True)

    port = int(os.getenv("PORT", "8082"))
    web.run_app(app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
