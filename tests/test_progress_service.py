"""
Unit-тесты ProgressService (src/services/progress_service.py).

Покрывают контракт повышения уровня:
- состояние: level += 1, currentxp = 0, nextxp = xp_for_level(level);
- предмет-награда генерируется и экипируется/продаётся;
- текст уведомления возвращается в RU/EN;
- секции актов/статов/заклинаний best-effort — сбой одной не роняет остальные.

Игрок — MagicMock: без ormar и БД (venv несовместим с ormar).
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import config as cfg
from services.progress_service import ProgressService


def make_player(level=1, currentxp=700):
    p = MagicMock()
    p.uid = 1001
    p.level = level
    p.currentxp = currentxp
    p.nextxp = 600
    p.totalxp = 0
    p.lang = "ru"
    p.name = "Tester"
    return p


@pytest.fixture
def progress_patches():
    patches = [
        patch("loot.get_item", AsyncMock(
            side_effect=lambda player: ({"rank": "Common"}, "weapon", False))),
        patch("game.autosell.sell_item", AsyncMock(return_value=12)),
        patch("bot.item_string", lambda item, lang: "[item]"),
        patch("bot.ctime", lambda xp, lang: "1h"),
        patch("game.acts.check_act_progress", AsyncMock(return_value=[])),
        patch("game.stats.grant_level_point", AsyncMock(return_value="strength")),
        patch("core.spellbook.learn_on_levelup", AsyncMock(return_value=None)),
    ]
    for p in patches:
        p.start()
    yield
    for p in patches:
        p.stop()


@pytest.mark.asyncio
async def test_progress_service_singleton():
    assert ProgressService() is ProgressService()


@pytest.mark.asyncio
async def test_levelup_state_contract(progress_patches):
    p = make_player(level=1, currentxp=700)
    await ProgressService().levelup(p)

    assert p.level == 2
    assert p.currentxp == 0
    assert p.nextxp == cfg.xp_for_level(2)


@pytest.mark.asyncio
async def test_levelup_message_ru(progress_patches):
    p = make_player()
    text = await ProgressService().levelup(p)

    assert "ПОВЫШЕНИЕ УРОВНЯ" in text
    assert "Tester" in text
    assert "[item]" in text
    assert "продан за 💰12" in text  # replaced=False → награда продана


@pytest.mark.asyncio
async def test_levelup_message_en(progress_patches):
    p = make_player()
    p.lang = "en"
    text = await ProgressService().levelup(p)

    assert "LEVEL UP!" in text
    assert "sold for 💰12" in text


@pytest.mark.asyncio
async def test_section_failure_does_not_block_levelup(progress_patches):
    """Сбой актов не должен ломать повышение: статы/заклинания и награда сработают."""
    p = make_player()

    async def boom(_player):
        raise RuntimeError("acts broken")

    patch("game.acts.check_act_progress", AsyncMock(side_effect=boom)).start()

    text = await ProgressService().levelup(p)

    assert p.level == 2
    assert "ПОВЫШЕНИЕ УРОВНЯ" in text
    assert "[item]" in text


@pytest.mark.asyncio
async def test_spell_section_appended(progress_patches):
    p = make_player()

    async def learn(player):
        return MagicMock(name="spell")

    patch("core.spellbook.learn_on_levelup", AsyncMock(side_effect=learn)).start()
    patch("core.spellbook.spell_name", lambda spell, lang: "Огненный шар").start()
    text = await ProgressService().levelup(p)
    assert "Новое заклинание" in text
