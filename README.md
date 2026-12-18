# AutoRPG

**Idle RPG Telegram Bot** — a full port of Discord AutoRPG to Telegram. Register your hero, go online, and watch them level up, fight monsters, explore dungeons, and gear up automatically.

---

## Features

| Category | What's Inside |
|----------|---------------|
| **Idle Progression** | XP every 5 seconds while online. Offline players earn reduced idle XP. |
| **Combat** | Automatic monster encounters, boss fights, PvP duels, elemental damage (Fire / Ice / Lightning / Nature / Dark / Holy) |
| **Equipment** | 8 gear slots, procedurally generated items with rarities (Common → Unique), prefixes, suffixes, gem sockets, set bonuses |
| **Hunting** | Timed auto-battle sessions with 3 difficulty modes and death penalties |
| **Dungeons** | Multi-floor auto-combat through rooms with a final boss |
| **Arena** | Endless wave-based combat, mini-boss every 5th wave |
| **Bosses** | World map bosses, clan bosses (cooperative), server-wide raid boss |
| **Pets** | Companion system with leveling, evolution, and combat bonuses |
| **Passive Skills** | Equippable abilities — vampirism, thorns, regen, crit, dodge — with leveling |
| **Quests** | Global, location, daily, story, and periodic quest types |
| **Clans** | Create/join clans, applications, invites, donations, clan leveling |
| **Races & Classes** | Human, Dwarf, Elf with unique bonuses. Classes changeable at level 10+ |
| **Prestige** | Reset system with persistent bonuses |
| **Shops** | Gold shop (chests), VIP shop (boosts), Star shop (Telegram Stars) |
| **Achievements & Titles** | Unlockable achievements and equippable titles |
| **i18n** | Full Russian and English localization |
| **Plugin System** | Extensible architecture with event hooks and auto-registration |

---

## Quick Start

### Local Development

```bash
# 1. Install dependencies and enable the local lint hook
pip install -r requirements-dev.txt
pre-commit install

# 2. Configure environment
cp .env.example .env
nano .env  # set TELEGRAM_TOKEN and ADMIN_IDS

# 3. Run the bot
cd src
python bot.py
```

Alembic migrations run automatically on first startup.

### Docker (Production)

```bash
# 1. Configure
cp .env.example .env
nano .env  # set TELEGRAM_TOKEN

# 2. Create data directory
mkdir -p data

# 3. If VPN_ENABLED=1, start VPN and wait for its health check first
docker compose --profile vpn up -d --wait vpn

# 4. Build and start the application services
docker compose up -d --build

# 5. View logs
docker compose logs -f autorpg
```

**Services:**

| Service | Purpose |
|---------|---------|
| `vpn` | Optional Hysteria VPN client for Telegram API access in restricted networks |
| `postgres` | PostgreSQL 16 database |
| `autorpg` | The main bot application |
| `monitor` | Web dashboard on local port `127.0.0.1:8082` (use an SSH tunnel or reverse proxy for remote access) |
| `vpn_monitor` | Optional VPN health monitor with tested server failover |
| `compose_updater` | Pulls and applies the latest bot image through Docker Compose |

### Automatic deployment from GitHub

Every push to `master` runs the GitHub Actions workflow
`.github/workflows/publish-image.yml`. It builds and publishes both the bot
image (`ghcr.io/hiddennekostudio/auto-rpg:latest`) and the VPN monitor image
(`ghcr.io/hiddennekostudio/auto-rpg-vpn-monitor:latest`). The `compose_updater`
service checks for new images every `UPDATE_INTERVAL` seconds (default: `300`)
and applies them with `docker compose pull` and `docker compose up`. It updates
the bot, dashboard, Docker API proxy, and updater images; `vpn_monitor` is
updated when `VPN_ENABLED` is set. Compose creates replacements under the same
project, so `docker compose ps` and `docker compose logs` continue to track
them. PostgreSQL and Hysteria use upstream images and are not built from this
repository. Before the first push that includes this workflow, use
`docker compose up -d --build` to create local fallback images.

When migrating an existing server from Watchtower, sync the latest Compose
files once. If the old bot container is no longer listed by Compose, remove that
unmanaged replacement, then start the new updater:

```bash
docker rm -f tg_autorpg-autorpg-1 2>/dev/null || true
docker compose up -d --build --remove-orphans
```

This removes the old Watchtower container and starts `compose_updater`; later
image releases are applied automatically without another manual Compose run.

### VPN on/off

Set `VPN_ENABLED=1` in `.env` to enable the VPN client and automatic failover.
Compose activates the `vpn` profile through `COMPOSE_PROFILES`; the bot uses the
VPN proxy. Starting the `vpn` service also starts `vpn_monitor` automatically.
Start the VPN and wait until it is healthy before starting the rest:

```bash
docker compose --profile vpn up -d --wait vpn
docker compose up -d --build
```

To run the bot without VPN, clear `VPN_ENABLED` in `.env`, stop any VPN
containers left from the previous mode, and recreate the application services:

```bash
docker compose --profile vpn stop vpn vpn_monitor
docker compose up -d --build
```

With `VPN_ENABLED` empty, the VPN services are excluded and the bot connects to
Telegram directly. Its database, game services, and dashboard continue to run.

VPN endpoint addresses are kept in the local-only
`vpn_monitor/servers.local.json` file, which is excluded from Git. Keep this
file on the deployment host or transfer it through a private channel; do not
commit it. Compose mounts this file into `vpn_monitor` at runtime.

For a private GitHub Container Registry package, create a separate Docker
configuration for the updater on the server. It must contain an `auths` entry;
this avoids Docker Desktop credential helpers, which are not available inside
the updater container:

```bash
mkdir -p .watchtower
docker --config "$PWD/.watchtower" login ghcr.io
printf '\nDOCKER_AUTH_CONFIG_DIR=$PWD/.watchtower\n' >> .env
```

Use a GitHub personal access token with the `read:packages` scope as the password.
Restart the updater after logging in: `docker compose up -d --build --force-recreate compose_updater`.
The `.watchtower` directory contains credentials and is excluded from Git. To change the
polling period, set `UPDATE_INTERVAL` in `.env`, for example `60`.

---

## Configuration

All configuration is via environment variables (`.env` file).

### Required

| Variable | Description |
|----------|-------------|
| `TELEGRAM_TOKEN` | Bot token from [@BotFather](https://t.me/BotFather) |
| `ADMIN_IDS` | Comma-separated admin Telegram IDs (get yours via [@userinfobot](https://t.me/userinfobot)) |

### Database

| Variable | Default | Description |
|----------|---------|-------------|
| `DBTYPE` | `sqlite+aiosqlite` | Driver: `sqlite+aiosqlite` or `postgresql+asyncpg` |
| `DB_PATH` | `autorpg.db` | SQLite file path |
| `DBUSER` | `autorpg` | Database user |
| `DBPASS` | — | Database password; required for network databases |
| `DBHOST` | `localhost` | Database host |
| `DBPORT` | `5432` | Database port |
| `DBNAME` | `autorpg` | Database name |

### Community commands

| Command | Purpose |
|---------|---------|
| `/season` | Show the active or most recent seasonal ranking |
| `/clanseason` | Show the active season's clan ranking |
| `/clanmission` | Show the clan's shared mission and progress |
| `/trade <player_id> <gem_id> <gold>` | Offer an un-equipped gem for gold |
| `/trades` | Review and accept or decline incoming offers |
| `/market` | Browse gem listings; `/market sell <gem_id> <price>` or `/market buy <listing_id>` |
| `/market cancel <listing_id>` | Cancel your active market listing |
| `/market history` | Show your recent market activity |
| `/contracts` | Show weekly kill, boss, and XP contracts |
| `/inbox` | View queued rewards; claim with `/inbox <reward_id>` |
| `/pass` | View pass progress; claim a tier with `/pass claim <1–10>` |
| `/loadout` | Save, apply, list, or delete equipment presets |
| `/craft gem` | Spend 25 arcane shards and 500 gold to craft a random gem; `/craft materials` shows balance |
| `/clanachievements` | View clan kill and boss milestones |
| `/notify on\|off\|status` | Control game notifications |
| `/event` | Show active timed announcements |

Administrators can use `/admin_season`, `/admin_clanmission`,
`/admin_event_create`, `/admin_event_stop`, and `/audit`. The `/admin`
panel has a community section with command syntax. Seasons award tokens to the
top three players; completed clan missions credit the clan bank. Seasons
start automatically for seven days, award 5 tokens to each participant, and
give the top three additional prizes of 30, 20, and 10 tokens. Admins can end
a season early with `/admin_season end`; the next season starts immediately.
Clan top-three rewards are paid into clan banks. Market listings last seven days;
buyers pay the listed price plus a 2% gold fee. Weekly contract rewards are
queued in the inbox. Arcane shards come from monster wins, completed hunts,
dungeon rooms, bosses, and active reward events. A generated six-hour XP or gold event starts daily; admins
can end it with `/admin_event_stop`. Timed events can announce a message or double XP/gold
rewards with `/admin_event_create <hours> [xp|gold|message] <title> | <message>`.
World raid bosses already spawn on a configured interval; new spawns are
announced, and a pending reward run resumes safely after a bot restart.

### PostgreSQL backups

Create a compressed, checksummed backup with `scripts/backup_postgres.sh`.
Backups are stored under `backups/` (ignored by Git) and old files are removed
after 14 days by default. Override with `BACKUP_DIR` or
`BACKUP_RETENTION_DAYS`. Restore only after reviewing the target database:
`scripts/restore_postgres.sh --confirm path/to/autorpg-YYYYMMDDTHHMMSSZ.dump`.
Restore replaces database objects in the configured `autorpg` database. Run
the backup command daily from cron or a systemd timer and copy backups to a
separate machine for disaster recovery.
Install the daily cron entry with `scripts/install_backup_cron.sh` (defaults to
03:15 local time; configure `BACKUP_CRON_HOUR` and `BACKUP_CRON_MINUTE` before
running it). The job logs to `logs/backup.log`.

Background loops alert configured administrators after three consecutive
failures and send a recovery notice when the loop succeeds again. Community
retention runs daily: old market offers, audit records, claimed inbox rewards,
and reward receipts are pruned on separate 30–365 day windows. Daily, quest,
and world-raid rewards use transactional receipts to prevent duplicate payouts.

### Game Tuning

| Variable | Default | Description |
|----------|---------|-------------|
| `OFFLINE_TIMEOUT` | `3600` | Seconds before a player is considered offline |
| `GAME_INTERVAL` | `5` | Game tick interval in seconds |

### Optional

| Variable | Default | Description |
|----------|---------|-------------|
| `TELEGRAM_PROXY` | — | SOCKS5 proxy URL (`socks5://host:port`) |
| `VPN_ENABLED` | `1` in `.env.example` | Set to `1` to enable VPN and automatic failover; clear it for direct bot connections |
| `TELEGRAM_POLL_TIMEOUT` | `20` | Telegram long-poll duration in seconds |
| `USE_REDIS` | `false` | Enable Redis for PlayerState caching and fast idle XP |
| `REDIS_URL` | `redis://localhost:6379/0` | Redis connection URL |
| `HEALTH_PORT` | `8081` | Health check HTTP port |
| `API_TOKEN` | — | Bearer token for API authentication |

When using the monitor, set a long random `API_TOKEN`: Compose supplies it to
both the bot and the monitor proxy. The dashboard is intentionally bound to
`127.0.0.1:8082`; expose it remotely only through an authenticated reverse
proxy or an SSH tunnel.

---

## Commands

### Player

| Command | Description |
|---------|-------------|
| `/start` | Register and greet |
| `/profile` | Your profile and equipment |
| `/pull [N]` | Use N loot tokens (max 10) |
| `/setjob <Class>` | Change class (level 10+) |
| `/align` | Choose alignment (Good / Neutral / Evil) |
| `/quest` | Current quest |
| `/alert` | Toggle mentions on/off |
| `/info` | Bot information |
| `/help` | Command list |

### Admin

| Command | Description |
|---------|-------------|
| `/admin_event` | Trigger random event |
| `/admin_quest` | Start a quest |
| `/admin_endquest` | End current quest |
| `/admin_token <id> [N]` | Give tokens to a player |
| `/admin_drop <id>` | Drop an item |
| `/admin_stats` | Server statistics |

---

## Architecture

### Game Loop

The bot runs **8 concurrent game loops** in a single asyncio task, each ticking every `GAME_INTERVAL` seconds:

```
┌─────────────────────────────────────────────────────┐
│                    game tick (5s)                     │
├──────────────┬──────────────┬───────────────────────┤
│  main_loop   │  quest_loop  │     hunting_loop      │
│  XP /移动    │  daily/gen   │     auto-combat       │
├──────────────┼──────────────┼───────────────────────┤
│  pet_loop    │ dungeon_loop │     arena_loop        │
│  XP / cache  │  rooms       │     waves             │
├──────────────┼──────────────┼───────────────────────┤
│ clan_boss    │ raid_boss    │                       │
│ cooperative  │ server-wide  │                       │
└──────────────┴──────────────┴───────────────────────┘
```

### Data Flow

```
Telegram message
  → Rate limiter middleware (1s per user)
  → Activity tracker (updates lastlogin/online)
  → Handler (handlers/*.py)
    → Game logic (game/*.py, plugins/*.py)
      → DB update (atomic SQL to avoid race conditions)
      → Event bus publish (core/event_bus.py)
    → Response via bot.send_message()
```

### Plugin System

Plugins extend game logic without touching core code:

```python
from plugins.base import GamePlugin

class MyPlugin(GamePlugin):
    async def on_load(self): ...
    async def on_unload(self): ...
    async def on_game_tick(self, players): ...
    async def on_player_action(self, player, action): ...
```

Register via decorator, auto-loaded at startup. Active plugins: monsters, passive_skills, shop, vip_shop, stars_shop, clans, boss_passives.

---

## Tech Stack

| Layer | Technology |
|-------|------------|
| Language | Python 3.12+ |
| Telegram | python-telegram-bot v20+ (async) |
| ORM | ormar (async, on SQLAlchemy + databases) |
| Database | PostgreSQL (prod), SQLite (dev) |
| Migrations | Alembic |
| Caching | Optional Redis |
| HTTP | aiohttp (health/API server) |
| Proxy | httpx + socksio (SOCKS5) |
| Images | Pillow |
| Containerization | Docker + Docker Compose |
| VPN | Hysteria (UDP) |
| Testing | pytest (asyncio_mode=auto) |

---

## Project Structure

```
tg_autorpg/
├── src/
│   ├── bot.py              Entry point — init, handlers, run
│   ├── config.py           All configuration constants
│   ├── db.py               ORM models (Player, Boss, Clan, Quest, ...)
│   ├── loops.py            8 game loops (main, quest, hunting, pet, ...)
│   ├── loot.py             Item generation wrapper
│   ├── health.py           HTTP health/readiness + API server
│   ├── i18n.py             RU/EN translations (700+ strings)
│   │
│   ├── core/               Pure logic — no Telegram/DB deps
│   │   ├── loot.py         Item generation engine
│   │   ├── combat.py       Combat system (HP/MP/Defense, elements, fury)
│   │   ├── event_bus.py    Pub/sub event system
│   │   └── redis_cache.py  Optional Redis caching
│   │
│   ├── game/               Game logic modules
│   │   ├── bosses.py       Boss spawning and battle
│   │   ├── quests.py       Quest generation and completion
│   │   ├── hunting.py      Hunting tick processing
│   │   ├── dungeons.py     Dungeon room auto-combat
│   │   ├── arena.py        Arena wave processing
│   │   ├── raid_boss.py    World raid boss
│   │   ├── pets.py         Pet system
│   │   ├── gems.py         Gem socket system
│   │   └── skills/         Passive skill effects
│   │
│   ├── handlers/           Telegram command/callback handlers
│   │   ├── user.py         /start, /profile, main menu
│   │   ├── admin.py        Admin commands
│   │   ├── maps.py         World map display
│   │   ├── hunting.py      Hunting UI
│   │   ├── clans.py        Clan system UI
│   │   └── ...
│   │
│   ├── plugins/            Extensible plugin system
│   │   ├── base.py         GamePlugin ABC
│   │   ├── registry.py     Auto-registration
│   │   ├── shop.py         Gold shop
│   │   ├── vip_shop.py     Token/VIP shop
│   │   └── clans.py        Clan plugin
│   │
│   ├── data/               Static game data (JSON)
│   │   ├── monsters.json
│   │   ├── bosses.json
│   │   ├── dungeons.json
│   │   ├── locations.json
│   │   ├── pets.json
│   │   └── gems.json
│   │
│   └── ui/                 UI components (bars, icons, formatting)
│
├── tests/                  24 test files
├── monitor/                Web dashboard service
├── vpn_monitor/            VPN health monitor
├── alembic/                Database migrations
├── docker/                 Docker support files
├── Dockerfile
├── docker-compose.yml
└── requirements.txt
```

---

## Testing

```bash
pytest tests/
```

Tests use `pytest` with `asyncio_mode = auto` — no manual event loop setup needed.

---

## License

MIT
