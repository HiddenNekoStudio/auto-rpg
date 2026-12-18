#!/usr/bin/env python3
"""Monitor Hysteria traffic and fail over between configured endpoints."""

import asyncio
import io
import json
import logging
import os
import shutil
import signal
import socket
import sys
import tarfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import aiohttp
import yaml

# --- Config ---
CONTAINER_NAME = os.getenv("VPN_CONTAINER", "hysteria_vpn")
DOCKER_SOCKET = os.getenv("DOCKER_SOCKET", "/var/run/docker.sock")
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "30"))
SERVER_CHECK_TIMEOUT = int(os.getenv("SERVER_CHECK_TIMEOUT", "3"))
VPN_HEALTH_URL = os.getenv("VPN_HEALTH_URL", "https://api.telegram.org/")
VPN_IMAGE = os.getenv("VPN_IMAGE", "tobyxdd/hysteria:latest")
VPN_PROBE_TIMEOUT = int(os.getenv("VPN_PROBE_TIMEOUT", "25"))
VPN_CONFIG_PATH = os.getenv("VPN_CONFIG_PATH", "/etc/hysteria/config.yaml")
SERVERS_FILE = os.getenv("SERVERS_FILE", "/app/servers.json")
BACKUP_DIR = os.getenv("BACKUP_DIR", "/app/backups")
STARTUP_GRACE = int(os.getenv("STARTUP_GRACE", "20"))
MAX_RESTART_ATTEMPTS = int(os.getenv("MAX_RESTART_ATTEMPTS", "3"))
RESTART_COOLDOWN = int(os.getenv("RESTART_COOLDOWN", "120"))
CONSECUTIVE_FAILURES_REQUIRED = int(os.getenv("CONSECUTIVE_FAILURES_REQUIRED", "3"))

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger("vpn_monitor")


class ServerManager:
    """Manages VPN server list and config failover."""

    def __init__(self, servers_file: str = SERVERS_FILE, config_path: str = VPN_CONFIG_PATH):
        self.servers_file = Path(servers_file)
        self.config_path = Path(config_path)
        self.backup_dir = Path(BACKUP_DIR)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.servers = self._load_servers()
        self.current_server = self._get_current_server()

    def _load_servers(self) -> list[dict]:
        if not self.servers_file.exists():
            logger.warning(f"Servers file not found: {self.servers_file}")
            return []
        try:
            with open(self.servers_file) as f:
                servers = json.load(f)
            logger.info(f"Loaded {len(servers)} servers")
            return servers
        except Exception as e:
            logger.error(f"Failed to load servers: {e}")
            return []

    def _get_current_server(self) -> dict | None:
        if not self.config_path.exists():
            logger.error(f"Config not found: {self.config_path}")
            return None
        try:
            with open(self.config_path) as f:
                config = yaml.safe_load(f)
            server_str = config.get("server", "")
            if ":" in server_str:
                host, port = server_str.rsplit(":", 1)
                port = int(port)
            else:
                host, port = server_str, 443
            sni = config.get("tls", {}).get("sni", host)
            return {"host": host, "port": port, "sni": sni}
        except Exception as e:
            logger.error(f"Failed to parse config: {e}")
            return None

    async def check_server_reachable(self, host: str, port: int) -> bool:
        """UDP reachability check for QUIC/Hysteria."""
        try:
            loop = asyncio.get_event_loop()
            await asyncio.wait_for(
                loop.getaddrinfo(host, port, family=socket.AF_UNSPEC, type=socket.SOCK_DGRAM),
                timeout=SERVER_CHECK_TIMEOUT,
            )
        except (TimeoutError, OSError):
            return False
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setblocking(False)
            loop = asyncio.get_event_loop()
            infos = await loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM)
            if not infos:
                sock.close()
                return False
            ip = infos[0][4][0]
            await asyncio.wait_for(loop.sock_sendto(sock, b"\x00", (ip, port)), timeout=SERVER_CHECK_TIMEOUT)
            try:
                await asyncio.wait_for(loop.sock_recv(sock, 1024), timeout=1.0)
            except TimeoutError:
                pass
            sock.close()
            return True
        except (TimeoutError, OSError):
            return False
        except Exception:
            return False

    async def get_next_server(self) -> dict | None:
        current_host = self.current_server["host"] if self.current_server else None
        for server in self.servers:
            if server["host"] == current_host:
                continue
            host = server["host"]
            port = server.get("port", 443)
            label = server.get("label", host)
            reachable = await self.check_server_reachable(host, port)
            if reachable:
                logger.info(f"Fallback found: {label} ({host}:{port})")
                return server
        return None

    @staticmethod
    def endpoint_key(server: dict) -> tuple[str, int]:
        return server["host"], int(server.get("port", 443))

    def get_next_configured_server(self, excluded_endpoints: set[tuple[str, int]]) -> dict | None:
        """Return the next configured endpoint not tried during this outage."""
        current = self.endpoint_key(self.current_server) if self.current_server else None
        for server in self.servers:
            endpoint = self.endpoint_key(server)
            if endpoint != current and endpoint not in excluded_endpoints:
                return server
        return None

    def _backup_config(self):
        if not self.config_path.exists():
            return
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup_path = self.backup_dir / f"config_{timestamp}.yaml"
        shutil.copy2(self.config_path, backup_path)
        logger.info(f"Config backed up: {backup_path.name}")
        backups = sorted(self.backup_dir.glob("config_*.yaml"))
        for old in backups[:-10]:
            old.unlink()

    def update_config(self, server: dict) -> bool:
        if not self.config_path.exists():
            return False
        try:
            self._backup_config()
            with open(self.config_path) as f:
                config = yaml.safe_load(f)
            host = server["host"]
            port = server.get("port", 443)
            sni = server.get("sni", host)
            config["server"] = f"{host}:{port}"
            config.setdefault("tls", {})["sni"] = sni
            with open(self.config_path, "w") as f:
                yaml.dump(config, f, default_flow_style=False, allow_unicode=True)
            self.current_server = {"host": host, "port": port, "sni": sni}
            logger.info(f"Config updated -> {server.get('label', host)} ({host}:{port})")
            return True
        except Exception as e:
            logger.error(f"Failed to update config: {e}")
            return False


class DockerClient:
    """Minimal Docker API client."""

    def __init__(self, socket_path: str = DOCKER_SOCKET):
        self.socket_path = socket_path

    async def _request(self, method: str, path: str, **kwargs) -> dict:
        url = f"http://localhost{path}"
        connector = aiohttp.UnixConnector(path=self.socket_path)
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.request(method, url, **kwargs) as resp:
                body = await resp.text()
                if resp.status >= 400:
                    raise RuntimeError(f"Docker API {method} {path} returned {resp.status}: {body[:300]}")
                if not body:
                    return {}
                return json.loads(body)

    async def get_container(self, name: str) -> dict | None:
        try:
            containers = await self._request("GET", "/containers/json", params={"all": "true"})
            for c in containers:
                if any(name in n for n in c.get("Names", [])):
                    return c
            return None
        except Exception as e:
            logger.error(f"Docker API error: {e}")
            return None

    async def restart_container(self, name: str) -> bool:
        try:
            container = await self.get_container(name)
            if not container:
                return False
            cid = container["Id"]
            await self._request("POST", f"/containers/{cid}/restart")
            logger.info(f"Restarted {name} ({cid[:12]})")
            return True
        except Exception as e:
            logger.error(f"Restart failed: {e}")
            return False

    async def probe_server(self, server: dict, config_path: Path, health_url: str) -> bool:
        """Run an isolated Hysteria client against a candidate and probe its tunnel."""
        probe_name = f"vpn-probe-{uuid.uuid4().hex[:10]}"
        container_id = None
        try:
            containers = await self._request("GET", "/containers/json", params={"all": "true"})
            vpn = next((c for c in containers if any(n.lstrip("/") == CONTAINER_NAME for n in c.get("Names", []))), None)
            if not vpn:
                logger.error("Cannot probe candidate: VPN container not found")
                return False
            details = await self._request("GET", f"/containers/{vpn['Id']}/json")
            networks = details.get("NetworkSettings", {}).get("Networks", {})
            if not networks:
                logger.error("Cannot probe candidate: VPN container has no Docker network")
                return False

            with config_path.open() as f:
                config = yaml.safe_load(f) or {}
            config["server"] = f"{server['host']}:{server.get('port', 443)}"
            config.setdefault("tls", {})["sni"] = server.get("sni", server["host"])
            config.setdefault("http", {})["listen"] = "0.0.0.0:18080"
            config.setdefault("socks5", {})["listen"] = "0.0.0.0:11080"
            config_bytes = yaml.safe_dump(config, allow_unicode=True).encode()

            archive = io.BytesIO()
            with tarfile.open(fileobj=archive, mode="w") as tar:
                info = tarfile.TarInfo("tmp/vpn-monitor-probe.yaml")
                info.size = len(config_bytes)
                tar.addfile(info, io.BytesIO(config_bytes))

            created = await self._request(
                "POST", f"/containers/create?name={probe_name}",
                json={
                    "Image": VPN_IMAGE,
                    "Cmd": ["client", "-c", "/tmp/vpn-monitor-probe.yaml"],
                    "HostConfig": {"NetworkMode": next(iter(networks)), "AutoRemove": True, "Memory": 96 * 1024 * 1024},
                },
            )
            container_id = created["Id"]
            await self._request(
                "PUT", f"/containers/{container_id}/archive?path=/",
                data=archive.getvalue(), headers={"Content-Type": "application/x-tar"},
            )
            await self._request("POST", f"/containers/{container_id}/start")

            checker = ProxyChecker()
            deadline = time.monotonic() + VPN_PROBE_TIMEOUT
            while time.monotonic() < deadline:
                if await checker.check_http_proxy(f"{probe_name}:18080", health_url):
                    logger.info("Candidate VPN server %s passed isolated tunnel probe", server["host"])
                    return True
                await asyncio.sleep(1)
            logger.warning("Candidate VPN server %s failed isolated tunnel probe", server["host"])
            return False
        except Exception as e:
            logger.warning("Candidate VPN server %s probe failed: %s", server.get("host"), e)
            return False
        finally:
            if container_id:
                try:
                    await self._request("POST", f"/containers/{container_id}/stop", params={"t": 1})
                except Exception:
                    pass
                try:
                    # AutoRemove removes running containers after stop, while a
                    # created-but-never-started container still needs explicit cleanup.
                    await self._request("DELETE", f"/containers/{container_id}?force=true&v=true")
                except Exception:
                    pass


class ProxyChecker:
    """Checks proxy port availability."""

    def __init__(self):
        self.socks5_host = os.getenv("SOCKS5_PROXY", f"socks5://{CONTAINER_NAME}:1080").replace("socks5://", "")
        self.http_host = os.getenv("HTTP_PROXY", f"http://{CONTAINER_NAME}:8080").replace("http://", "")

    def _parse_addr(self, addr: str) -> tuple[str, int]:
        if ":" in addr:
            h, p = addr.rsplit(":", 1)
            return h, int(p)
        return addr, 80

    async def check_port(self, host: str, port: int) -> bool:
        """TCP connect to verify proxy is listening."""
        try:
            _, writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=3
            )
            writer.close()
            await writer.wait_closed()
            return True
        except (TimeoutError, OSError):
            return False

    async def check_all(self) -> dict:
        sh, sp = self._parse_addr(self.socks5_host)
        hh, hp = self._parse_addr(self.http_host)

        socks5_ok = await self.check_port(sh, sp)
        http_ok = await self.check_port(hh, hp)

        if socks5_ok:
            logger.info(f"SOCKS5 {sh}:{sp} OK")
        else:
            logger.warning(f"SOCKS5 {sh}:{sp} DOWN")

        if http_ok:
            logger.info(f"HTTP {hh}:{hp} OK")
        else:
            logger.warning(f"HTTP {hh}:{hp} DOWN")

        return {"socks5": socks5_ok, "http": http_ok, "any": socks5_ok or http_ok}

    async def check_vpn_traffic(self) -> bool:
        """Verify a real HTTPS request through the configured HTTP proxy."""
        return await self.check_http_proxy(self.http_host, VPN_HEALTH_URL)

    async def check_http_proxy(self, proxy_host: str, health_url: str) -> bool:
        proxy_url = f"http://{proxy_host}"
        timeout = aiohttp.ClientTimeout(total=8)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(health_url, proxy=proxy_url, allow_redirects=False) as response:
                    # Any normal origin response proves that the request crossed
                    # the tunnel. A proxy error (407) or server-side 5xx does not.
                    return 200 <= response.status < 500 and response.status != 407
        except (aiohttp.ClientError, TimeoutError, OSError) as exc:
            logger.debug("VPN traffic probe failed via proxy %s: %s", proxy_host, exc)
            return False


class VPMMonitor:
    """Monitor VPN traffic through its proxy and fail over when it stops."""

    def __init__(self):
        self.docker = DockerClient()
        self.server_mgr = ServerManager()
        self.proxy_checker = ProxyChecker()
        self.restart_count = 0
        self.last_restart_time = 0.0
        self.consecutive_failures = 0
        self.tried_servers: set[tuple[str, int]] = set()
        self.running = True
        self.last_event_time = time.time()
        self.stats = {
            "checks": 0,
            "restarts": 0,
            "server_switches": 0,
            "start_time": datetime.now(UTC).isoformat(),
        }

    def in_grace_period(self) -> bool:
        elapsed = time.time() - self.last_event_time
        if elapsed < STARTUP_GRACE:
            logger.info(f"Grace period ({STARTUP_GRACE - elapsed:.0f}s left)")
            return True
        return False

    async def check_container(self) -> bool:
        container = await self.docker.get_container(CONTAINER_NAME)
        if not container:
            return False
        return container.get("State", "").lower() == "running"

    async def switch_server(self, reason: str) -> bool:
        logger.warning(f"Switching server — {reason}")
        if not await self.should_restart():
            return False
        current = self.server_mgr.current_server
        if current:
            self.tried_servers.add(self.server_mgr.endpoint_key(current))
        next_server = self.server_mgr.get_next_configured_server(self.tried_servers)
        if not next_server:
            logger.error("No untried fallback servers remain")
            # Retry the configured list on a later outage check; endpoints may recover.
            self.tried_servers.clear()
            return False
        if not await self.docker.probe_server(next_server, self.server_mgr.config_path, VPN_HEALTH_URL):
            self.tried_servers.add(self.server_mgr.endpoint_key(next_server))
            logger.warning("Skipping unavailable VPN server %s", next_server["host"])
            return await self.switch_server("Candidate failed preflight")
        if not await self.should_restart():
            return False
        self.tried_servers.add(self.server_mgr.endpoint_key(next_server))
        if self.server_mgr.update_config(next_server):
            self.stats["server_switches"] += 1
            success = await self.restart_vpn(f"Switching to {next_server['host']}")
            if success:
                self.last_event_time = time.time()
                self.consecutive_failures = 0
                logger.info("VPN restarted with new server %s; checking traffic on next cycle", next_server["host"])
            return success
        return False

    async def should_restart(self) -> bool:
        now = time.time()
        if now - self.last_restart_time < RESTART_COOLDOWN:
            remaining = RESTART_COOLDOWN - (now - self.last_restart_time)
            logger.info(f"Restart cooldown — {remaining:.0f}s left")
            return False
        if self.restart_count >= MAX_RESTART_ATTEMPTS:
            logger.warning(f"Max restarts ({MAX_RESTART_ATTEMPTS}) reached")
            return False
        return True

    async def restart_vpn(self, reason: str) -> bool:
        if not await self.should_restart():
            return False
        logger.warning(f"Restarting VPN — {reason}")
        self.stats["restarts"] += 1
        self.restart_count += 1
        self.last_restart_time = time.time()
        self.last_event_time = time.time()
        success = await self.docker.restart_container(CONTAINER_NAME)
        if success:
            logger.info(f"Waiting {STARTUP_GRACE}s for startup...")
            await asyncio.sleep(STARTUP_GRACE)
        return success

    async def run_check_cycle(self) -> bool:
        self.stats["checks"] += 1
        logger.info(f"--- Check #{self.stats['checks']} ---")

        # 1. Container running?
        if not await self.check_container():
            logger.warning("Container NOT running")
            self.consecutive_failures += 1
            if self.consecutive_failures >= CONSECUTIVE_FAILURES_REQUIRED:
                await self.restart_vpn("Container not running")
                self.consecutive_failures = 0
            return False

        logger.info("Container: running")

        # 2. Grace period
        if self.in_grace_period():
            return True

        # A listening port is not enough: verify an actual HTTPS request over VPN.
        proxy = await self.proxy_checker.check_all()
        traffic_ok = await self.proxy_checker.check_vpn_traffic() if proxy["http"] else False

        if traffic_ok:
            self.restart_count = 0
            self.consecutive_failures = 0
            self.tried_servers.clear()
            logger.info("VPN healthy (HTTPS request succeeded through proxy)")
            return True

        self.consecutive_failures += 1
        logger.warning("VPN traffic unavailable — failures: %s/%s", self.consecutive_failures, CONSECUTIVE_FAILURES_REQUIRED)
        if self.consecutive_failures < CONSECUTIVE_FAILURES_REQUIRED:
            return False

        self.consecutive_failures = 0
        switched = await self.switch_server("VPN traffic probe failed")
        if not switched:
            logger.error("Could not switch VPN server; check restart limits, Docker access, and server list")
        return False

    async def run(self):
        current = self.server_mgr.current_server
        server_label = current.get("sni", "unknown") if current else "none"
        logger.info("VPN Monitor v5 started")
        logger.info(f"Container: {CONTAINER_NAME}")
        logger.info(f"Server: {server_label}")
        logger.info(f"Interval: {CHECK_INTERVAL}s | Grace: {STARTUP_GRACE}s | "
                     f"Cooldown: {RESTART_COOLDOWN}s | Max restarts: {MAX_RESTART_ATTEMPTS}")

        self.last_event_time = time.time()

        while self.running:
            try:
                await self.run_check_cycle()
            except Exception as e:
                logger.error(f"Check error: {e}", exc_info=True)
            await asyncio.sleep(CHECK_INTERVAL)

    def stop(self):
        self.running = False
        logger.info("VPN Monitor stopping...")


def handle_signal(sig, frame):
    logger.info(f"Signal {sig}")
    monitor.stop()


async def main():
    global monitor
    monitor = VPMMonitor()
    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)
    logger.info("=" * 50)
    await monitor.run()


if __name__ == "__main__":
    asyncio.run(main())
