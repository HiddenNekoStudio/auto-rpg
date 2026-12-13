"""Тесты эксклюзивных активностей (game/activity.py).

Один герой — одна боевая активность. Проверяем атомарность заявки,
отказ при занятии и корректный отпуск. DB подменяется ин-мемори стором,
который реализует ту же условную семантику SQL, что в production.
"""
from unittest.mock import AsyncMock

import pytest

from game import activity as act_mod


class FakeUsersDB:
    """Мини-эмуляция таблицы users с точной семантикой наших UPDATE."""

    def __init__(self):
        self.users = {}  # uid -> активность (None == свободен)

    async def fetch_val(self, sql, params):
        if "SELECT activity FROM users" in sql:
            return self.users.get(params["uid"], None)
        if "SET activity = :a WHERE" in sql and "activity IS NULL OR" in sql:
            uid, want = params["uid"], params["a"]
            cur = self.users.get(uid, None)
            if cur is None or cur == "":
                self.users[uid] = want
                return 1
            return None
        raise AssertionError(f"unexpected SQL: {sql}")

    async def execute(self, sql, params):
        if "SET activity = '' WHERE uid = :uid AND activity = :a" in sql:
            uid, kind = params["uid"], params["a"]
            if self.users.get(uid) == kind:
                self.users[uid] = None
        else:
            raise AssertionError(f"unexpected SQL: {sql}")


def _fake_player(uid: int, **kw):
    class P:
        pass
    p = P()
    p.uid = uid
    p.activity = kw.get("activity", "")
    p.hunting_expires_at = kw.get("hunting_expires_at", 0)
    p.level = kw.get("level", 20)
    async def _update(*a, **k):
        return None
    p.update = _update
    return p


@pytest.mark.asyncio
async def test_claim_prevents_second_activity(monkeypatch):
    fake = FakeUsersDB()
    monkeypatch.setattr(act_mod, "database", fake)
    p = _fake_player(7001)
    assert await act_mod.claim_activity(p, act_mod.ACTIVITY_HUNT) is True
    assert await act_mod.get_activity_kind(7001) == act_mod.ACTIVITY_HUNT
    # Вторая заявка на другую активность — отказ
    assert await act_mod.claim_activity(p, act_mod.ACTIVITY_DUNGEON) is False
    # Повторная заявка на уже занятую — тоже отказ
    assert await act_mod.claim_activity(p, act_mod.ACTIVITY_HUNT) is False


@pytest.mark.asyncio
async def test_release_allows_new_claim(monkeypatch):
    fake = FakeUsersDB()
    monkeypatch.setattr(act_mod, "database", fake)
    p = _fake_player(7002)
    assert await act_mod.claim_activity(p, act_mod.ACTIVITY_ARENA) is True
    await act_mod.release_activity(p, act_mod.ACTIVITY_ARENA)
    assert await act_mod.get_activity_kind(7002) is None
    # После освобождения можно занять другую активность
    assert await act_mod.claim_activity(p, act_mod.ACTIVITY_HUNT) is True


@pytest.mark.asyncio
async def test_release_only_own_activity(monkeypatch):
    fake = FakeUsersDB()
    monkeypatch.setattr(act_mod, "database", fake)
    p = _fake_player(7003)
    await act_mod.claim_activity(p, act_mod.ACTIVITY_HUNT)
    # Отпускаем чужую (dungeon) — наша активность не должна пострадать
    await act_mod.release_activity(p, act_mod.ACTIVITY_DUNGEON)
    assert await act_mod.get_activity_kind(7003) == act_mod.ACTIVITY_HUNT


@pytest.mark.asyncio
async def test_reconcile_stale_activities_checks_every_activity_kind(monkeypatch):
    database = AsyncMock()
    monkeypatch.setattr(act_mod, "database", database)

    await act_mod.reconcile_stale_activities()

    queries = [call.args[0] for call in database.execute.await_args_list]
    assert len(queries) == 3
    assert any("arena_runs" in query for query in queries)
    assert any("dungeon_runs" in query for query in queries)
    assert any("hunting_expires_at" in query for query in queries)


@pytest.mark.asyncio
async def test_has_activity_helper():
    p = _fake_player(7004, activity="")
    assert act_mod.has_activity(p) is False
    p.activity = "hunt"
    assert act_mod.has_activity(p) is True
    p.activity = None
    assert act_mod.has_activity(p) is False


@pytest.mark.asyncio
async def test_start_hunt_claims_activity(monkeypatch):
    """start_hunt атомарно занимает hunt; повторный старт — busy."""
    fake = FakeUsersDB()
    monkeypatch.setattr(act_mod, "database", fake)
    p = _fake_player(7005)

    from game.hunting import start_hunt
    ok, mode = await start_hunt(p, "weak", 3600)
    assert ok and mode == "weak"
    # Заявка прошла — активность записана в стор
    assert fake.users[7005] == act_mod.ACTIVITY_HUNT

    p2 = _fake_player(7005)
    ok2, reason = await start_hunt(p2, "weak", 3600)
    # Уже на охоте (expires_at не обнулили в fake) — либо busy, либо already.
    # Для чистоты: считаем, что заявка должна быть отклонена как busy.
    assert ok2 is False and reason in ("busy", "already")
