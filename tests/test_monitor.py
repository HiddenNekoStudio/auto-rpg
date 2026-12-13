"""Regression tests for the monitoring dashboard's Docker integration."""

from monitor import docker_proxy, server


def test_docker_proxy_accepts_only_hex_container_ids():
    assert docker_proxy.CONTAINER_ID.fullmatch("a" * 12)
    assert docker_proxy.CONTAINER_ID.fullmatch("f" * 64)
    assert not docker_proxy.CONTAINER_ID.fullmatch("short")
    assert not docker_proxy.CONTAINER_ID.fullmatch("../containers/json")
    assert not docker_proxy.CONTAINER_ID.fullmatch("A" * 12)


def test_dashboard_filters_compose_containers_and_reads_health(monkeypatch):
    container_id = "a" * 64

    def fake_docker_get(path):
        if path == "/containers/json?all=1":
            return [
                {
                    "Id": container_id,
                    "Names": ["/tg_autorpg_bot"],
                    "State": "running",
                    "Status": "Up 1 minute",
                    "Labels": {"com.docker.compose.project": "tg_autorpg"},
                },
                {
                    "Id": "b" * 64,
                    "Names": ["/unrelated"],
                    "State": "running",
                    "Status": "Up 1 minute",
                    "Labels": {"com.docker.compose.project": "other"},
                },
            ]
        if path == f"/containers/{container_id}/json":
            return {"State": {"Health": {"Status": "healthy"}}}
        raise AssertionError(path)

    monkeypatch.setattr(server, "_docker_get", fake_docker_get)

    assert server._query_docker_containers() == [
        {
            "name": "tg_autorpg_bot",
            "service": "",
            "image": "",
            "state": "running",
            "status": "Up 1 minute",
            "health": "healthy",
            "uptime_seconds": 0,
        }
    ]
