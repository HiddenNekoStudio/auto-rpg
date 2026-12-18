"""services/progress_service.py — Сервис повышения уровня (ProgressService).

Единая точка входа для «игрок получил уровень»: смена состояния
(level/currentxp/nextxp), предмет-награда и опциональные секции
(акты, очки статов, заклинания) собраны в одном месте.

Контракт: метод ``levelup(player)`` мутирует модель игрока и возвращает
готовый текст уведомления; отправку делает вызывающая сторона
(loops._process_player_tick и handlers/user.cmd_start через send_to_players).

Заменяет старый модульный levelup() из loops.py: дублирование логики в
handlers/user.py (догонка idle XP с ручным инкрементом уровня) устраняется —
теперь единственный источник правды о повышении — этот сервис.
"""

import logging

import config as cfg
from db import Player


class ProgressService:
    """Синглтон-сервис повышения уровня."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    async def levelup(self, player: Player) -> str:
        """Повысить игрока на уровень и собрать текст уведомления.

        Контракт состояния (совпадает со старым loops.levelup):
        - ``player.level += 1``, ``currentxp = 0``, ``nextxp = xp_for_level(level)``;
        - генерируется предмет-награда, экипируется в слот или продаётся;
        - секции актов / очка статов / заклинаний добавляются best-effort —
          каждая в своём try/except, чтобы одна ошибка не роняла остальные.

        Args:
            player: Игрок, получивший уровень (currentxp >= nextxp).

        Returns:
            str: Текст уведомления для отправки игроку.
        """
        from bot import ctime, item_string
        from loot import get_item

        lang = player.lang or "ru"
        player.level    += 1
        player.currentxp = 0
        player.nextxp    = cfg.xp_for_level(player.level)

        item, slot, replaced = await get_item(player)

        sold = 0
        if not replaced:
            # Награда за уровень, не попавшая в слот, продаётся (сундуки за золото
            # не затрагиваем: get_item общий, продажа там дала бы петлю золота).
            from game.autosell import sell_item
            sold = await sell_item(player, item)

        if lang == "en":
            footer = (
                f"🎒 {slot} *stronger* — equipped!"
                if replaced else
                f"🎒 {slot} weaker — sold for 💰{sold}."
            )
        else:
            footer = (
                f"🎒 {slot} *сильнее* — экипирован!"
                if replaced else
                f"🎒 {slot} слабее — продан за 💰{sold}."
            )

        if lang == "en":
            text = (
                "*LEVEL UP!*\n\n"
                + player.name + " has reached level *" + str(player.level) + "*!\n"
                + "Next level in: *" + ctime(player.nextxp, lang) + "*\n\n"
                + "🎁 *Reward!*\n"
                + item_string(item, lang) + "\n"
                + "_" + footer + "_"
            )
        else:
            text = (
                "*ПОВЫШЕНИЕ УРОВНЯ!*\n\n"
                + player.name + " достиг *" + str(player.level) + "* уровня!\n"
                + "До следующего уровня: *" + ctime(player.nextxp, lang) + "*\n\n"
                + "🎁 *Награда!*\n"
                + item_string(item, lang) + "\n"
                + "_" + footer + "_"
            )

        try:
            from game.acts import act_name, check_act_progress
            for act in await check_act_progress(player):
                reward = f" (+{act.tokens} 🪙)" if act.tokens else ""
                label = "New act" if lang == "en" else "Новый акт"
                text += f"\n\n📜 *{label} {act.number}: {act_name(act, lang)}*{reward}"
        except Exception:
            logging.exception("acts check error uid=%s", player.uid)

        try:
            from game.stats import STAT_ICONS, grant_level_point
            stat = await grant_level_point(player)
            text += f"\n\n{STAT_ICONS[stat]} +1 {stat.upper()}"
            # Характеристики меняют максимумы HP/MP/DPS — сбрасываем кэши
            player.sync_max_hp_mp()
            from core.dps import invalidate_dps_cache
            invalidate_dps_cache(player.uid)
        except Exception:
            logging.exception("prime stats error uid=%s", player.uid)

        try:
            from core.spellbook import learn_on_levelup, spell_name
            spell = await learn_on_levelup(player)
            if spell:
                label = "New spell" if lang == "en" else "Новое заклинание"
                text += f"\n\n📕 *{label}: {spell_name(spell, lang)}*"
        except Exception:
            logging.exception("spellbook error uid=%s", player.uid)

        return text

