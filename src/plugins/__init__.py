"""
plugins/__init__.py — Plugins package

Plugin-friendly архитектура для расширения функциональности.
"""
from .base import GamePlugin, PluginContext, PluginMetadata, PluginState
from .monsters import MonsterEncountersPlugin
from .passive_skills import PassiveSkillsPlugin
from .registry import PluginRegistry, create_simple_plugin
from .shop import (
    build_shop_keyboard,
    default_shop_chests,
    get_shop_chests,
    register_shop_handlers,
    shop_t,
    show_shop_menu,
)
from .vip_shop import (
    build_vip_keyboard,
    default_vip_items,
    get_speed_multiplier,
    get_vip_items,
    get_xp_multiplier,
    has_active_protect,
    has_active_speed_boost,
    has_active_xp_boost,
    register_vip_handlers,
    show_vip_menu,
    vip_t,
)

__all__ = [
    "GamePlugin",
    # Monster encounters
    "MonsterEncountersPlugin",
    "PassiveSkillsPlugin",
    "PluginContext",
    "PluginMetadata",
    "PluginRegistry",
    "PluginState",
    "build_shop_keyboard",
    "build_vip_keyboard",
    "create_simple_plugin",
    "default_shop_chests",
    "default_vip_items",
    "get_shop_chests",
    "get_speed_multiplier",
    "get_vip_items",
    "get_xp_multiplier",
    "has_active_protect",
    "has_active_speed_boost",
    "has_active_xp_boost",
    # Gold shop
    "register_shop_handlers",
    # VIP shop
    "register_vip_handlers",
    "shop_t",
    "show_shop_menu",
    "show_vip_menu",
    "vip_t",
]