"""Atomic, auditable player balance updates for rewards and player trades."""
import json
import time

import sqlalchemy as sa

from db import database

BALANCE_FIELDS = frozenset({"gold", "tokens", "totalxp", "totalquests"})


async def change_balances(tx, uid: int, changes: dict[str, int]) -> None:
    """Apply integer deltas in a caller-owned transaction; reject unknown columns."""
    deltas = {key: int(value) for key, value in changes.items() if int(value)}
    if not deltas:
        return
    if not set(deltas).issubset(BALANCE_FIELDS):
        raise ValueError("Unsupported balance field")
    assignments = ", ".join(f"{field}={field}+:delta_{field}" for field in deltas)
    checks = " AND ".join(f"{field}+:delta_{field}>=0" for field, value in deltas.items() if value < 0)
    sql = f"UPDATE users SET {assignments} WHERE uid=:uid"
    if checks:
        sql += f" AND {checks}"
    sql += " RETURNING uid"
    params = {f"delta_{field}": value for field, value in deltas.items()}
    params["uid"] = uid
    row = await tx.fetch_one(sa.text(sql).params(**params))
    if not row:
        raise ValueError("Player not found or insufficient balance")


async def credit_player(uid: int, changes: dict[str, int], reason: str) -> None:
    async with database.get_query_executor(transactional=True) as tx:
        await change_balances(tx, uid, changes)
    from services.community_features import audit
    await audit(uid, uid, "balance_change", {"changes": changes, "reason": reason})


async def credit_player_once(uid: int, changes: dict[str, int], reason: str, reward_key: str) -> bool:
    """Record and apply a reward once, atomically, even across retries/restarts."""
    if not reward_key or len(reward_key) > 180:
        raise ValueError("Invalid reward key")
    async with database.get_query_executor(transactional=True) as tx:
        receipt = await tx.fetch_one(sa.text(
            "INSERT INTO reward_receipts (reward_key,player_uid,reason,payload,created_at) "
            "VALUES (:key,:uid,:reason,:payload,:now) ON CONFLICT (reward_key) DO NOTHING RETURNING reward_key"
        ).params(key=reward_key, uid=uid, reason=reason[:120],
                 payload=json.dumps(changes, ensure_ascii=False), now=int(time.time())))
        if not receipt:
            return False
        await change_balances(tx, uid, changes)
    from services.community_features import audit
    await audit(uid, uid, "balance_change", {"changes": changes, "reason": reason, "reward_key": reward_key})
    return True


async def claim_daily_tokens(uid: int, streak: int, day_start: int, now: int, amount: int) -> bool:
    """Atomically update the daily streak and grant its token reward once."""
    reward_key = f"daily:{uid}:{day_start}"
    async with database.get_query_executor(transactional=True) as tx:
        row = await tx.fetch_one(sa.text(
            "UPDATE users SET daily_streak=:streak,last_daily_claim=:now "
            "WHERE uid=:uid AND last_daily_claim<:day_start RETURNING uid"
        ).params(streak=streak, now=now, uid=uid, day_start=day_start))
        if not row:
            return False
        receipt = await tx.fetch_one(sa.text(
            "INSERT INTO reward_receipts (reward_key,player_uid,reason,payload,created_at) "
            "VALUES (:key,:uid,'daily_reward',:payload,:now) "
            "ON CONFLICT (reward_key) DO NOTHING RETURNING reward_key"
        ).params(key=reward_key, uid=uid, payload=json.dumps({"tokens": amount}), now=now))
        if not receipt:
            raise ValueError("Daily reward receipt already exists while claim timestamp was eligible")
        await change_balances(tx, uid, {"tokens": amount})
    from services.community_features import audit
    await audit(uid, uid, "daily_reward", {"streak": streak, "tokens": amount, "day_start": day_start})
    return True
