"""Minimal read-only Docker API proxy for the monitoring dashboard.

The dashboard only needs a container list and per-container inspection. Keeping
the Docker socket in this tiny process prevents a dashboard compromise from
gaining arbitrary Docker Engine access.
"""
import logging
import os
import re

from aiohttp import ClientSession, UnixConnector, web

DOCKER_SOCK = os.getenv("DOCKER_SOCK", "/var/run/docker.sock")
CONTAINER_ID = re.compile(r"^[a-f0-9]{12,64}$")


async def _docker_json(path: str, request: web.Request):
    connector = UnixConnector(path=DOCKER_SOCK)
    async with ClientSession(connector=connector) as session:
        async with session.get(f"http://docker{path}", params=request.query) as response:
            return web.json_response(await response.json(content_type=None), status=response.status)


async def list_containers(request: web.Request):
    return await _docker_json("/containers/json", request)


async def inspect_container(request: web.Request):
    container_id = request.match_info["container_id"]
    if not CONTAINER_ID.fullmatch(container_id):
        return web.json_response({"error": "invalid container id"}, status=400)
    return await _docker_json(f"/containers/{container_id}/json", request)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    app = web.Application()
    app.router.add_get("/containers/json", list_containers)
    app.router.add_get("/containers/{container_id}/json", inspect_container)
    web.run_app(app, host="0.0.0.0", port=2375)


if __name__ == "__main__":
    main()
