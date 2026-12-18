"""Season pass and crafting operations backed by atomic database transactions."""
import random
import time

import sqlalchemy as sa

from db import database

PASS_MAX_TIER = 10
PASS_SCORE_PER_TIER = 100


async def claim_season_pass(uid: int, tier: int) -> bool:
    if not 1 <= tier <= PASS_MAX_TIER:
        raise ValueError("Уровень пропуска должен быть от 1 до 10.")
    now = int(time.time())
    season_id = None
    async with database.get_query_executor(transactional=True) as tx:
        season = await tx.fetch_one(sa.text(
            "SELECT id FROM game_seasons WHERE status='active' AND starts_at<=:now AND ends_at>:now "
            "ORDER BY id DESC LIMIT 1 FOR UPDATE"
        ).params(now=now))
        if not season:
            raise ValueError("Сейчас нет активного сезона.")
        season_id = season["id"]
        score = await tx.fetch_val(sa.text(
            "SELECT score FROM season_scores WHERE season_id=:season AND player_uid=:uid FOR UPDATE"
        ).params(season=season_id, uid=uid))
        if int(score or 0) < tier * PASS_SCORE_PER_TIER:
            raise ValueError(f"Для уровня {tier} нужно {tier * PASS_SCORE_PER_TIER} очков сезона.")
        claimed = await tx.fetch_one(sa.text(
            "INSERT INTO season_pass_claims (season_id,player_uid,tier,claimed_at) "
            "VALUES (:season,:uid,:tier,:now) ON CONFLICT DO NOTHING RETURNING tier"
        ).params(season=season_id, uid=uid, tier=tier, now=now))
        if not claimed:
            return False
        from services.economy import change_balances
        await change_balances(tx, uid, {"gold": 100 * tier, "tokens": tier})
    from services.community_features import audit
    await audit(uid, uid, "season_pass_claimed", {"season_id": season_id, "tier": tier,
                                                    "gold": 100 * tier, "tokens": tier})
    return True


async def craft_gem(uid: int) -> tuple[str, int]:
    """Spend 25 shards and 500 gold to craft one random loose gem."""
    from game.gems import random_gem

    gem_id = random_gem()
    if not gem_id:
        raise ValueError("Сейчас не удалось подобрать камень для рецепта.")
    now = int(time.time())
    async with database.get_query_executor(transactional=True) as tx:
        material = await tx.fetch_one(sa.text(
            "UPDATE player_materials SET quantity=quantity-25 "
            "WHERE player_uid=:uid AND material_id='arcane_shard' AND quantity>=25 RETURNING quantity"
        ).params(uid=uid))
        if not material:
            raise ValueError("Нужно 25 осколков арканы. Их можно получить за победы над монстрами и боссами.")
        from services.economy import change_balances
        try:
            await change_balances(tx, uid, {"gold": -500})
        except ValueError:
            raise ValueError("Для крафта нужно 500 золота.")
        gem = await tx.fetch_one(sa.text(
            "INSERT INTO player_gems (player_uid,gem_id,equipped,acquired_at,slot,socket_idx) "
            "VALUES (:uid,:gem,FALSE,:now,'',-1) RETURNING id"
        ).params(uid=uid, gem=gem_id, now=now))
    from services.community_features import audit
    await audit(uid, uid, "craft_gem", {"gem_id": gem_id, "gem_row_id": gem["id"],
                                         "shards": 25, "gold": 500})
    return gem_id, gem["id"]


async def grant_material_once(uid: int, amount: int, reward_key: str, reason: str) -> bool:
    if amount <= 0 or not reward_key or len(reward_key) > 180:
        return False
    now = int(time.time())
    async with database.get_query_executor(transactional=True) as tx:
        receipt = await tx.fetch_one(sa.text(
            "INSERT INTO reward_receipts (reward_key,player_uid,reason,payload,created_at) "
            "VALUES (:key,:uid,:reason,:payload,:now) ON CONFLICT (reward_key) DO NOTHING RETURNING reward_key"
        ).params(key=reward_key, uid=uid, reason=reason[:120],
                 payload=f'{{"arcane_shard":{amount}}}', now=now))
        if not receipt:
            return False
        await tx.execute(sa.text(
            "INSERT INTO player_materials (player_uid,material_id,quantity) "
            "VALUES (:uid,'arcane_shard',:amount) ON CONFLICT (player_uid,material_id) DO UPDATE "
            "SET quantity=player_materials.quantity+EXCLUDED.quantity"
        ).params(uid=uid, amount=amount))
    from services.community_features import audit
    await audit(uid, uid, "material_gained", {"material": "arcane_shard", "amount": amount, "reason": reason})
    return True
