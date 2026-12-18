"""Atomic, auditable player balance updates for rewards and player trades."""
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
