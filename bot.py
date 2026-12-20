import asyncio
import io
import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Final
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp
import discord
from discord import app_commands, ui
from discord.ext import commands, tasks
from dotenv import load_dotenv

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
except ImportError:
    Image = None

PIL_AVAILABLE: Final[bool] = Image is not None

PANEL_CREATOR_ROLE_ID: Final[int] = 1575576736672784505
OVERSIGHT_ROLE_ID: Final[int] = 1575576736672784505
DEFAULT_WARN_CHANNEL_ID: Final[int] = 1564714119343374346
DEFAULT_BAN_CHANNEL_ID: Final[int] = 1564714176239108096
DEFAULT_MAFIE_CHANNEL_ID: Final[int] = 1564692092486164680
DEFAULT_LEADERBOARD_CHANNEL_ID: Final[int] = 1580607374769528945
THIRD_WARN_LIMIT: Final[int] = 3
SETTINGS_FILE: Final[str] = "settings.json"
STATE_FILE: Final[str] = "state.json"
ANNOUNCEMENT_COLORS: Final[dict[str, int]] = {
    "green": 0x16A34A,
    "red": 0xDC2626,
    "blue": 0x2563EB,
    "gold": 0xF59E0B,
}
SHIFT_COLOR: Final[int] = 0x9F1D2A
SHIFT_MAX_SECONDS: Final[int] = 12 * 3600
SHIFT_OFF_COOLDOWN_SECONDS: Final[int] = 12 * 3600
WELCOME_CARD_SIZE: Final[tuple[int, int]] = (1000, 340)
WELCOME_DEFAULTS: Final[dict[str, Any]] = {
    "enabled": False,
    "channel_id": None,
    "title": "Vítej v {server}!",
    "message": "Ahoj {user}! Jsi člen č. {count}. Připojil ses {date}.",
    "card_text": "VÍTEJ",
    "card_subtext": "Člen č. {count}",
    "card_color": "#9F1D2A",
    "background_url": "",
}
POLL_EMOJIS: Final[tuple[str, ...]] = ("1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟")

log = logging.getLogger("cosanostra")


@dataclass(frozen=True)
class FormFieldSpec:
    label: str
    placeholder: str
    style: discord.TextStyle = discord.TextStyle.short
    required: bool = True
    max_length: int = 500


@dataclass(frozen=True)
class DivisionSpec:
    key: str
    name: str
    short_label: str
    emoji: str
    role_summary: str
    focus_points: str
    button_style: discord.ButtonStyle
    channel_prefix: str
    support_role_id: int
    member_role_id: int
    fields: tuple[FormFieldSpec, ...]


@dataclass(frozen=True)
class MafiaConfig:
    token: str
    guild_id: int
    ticket_category_id: int
    support_role_a_id: int
    support_role_b_id: int
    support_role_c_id: int
    member_role_a_id: int
    member_role_b_id: int
    member_role_c_id: int
    log_channel_id: int | None
    warn_channel_id: int = DEFAULT_WARN_CHANNEL_ID
    ban_channel_id: int = DEFAULT_BAN_CHANNEL_ID
    mafie_channel_id: int = DEFAULT_MAFIE_CHANNEL_ID
    leaderboard_channel_id: int = DEFAULT_LEADERBOARD_CHANNEL_ID
    promotion_channel_id: int | None = None
    auto_ban_on_third_warn: bool = False
    panel_thumbnail_url: str | None = None
    panel_banner_url: str | None = None
    punishments_file: str = "punishments.json"
    syndicate_title: str = "COSA NOSTRA • NÁBOROVÝ PANEL"
    panel_color: int = 0x0B0C0E
    footer_text: str = "Cosa Nostra • Divizní nábor a správa"


def load_config() -> MafiaConfig:
    load_dotenv()
    token = os.getenv("DISCORD_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Missing DISCORD_TOKEN environment variable.")

    guild_id = _parse_int_env("GUILD_ID")
    ticket_category_id = _parse_int_env("TICKET_CATEGORY_ID")
    support_role_a_id = _parse_int_env("SUPPORT_ROLE_A_ID")
    support_role_b_id = _parse_int_env("SUPPORT_ROLE_B_ID")
    support_role_c_id = _parse_int_env("SUPPORT_ROLE_C_ID")
    member_role_a_id = _parse_int_env("MEMBER_ROLE_A_ID")
    member_role_b_id = _parse_int_env("MEMBER_ROLE_B_ID")
    member_role_c_id = _parse_int_env("MEMBER_ROLE_C_ID")

    log_channel_raw = os.getenv("LOG_CHANNEL_ID", "").strip()
    log_channel_id = int(log_channel_raw) if log_channel_raw.isdigit() else None

    warn_channel_raw = os.getenv("WARN_CHANNEL_ID", str(DEFAULT_WARN_CHANNEL_ID)).strip()
    warn_channel_id = int(warn_channel_raw) if warn_channel_raw.isdigit() else DEFAULT_WARN_CHANNEL_ID

    ban_channel_raw = os.getenv("BAN_CHANNEL_ID", str(DEFAULT_BAN_CHANNEL_ID)).strip()
    ban_channel_id = int(ban_channel_raw) if ban_channel_raw.isdigit() else DEFAULT_BAN_CHANNEL_ID

    mafie_channel_raw = os.getenv("MAFIE_CHANNEL_ID", str(DEFAULT_MAFIE_CHANNEL_ID)).strip()
    mafie_channel_id = int(mafie_channel_raw) if mafie_channel_raw.isdigit() else DEFAULT_MAFIE_CHANNEL_ID

    leaderboard_channel_raw = os.getenv("LEADERBOARD_CHANNEL_ID", str(DEFAULT_LEADERBOARD_CHANNEL_ID)).strip()
    leaderboard_channel_id = (
        int(leaderboard_channel_raw) if leaderboard_channel_raw.isdigit() else DEFAULT_LEADERBOARD_CHANNEL_ID
    )

    promotion_channel_raw = os.getenv("PROMOTION_CHANNEL_ID", "").strip()
    promotion_channel_id = int(promotion_channel_raw) if promotion_channel_raw.isdigit() else None

    auto_ban_raw = os.getenv("AUTO_BAN_ON_THIRD_WARN", "false").strip().lower()
    auto_ban_on_third_warn = auto_ban_raw in {"1", "true", "yes", "on"}

    panel_thumbnail_url = _parse_optional_url("PANEL_THUMBNAIL_URL")
    panel_banner_url = _parse_optional_url("PANEL_BANNER_URL")
    punishments_file = os.getenv("PUNISHMENTS_FILE", "punishments.json").strip() or "punishments.json"

    return MafiaConfig(
        token=token,
        guild_id=guild_id,
        ticket_category_id=ticket_category_id,
        support_role_a_id=support_role_a_id,
        support_role_b_id=support_role_b_id,
        support_role_c_id=support_role_c_id,
        member_role_a_id=member_role_a_id,
        member_role_b_id=member_role_b_id,
        member_role_c_id=member_role_c_id,
        log_channel_id=log_channel_id,
        warn_channel_id=warn_channel_id,
        ban_channel_id=ban_channel_id,
        mafie_channel_id=mafie_channel_id,
        leaderboard_channel_id=leaderboard_channel_id,
        promotion_channel_id=promotion_channel_id,
        auto_ban_on_third_warn=auto_ban_on_third_warn,
        panel_thumbnail_url=panel_thumbnail_url,
        panel_banner_url=panel_banner_url,
        punishments_file=punishments_file,
    )


def _parse_int_env(name: str) -> int:
    raw = os.getenv(name, "").strip()
    if not raw or not raw.isdigit():
        raise RuntimeError(f"Invalid or missing integer environment variable: {name}")
    return int(raw)


def _parse_optional_url(name: str) -> str | None:
    raw = os.getenv(name, "").strip()
    if raw.startswith(("https://", "http://")):
        return raw
    return None


class PunishmentStore:
    def __init__(self, path: str) -> None:
        self.path = Path(path)

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"next_id": 1, "records": []}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or "records" not in data:
                return {"next_id": 1, "records": []}
            return data
        except (OSError, json.JSONDecodeError):
            return {"next_id": 1, "records": []}

    def _write(self, data: dict[str, Any]) -> None:
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def add_record(
        self,
        record_type: str,
        target_id: int,
        target_name: str,
        moderator_id: int,
        moderator_name: str,
        reason: str,
        duration: str | None = None,
    ) -> dict[str, Any]:
        data = self._read()
        case_id = int(data.get("next_id", 1))
        record = {
            "id": case_id,
            "type": record_type,
            "target_id": target_id,
            "target_name": target_name,
            "moderator_id": moderator_id,
            "moderator_name": moderator_name,
            "reason": reason,
            "duration": duration,
            "created_at": datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M UTC"),
        }
        data["next_id"] = case_id + 1
        data["records"].append(record)
        self._write(data)
        return record

    def get_user_records(self, target_id: int) -> list[dict[str, Any]]:
        data = self._read()
        return [rec for rec in data.get("records", []) if rec.get("target_id") == target_id]

    def delete_record(self, case_id: int) -> dict[str, Any] | None:
        data = self._read()
        records: list[dict[str, Any]] = data.get("records", [])
        for idx, rec in enumerate(records):
            if rec.get("id") == case_id:
                removed = records.pop(idx)
                self._write(data)
                return removed
        return None


class SettingsStore:
    def __init__(self, path: str) -> None:
        self.path = Path(path)

    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def get_autorole_id(self) -> int | None:
        value = self._read().get("autorole_id")
        return value if isinstance(value, int) else None

    def _write(self, data: dict[str, Any]) -> None:
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def set_autorole_id(self, role_id: int | None) -> None:
        data = self._read()
        data["autorole_id"] = role_id
        self._write(data)

    def get_polls(self) -> list[dict[str, Any]]:
        polls = self._read().get("polls")
        return polls if isinstance(polls, list) else []

    def add_poll(self, poll: dict[str, Any]) -> None:
        data = self._read()
        polls = data.get("polls")
        if not isinstance(polls, list):
            polls = []
        polls.append(poll)
        data["polls"] = polls
        self._write(data)

    def remove_poll(self, message_id: int) -> None:
        data = self._read()
        polls = data.get("polls")
        if not isinstance(polls, list):
            return
        data["polls"] = [poll for poll in polls if poll.get("message_id") != message_id]
        self._write(data)

    def get_shift_members(self) -> dict[str, int]:
        members = self._read().get("shift_members")
        if not isinstance(members, dict):
            return {}
        return {str(user_id): int(started) for user_id, started in members.items() if isinstance(started, int)}

    def set_shift_members(self, members: dict[str, int]) -> None:
        data = self._read()
        data["shift_members"] = members
        self._write(data)

    def set_shift_history(self, history: list[dict[str, int]]) -> None:
        data = self._read()
        data["shift_history"] = history
        self._write(data)

    def get_shift_history(self) -> list[dict[str, int]]:
        history = self._read().get("shift_history")
        if not isinstance(history, list):
            return []
        return [
            entry
            for entry in history
            if isinstance(entry, dict) and all(isinstance(entry.get(key), int) for key in ("user_id", "start", "end"))
        ]

    def add_shift_history(self, user_id: int, start: int, end: int) -> None:
        history = self.get_shift_history()
        history.append({"user_id": user_id, "start": start, "end": end})
        data = self._read()
        data["shift_history"] = history
        self._write(data)

    def get_mafie_active(self) -> bool:
        value = self._read().get("mafie_active")
        return value if isinstance(value, bool) else True

    def set_mafie_active(self, active: bool) -> None:
        data = self._read()
        data["mafie_active"] = active
        self._write(data)

    def get_mafie_off_at(self) -> int | None:
        value = self._read().get("mafie_off_at")
        return value if isinstance(value, int) else None

    def set_mafie_off_at(self, timestamp: int | None) -> None:
        data = self._read()
        data["mafie_off_at"] = timestamp
        self._write(data)

    def get_leaderboard_state(self) -> dict[str, Any]:
        state = self._read().get("leaderboard")
        return state if isinstance(state, dict) else {}

    def set_leaderboard_state(self, date_key: str, message_id: int) -> None:
        data = self._read()
        data["leaderboard"] = {"date": date_key, "message_id": message_id}
        self._write(data)

    def get_welcome(self) -> dict[str, Any]:
        stored = self._read().get("welcome")
        welcome = dict(WELCOME_DEFAULTS)
        if isinstance(stored, dict):
            welcome.update({key: stored[key] for key in WELCOME_DEFAULTS if key in stored})
        return welcome

    def set_welcome(self, welcome: dict[str, Any]) -> None:
        data = self._read()
        data["welcome"] = welcome
        self._write(data)


def build_divisions(config: MafiaConfig) -> tuple[DivisionSpec, ...]:
    return (
        DivisionSpec(
            key="skupina_a",
            name="Skupina A — Únosy",
            short_label="Skupina A • Únosy",
            emoji="🪢",
            role_summary="zajišťování cílů, sledování, únosy a výslechy",
            focus_points="taktika, diskrétnost, koordinace akce",
            button_style=discord.ButtonStyle.primary,
            channel_prefix="cn-a",
            support_role_id=config.support_role_a_id,
            member_role_id=config.member_role_a_id,
            fields=(
                FormFieldSpec(
                    label="Herní jméno",
                    placeholder="Zadej své herní jméno...",
                    max_length=100,
                ),
                FormFieldSpec(
                    label="Zkušenosti s únosy",
                    placeholder="Popiš své zkušenosti s přípravou, sledováním a únosy...",
                    style=discord.TextStyle.paragraph,
                    max_length=900,
                ),
                FormFieldSpec(
                    label="Přínos pro Skupinu A",
                    placeholder="Proč chceš do Skupiny A a co umíš nabídnout...",
                    style=discord.TextStyle.paragraph,
                    max_length=900,
                ),
            ),
        ),
        DivisionSpec(
            key="skupina_b",
            name="Skupina B — Special Forces",
            short_label="Skupina B • Special Forces",
            emoji="🎯",
            role_summary="střelba, ozbrojené zásahy, krytí a bojové akce",
            focus_points="přesnost, disciplína, týmová střelba",
            button_style=discord.ButtonStyle.danger,
            channel_prefix="cn-b",
            support_role_id=config.support_role_b_id,
            member_role_id=config.member_role_b_id,
            fields=(
                FormFieldSpec(
                    label="Herní jméno",
                    placeholder="Zadej své herní jméno...",
                    max_length=100,
                ),
                FormFieldSpec(
                    label="Zkušenosti se střelbou",
                    placeholder="Popiš práci se zbraněmi, krytí a bojové situace...",
                    style=discord.TextStyle.paragraph,
                    max_length=900,
                ),
                FormFieldSpec(
                    label="Přínos pro Skupinu B",
                    placeholder="Proč chceš do Special Forces a jak pracuješ pod tlakem...",
                    style=discord.TextStyle.paragraph,
                    max_length=900,
                ),
            ),
        ),
        DivisionSpec(
            key="skupina_c",
            name="Skupina C — Trasy a auta",
            short_label="Skupina C • Trasy a auta",
            emoji="🚘",
            role_summary="řízení vozidel, správa tras, přesuny a logistika",
            focus_points="řízení, znalost tras, údržba vozidel",
            button_style=discord.ButtonStyle.success,
            channel_prefix="cn-c",
            support_role_id=config.support_role_c_id,
            member_role_id=config.member_role_c_id,
            fields=(
                FormFieldSpec(
                    label="Herní jméno",
                    placeholder="Zadej své herní jméno...",
                    max_length=100,
                ),
                FormFieldSpec(
                    label="Řidičské dovednosti a trasy",
                    placeholder="Popiš své řízení, znalost mapy a plánování tras...",
                    style=discord.TextStyle.paragraph,
                    max_length=900,
                ),
                FormFieldSpec(
                    label="Správa tras a péče o auta",
                    placeholder="Jak se staráš o trasy, přesuny a stav vozidel...",
                    style=discord.TextStyle.paragraph,
                    max_length=900,
                ),
            ),
        ),
    )


def _sanitize_channel_name(prefix: str, username: str, user_id: int) -> str:
    cleaned = "".join(ch if ch.isalnum() else "-" for ch in username.lower()).strip("-")
    cleaned = cleaned[:14] or "hrac"
    return f"{prefix}-{cleaned}-{str(user_id)[-4:]}"[:95]


def _format_code_block(value: str) -> str:
    escaped = value.replace("```", "`\u200b``")
    return f"```{escaped}```"


async def _build_transcript(channel: discord.TextChannel) -> bytes:
    lines: list[str] = []
    async for message in channel.history(limit=500, oldest_first=True):
        timestamp = message.created_at.strftime("%Y-%m-%d %H:%M:%S UTC")
        author = f"{message.author} ({message.author.id})"
        content = message.content or ""
        attachments = ", ".join(att.url for att in message.attachments)
        line = f"[{timestamp}] {author}: {content}"
        if attachments:
            line = f"{line} [Attachments: {attachments}]"
        lines.append(line)
    return ("\n".join(lines) + "\n").encode("utf-8")


def _chunk_lines(lines: list[str], limit: int = 1000) -> list[str]:
    chunks: list[str] = []
    current = ""
    for line in lines:
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit and current:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def _format_duration(seconds: int) -> str:
    hours, remainder = divmod(max(seconds, 0), 3600)
    minutes = remainder // 60
    return f"{hours} h {minutes} min" if hours else f"{minutes} min"


def _window_stats(intervals: list[tuple[int, int]], window_start: int) -> tuple[int, int]:
    seconds = 0
    count = 0
    for start, end in intervals:
        if end <= window_start:
            continue
        seconds += end - max(start, window_start)
        count += 1
    return seconds, count


def _shift_intervals(
    history: list[dict[str, int]],
    members: dict[str, int],
    user_id: int,
    now: int,
) -> list[tuple[int, int]]:
    intervals = [(entry["start"], entry["end"]) for entry in history if entry["user_id"] == user_id]
    started = members.get(str(user_id))
    if started is not None:
        intervals.append((int(started), now))
    return intervals


def _plural_shifts(count: int) -> str:
    if count == 1:
        return "směna"
    if 2 <= count <= 4:
        return "směny"
    return "směn"


LEADERBOARD_ROW_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"^\*\*\d+\.\*\*\s*(?:🟢\s*)?<@(\d+)>\s*—\s*\*\*(?:(\d+) h )?(\d+) min\*\*\s*\((\d+) smě"
)
LEADERBOARD_DATE_TITLE_PATTERN: Final[re.Pattern[str]] = re.compile(r"^🏆 Žebříček směn • (\d{2})\.(\d{2})\.(\d{4})$")
LEADERBOARD_TOTAL_TITLE: Final[str] = "🏆 Žebříček směn • Celkem"


def _parse_leaderboard_rows(embed: discord.Embed) -> dict[int, tuple[int, int]]:
    rows: dict[int, tuple[int, int]] = {}
    description = embed.description or ""
    for line in description.splitlines():
        match = LEADERBOARD_ROW_PATTERN.match(line.strip())
        if match is None:
            continue
        seconds = int(match.group(2) or 0) * 3600 + int(match.group(3)) * 60
        rows[int(match.group(1))] = (seconds, int(match.group(4)))
    return rows


def _prague_tz() -> timezone | ZoneInfo:
    try:
        return ZoneInfo("Europe/Prague")
    except ZoneInfoNotFoundError:
        return timezone(timedelta(hours=1))


def _fill_welcome(template: str, member: discord.Member, plain: bool = False) -> str:
    joined = member.joined_at or datetime.now(timezone.utc)
    values = {
        "{user}": member.display_name if plain else member.mention,
        "{name}": member.display_name,
        "{server}": member.guild.name,
        "{count}": str(member.guild.member_count or 0),
        "{date}": joined.strftime("%d.%m.%Y") if plain else f"<t:{int(joined.timestamp())}:D>",
    }
    result = template
    for key, value in values.items():
        result = result.replace(key, value)
    return result


def _parse_hex_color(value: str) -> tuple[int, int, int]:
    cleaned = value.strip().lstrip("#")
    if len(cleaned) != 6:
        return (159, 29, 42)
    try:
        return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
    except ValueError:
        return (159, 29, 42)


def _load_font(size: int) -> Any:
    candidates = [
        "font.ttf",
        "DejaVuSans-Bold.ttf",
        "arialbd.ttf",
        "segoeuib.ttf",
        "Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ]
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


async def _download_bytes(url: str, limit: int = 8_000_000) -> bytes | None:
    if not url.startswith(("https://", "http://")):
        return None
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url) as response:
                if response.status != 200:
                    return None
                data = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    data.extend(chunk)
                    if len(data) > limit:
                        return None
                return bytes(data)
    except (aiohttp.ClientError, asyncio.TimeoutError) as error:
        log.warning("Stažení obrázku %s selhalo: %s", url, error)
        return None


def _build_welcome_card(
    avatar_bytes: bytes,
    background_bytes: bytes | None,
    name: str,
    label: str,
    subtext: str,
    accent_hex: str,
) -> bytes:
    width, height = WELCOME_CARD_SIZE
    accent = _parse_hex_color(accent_hex)

    base = Image.new("RGB", (width, height), (16, 17, 20))
    if background_bytes:
        try:
            background = Image.open(io.BytesIO(background_bytes)).convert("RGB")
            base = ImageOps.fit(background, (width, height)).filter(ImageFilter.GaussianBlur(2))
        except (OSError, ValueError) as error:
            log.warning("Pozadí uvítací karty se nepodařilo načíst: %s", error)
    base = Image.blend(base, Image.new("RGB", (width, height), (0, 0, 0)), 0.55)

    card = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, width - 1, height - 1), radius=44, fill=255)
    card.paste(base.convert("RGBA"), (0, 0), mask)

    draw = ImageDraw.Draw(card)
    draw.rounded_rectangle((3, 3, width - 4, height - 4), radius=42, outline=(255, 255, 255, 255), width=6)

    avatar_size = 220
    avatar_x = 70
    avatar_y = (height - avatar_size) // 2
    draw.ellipse(
        (avatar_x - 8, avatar_y - 8, avatar_x + avatar_size + 8, avatar_y + avatar_size + 8),
        fill=accent + (255,),
    )
    try:
        avatar = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
        avatar = avatar.resize((avatar_size, avatar_size), Image.Resampling.LANCZOS)
        avatar_mask = Image.new("L", (avatar_size, avatar_size), 0)
        ImageDraw.Draw(avatar_mask).ellipse((0, 0, avatar_size - 1, avatar_size - 1), fill=255)
        card.paste(avatar, (avatar_x, avatar_y), avatar_mask)
    except (OSError, ValueError) as error:
        log.warning("Avatar pro uvítací kartu se nepodařilo načíst: %s", error)

    text_x = avatar_x + avatar_size + 60
    max_width = width - text_x - 50

    label_font = _load_font(36)
    label_text = label.upper()
    draw.text((text_x, 62), label_text, font=label_font, fill=(255, 255, 255, 255))
    label_width = int(draw.textlength(label_text, font=label_font))
    draw.rectangle((text_x, 112, text_x + label_width, 116), fill=accent + (255,))

    name_size = 76
    name_font = _load_font(name_size)
    while name_size > 30 and draw.textlength(name, font=name_font) > max_width:
        name_size -= 4
        name_font = _load_font(name_size)
    display = name
    while len(display) > 1 and draw.textlength(display, font=name_font) > max_width:
        display = display[:-1]
    if display != name:
        display = display.rstrip() + "…"
    draw.text((text_x, 130), display, font=name_font, fill=(255, 255, 255, 255))

    draw.text((text_x, 240), subtext, font=_load_font(36), fill=(210, 210, 210, 255))

    output = io.BytesIO()
    card.save(output, format="PNG")
    return output.getvalue()


def _can_create_panel(member: discord.Member) -> bool:
    if member.guild_permissions.administrator:
        return True
    return any(role.id == PANEL_CREATOR_ROLE_ID for role in member.roles)


def _can_moderate(member: discord.Member, config: MafiaConfig) -> bool:
    if (
        member.guild_permissions.administrator
        or member.guild_permissions.moderate_members
        or member.guild_permissions.ban_members
    ):
        return True
    staff_roles = {
        OVERSIGHT_ROLE_ID,
        config.support_role_a_id,
        config.support_role_b_id,
        config.support_role_c_id,
    }
    return any(role.id in staff_roles for role in member.roles)


def _can_manage_division(member: discord.Member, support_role_id: int | None) -> bool:
    if member.guild_permissions.administrator or member.guild_permissions.manage_channels:
        return True
    if any(role.id == OVERSIGHT_ROLE_ID for role in member.roles):
        return True
    if support_role_id is None:
        return False
    return any(role.id == support_role_id for role in member.roles)


def _parse_topic_meta(channel: discord.TextChannel) -> tuple[int | None, int | None, int | None]:
    applicant_id: int | None = None
    support_role_id: int | None = None
    member_role_id: int | None = None
    if not channel.topic:
        return applicant_id, support_role_id, member_role_id
    for part in channel.topic.split("|"):
        if part.startswith("applicant:") and part.removeprefix("applicant:").isdigit():
            applicant_id = int(part.removeprefix("applicant:"))
        elif part.startswith("role:") and part.removeprefix("role:").isdigit():
            support_role_id = int(part.removeprefix("role:"))
        elif part.startswith("member_role:") and part.removeprefix("member_role:").isdigit():
            member_role_id = int(part.removeprefix("member_role:"))
    return applicant_id, support_role_id, member_role_id


async def _get_or_fetch_member(guild: discord.Guild, user_id: int | None) -> discord.Member | None:
    if user_id is None:
        return None
    member = guild.get_member(user_id)
    if member is not None:
        return member
    try:
        return await guild.fetch_member(user_id)
    except discord.NotFound:
        return None


class ApplicationModal(ui.Modal):
    def __init__(self, division: DivisionSpec, config: MafiaConfig) -> None:
        super().__init__(title=f"{division.emoji} {division.short_label}"[:45])
        self.division = division
        self.config = config
        self._inputs: list[ui.TextInput] = []

        for field_spec in division.fields[:5]:
            text_input = ui.TextInput(
                label=field_spec.label[:45],
                placeholder=field_spec.placeholder[:100],
                style=field_spec.style,
                required=field_spec.required,
                max_length=field_spec.max_length,
            )
            self._inputs.append(text_input)
            self.add_item(text_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Přihlášku lze odeslat pouze na serveru.", ephemeral=True)
            return

        category = guild.get_channel(self.config.ticket_category_id)
        if not isinstance(category, discord.CategoryChannel):
            await interaction.response.send_message("Kategorie pro tickety není správně nastavena.", ephemeral=True)
            return

        topic = (
            f"applicant:{interaction.user.id}|"
            f"role:{self.division.support_role_id}|"
            f"member_role:{self.division.member_role_id}"
        )
        existing_channel = discord.utils.get(category.text_channels, topic=topic)
        if existing_channel is not None:
            await interaction.response.send_message(
                f"Pro tuto skupinu už máš otevřený ticket: {existing_channel.mention}",
                ephemeral=True,
            )
            return

        support_role = guild.get_role(self.division.support_role_id)
        oversight_role = guild.get_role(OVERSIGHT_ROLE_ID)
        overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            ),
            guild.me: discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                manage_channels=True,
                manage_messages=True,
                read_message_history=True,
                attach_files=True,
            ),
        }
        if support_role is not None:
            overwrites[support_role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            )
        if oversight_role is not None:
            overwrites[oversight_role] = discord.PermissionOverwrite(
                view_channel=True,
                send_messages=True,
                read_message_history=True,
                attach_files=True,
                embed_links=True,
            )

        channel_name = _sanitize_channel_name(
            self.division.channel_prefix,
            interaction.user.name,
            interaction.user.id,
        )
        ticket_channel = await guild.create_text_channel(
            name=channel_name,
            category=category,
            topic=topic,
            overwrites=overwrites,
            reason=f"Cosa Nostra ticket by {interaction.user} ({interaction.user.id})",
        )

        embed = discord.Embed(
            title=f"{self.division.emoji} Přihláška — {self.division.name}",
            description=(
                f"**Kandidát:** {interaction.user.mention}\n"
                f"**Mafie:** Cosa Nostra\n"
                f"**Skupina:** {self.division.name}\n"
                f"**Stav:** Čeká na rozhodnutí"
            ),
            color=self.config.panel_color,
        )
        embed.set_thumbnail(url=interaction.user.display_avatar.url)

        for field_spec, text_input in zip(self.division.fields, self._inputs):
            value = text_input.value.strip() or "-"
            embed.add_field(
                name=field_spec.label,
                value=_format_code_block(value)[:1024],
                inline=False,
            )

        embed.set_footer(text=f"{self.config.footer_text} • ID kandidáta: {interaction.user.id}")

        mentions = interaction.user.mention
        if support_role is not None:
            mentions = f"{mentions} {support_role.mention}"

        await ticket_channel.send(
            content=mentions,
            embed=embed,
            view=TicketDecisionView(
                self.config,
                applicant_id=interaction.user.id,
                support_role_id=self.division.support_role_id,
                member_role_id=self.division.member_role_id,
                division_name=self.division.name,
            ),
        )
        await interaction.response.send_message(
            f"Ticket byl vytvořen: {ticket_channel.mention}",
            ephemeral=True,
        )


class TicketDecisionView(ui.View):
    def __init__(
        self,
        config: MafiaConfig,
        applicant_id: int | None = None,
        support_role_id: int | None = None,
        member_role_id: int | None = None,
        division_name: str | None = None,
    ) -> None:
        super().__init__(timeout=None)
        self.config = config
        self.applicant_id = applicant_id
        self.support_role_id = support_role_id
        self.member_role_id = member_role_id
        self.division_name = division_name

    def _get_ids(self, channel: discord.TextChannel) -> tuple[int | None, int | None, int | None]:
        parsed_applicant, parsed_support_role, parsed_member_role = _parse_topic_meta(channel)
        return (
            self.applicant_id if self.applicant_id is not None else parsed_applicant,
            self.support_role_id if self.support_role_id is not None else parsed_support_role,
            self.member_role_id if self.member_role_id is not None else parsed_member_role,
        )

    @ui.button(
        label="Přijmout",
        style=discord.ButtonStyle.success,
        emoji="✅",
        custom_id="cn_decision_accept",
    )
    async def accept_ticket(self, interaction: discord.Interaction, button: ui.Button) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Akci lze provést pouze na serveru.", ephemeral=True)
            return

        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("Neplatný kanál ticketu.", ephemeral=True)
            return

        applicant_id, support_role_id, member_role_id = self._get_ids(channel)
        if not _can_manage_division(interaction.user, support_role_id):
            await interaction.response.send_message("Přijmout může pouze příslušný support.", ephemeral=True)
            return

        role_info = ""
        applicant = await _get_or_fetch_member(interaction.guild, applicant_id)
        if applicant is not None and member_role_id is not None:
            member_role = interaction.guild.get_role(member_role_id)
            if member_role is not None:
                try:
                    await applicant.add_roles(
                        member_role,
                        reason=f"Accepted into {self.division_name or 'division'} by {interaction.user}",
                    )
                    role_info = f" a získal roli {member_role.mention}"
                except discord.Forbidden:
                    role_info = " (nepodařilo se přidělit roli — zkontroluj oprávnění a pozici role bota)"

        self._set_decision_state(accepted=True)
        if interaction.message is not None:
            updated_embed = self._update_status_embed(
                interaction.message.embeds[0] if interaction.message.embeds else None,
                status_text=f"Přijato ({interaction.user.mention})",
                color=0x16A34A,
            )
            await interaction.message.edit(embed=updated_embed, view=self)

        applicant_mention = f"<@{applicant_id}>" if applicant_id is not None else "Kandidát"
        group_label = self.division_name or "skupiny"
        await interaction.response.send_message(
            f"{applicant_mention} byl **přijat** do **{group_label}**{role_info} (rozhodl {interaction.user.mention})."
        )

    @ui.button(
        label="Odmítnout",
        style=discord.ButtonStyle.danger,
        emoji="❌",
        custom_id="cn_decision_reject",
    )
    async def reject_ticket(self, interaction: discord.Interaction, button: ui.Button) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Akci lze provést pouze na serveru.", ephemeral=True)
            return

        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("Neplatný kanál ticketu.", ephemeral=True)
            return

        applicant_id, support_role_id, _ = self._get_ids(channel)
        if not _can_manage_division(interaction.user, support_role_id):
            await interaction.response.send_message("Odmítnout může pouze příslušný support.", ephemeral=True)
            return

        self._set_decision_state(accepted=False)
        if interaction.message is not None:
            updated_embed = self._update_status_embed(
                interaction.message.embeds[0] if interaction.message.embeds else None,
                status_text=f"Odmítnuto ({interaction.user.mention})",
                color=0xDC2626,
            )
            await interaction.message.edit(embed=updated_embed, view=self)

        applicant_mention = f"<@{applicant_id}>" if applicant_id is not None else "Kandidát"
        group_label = self.division_name or "skupiny"
        await interaction.response.send_message(
            f"{applicant_mention} byl **odmítnut** do **{group_label}** (rozhodl {interaction.user.mention})."
        )

    @ui.button(
        label="Zavřít ticket",
        style=discord.ButtonStyle.secondary,
        emoji="🔒",
        custom_id="cn_decision_close",
    )
    async def close_ticket(self, interaction: discord.Interaction, button: ui.Button) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Akci lze provést pouze na serveru.", ephemeral=True)
            return

        channel = interaction.channel
        if not isinstance(channel, discord.TextChannel):
            await interaction.response.send_message("Neplatný kanál ticketu.", ephemeral=True)
            return

        applicant_id, support_role_id, _ = self._get_ids(channel)
        if not _can_manage_division(interaction.user, support_role_id) and interaction.user.id != applicant_id:
            await interaction.response.send_message("Nemáš oprávnění zavřít tento ticket.", ephemeral=True)
            return

        await interaction.response.send_message("Zavírám ticket za 5 sekund...")

        if self.config.log_channel_id is not None:
            log_channel = interaction.guild.get_channel(self.config.log_channel_id)
            if isinstance(log_channel, discord.TextChannel):
                transcript_bytes = await _build_transcript(channel)
                file = discord.File(
                    fp=io.BytesIO(transcript_bytes),
                    filename=f"{channel.name}-transcript.txt",
                )
                log_embed = discord.Embed(
                    title="Uzavřený ticket • Cosa Nostra",
                    description=f"Kanál: `#{channel.name}`\nZavřel: {interaction.user.mention}",
                    color=self.config.panel_color,
                )
                await log_channel.send(embed=log_embed, file=file)

        await asyncio.sleep(5)
        await channel.delete(reason=f"Ticket closed by {interaction.user} ({interaction.user.id})")

    def _set_decision_state(self, accepted: bool) -> None:
        for item in self.children:
            if isinstance(item, ui.Button) and item.custom_id in {"cn_decision_accept", "cn_decision_reject"}:
                item.disabled = True
                if item.custom_id == "cn_decision_accept" and accepted:
                    item.label = "Přijato"
                elif item.custom_id == "cn_decision_reject" and not accepted:
                    item.label = "Odmítnuto"

    @staticmethod
    def _update_status_embed(
        embed: discord.Embed | None,
        status_text: str,
        color: int,
    ) -> discord.Embed | None:
        if embed is None or not embed.description:
            return embed
        lines = []
        replaced = False
        for line in embed.description.splitlines():
            if line.startswith("**Stav:**"):
                lines.append(f"**Stav:** {status_text}")
                replaced = True
            else:
                lines.append(line)
        if not replaced:
            lines.append(f"**Stav:** {status_text}")
        embed.description = "\n".join(lines)
        embed.color = color
        return embed


class DivisionButton(ui.Button):
    def __init__(self, division: DivisionSpec, config: MafiaConfig) -> None:
        super().__init__(
            label=division.short_label,
            emoji=division.emoji,
            style=division.button_style,
            custom_id=f"cn_open_{division.key}",
        )
        self.division = division
        self.config = config

    async def callback(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(ApplicationModal(self.division, self.config))


class ShiftPanelView(ui.View):
    def __init__(self) -> None:
        super().__init__(timeout=None)

    async def _toggle(self, interaction: discord.Interaction, turn_on: bool) -> None:
        if interaction.guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Směnu lze spravovat pouze na serveru.", ephemeral=True)
            return
        bot = interaction.client
        if not isinstance(bot, CosaNostraBot):
            return
        message = await bot.set_shift(interaction.guild, interaction.user, interaction.user, turn_on)
        await interaction.response.send_message(message, ephemeral=True)

    @ui.button(label="Zahájit směnu", emoji="🟢", style=discord.ButtonStyle.success, custom_id="cn_shift_start")
    async def start_button(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await self._toggle(interaction, True)

    @ui.button(label="Ukončit směnu", emoji="🔴", style=discord.ButtonStyle.danger, custom_id="cn_shift_end")
    async def end_button(self, interaction: discord.Interaction, button: ui.Button) -> None:
        await self._toggle(interaction, False)


class CosaNostraPanelView(ui.View):
    def __init__(self, divisions: tuple[DivisionSpec, ...], config: MafiaConfig) -> None:
        super().__init__(timeout=None)
        for division in divisions:
            self.add_item(DivisionButton(division, config))


class AnnouncementModal(ui.Modal):
    def __init__(
        self,
        config: MafiaConfig,
        channel: discord.TextChannel,
        as_embed: bool,
        color: int,
        ping: str,
    ) -> None:
        super().__init__(title="Oznámení — embed" if as_embed else "Oznámení — zpráva")
        self.config = config
        self.channel = channel
        self.as_embed = as_embed
        self.color = color
        self.ping = ping
        self.title_input = ui.TextInput(
            label="Nadpis",
            placeholder="Nadpis oznámení (nepovinné)...",
            required=False,
            max_length=100,
        )
        self.text_input = ui.TextInput(
            label="Text oznámení",
            placeholder="Napiš text oznámení...",
            style=discord.TextStyle.paragraph,
            max_length=4000 if as_embed else 1900,
        )
        if as_embed:
            self.add_item(self.title_input)
        self.add_item(self.text_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Oznámení lze odeslat pouze na serveru.", ephemeral=True)
            return

        mention = {"none": "", "everyone": "@everyone", "here": "@here"}[self.ping]
        allowed_mentions = discord.AllowedMentions(everyone=self.ping != "none", roles=True, users=True)
        text = self.text_input.value.strip()

        try:
            if self.as_embed:
                embed = discord.Embed(
                    title=self.title_input.value.strip() or None,
                    description=text,
                    color=self.color,
                    timestamp=discord.utils.utcnow(),
                )
                embed.set_author(name="COSA NOSTRA", icon_url=guild.icon.url if guild.icon else None)
                embed.set_footer(text=self.config.footer_text, icon_url=interaction.user.display_avatar.url)
                await self.channel.send(content=mention or None, embed=embed, allowed_mentions=allowed_mentions)
            else:
                content = f"{mention}\n{text}" if mention else text
                await self.channel.send(content=content, allowed_mentions=allowed_mentions)
        except discord.Forbidden:
            await interaction.response.send_message(
                f"Bot nemá oprávnění psát do {self.channel.mention}.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            await interaction.response.send_message("Oznámení se nepodařilo odeslat.", ephemeral=True)
            return

        await interaction.response.send_message(
            f"Oznámení bylo odesláno do {self.channel.mention}.",
            ephemeral=True,
        )


POLL_DURATION_PATTERN: Final[re.Pattern[str]] = re.compile(r"^(\d+)\s*(m|min|h|hod|d)$", re.IGNORECASE)


def _parse_poll_duration(raw: str) -> timedelta | None:
    match = POLL_DURATION_PATTERN.match(raw.strip())
    if match is None:
        return None
    amount = int(match.group(1))
    if amount > 100000:
        return None
    unit = match.group(2).lower()
    if unit in {"m", "min"}:
        duration = timedelta(minutes=amount)
    elif unit in {"h", "hod"}:
        duration = timedelta(hours=amount)
    else:
        duration = timedelta(days=amount)
    if not timedelta(minutes=1) <= duration <= timedelta(days=30):
        return None
    return duration


class PollModal(ui.Modal):
    def __init__(
        self,
        config: MafiaConfig,
        settings: SettingsStore,
        channel: discord.TextChannel,
        ping: str,
    ) -> None:
        super().__init__(title="Nový průzkum")
        self.config = config
        self.settings = settings
        self.channel = channel
        self.ping = ping
        self.question_input = ui.TextInput(
            label="Otázka",
            placeholder="Na co se ptáš?",
            max_length=200,
        )
        self.options_input = ui.TextInput(
            label="Možnosti (každá na nový řádek, 2–10)",
            placeholder="Ano\nNe\nMožná",
            style=discord.TextStyle.paragraph,
            max_length=1000,
        )
        self.duration_input = ui.TextInput(
            label="Délka (např. 30m, 2h, 1d)",
            placeholder="30m = minuty, 2h = hodiny, 1d = dny (max 30d)",
            max_length=10,
        )
        self.add_item(self.question_input)
        self.add_item(self.options_input)
        self.add_item(self.duration_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message("Průzkum lze vytvořit pouze na serveru.", ephemeral=True)
            return

        options = [line.strip() for line in self.options_input.value.splitlines() if line.strip()]
        if not 2 <= len(options) <= len(POLL_EMOJIS):
            await interaction.response.send_message(
                f"Zadej 2 až {len(POLL_EMOJIS)} možností, každou na nový řádek.",
                ephemeral=True,
            )
            return

        duration = _parse_poll_duration(self.duration_input.value)
        if duration is None:
            await interaction.response.send_message(
                "Neplatná délka. Použij například `30m`, `2h` nebo `1d` (od 1 minuty do 30 dní).",
                ephemeral=True,
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)

        ends_at = int((datetime.now(timezone.utc) + duration).timestamp())
        mention = {"none": "", "everyone": "@everyone", "here": "@here"}[self.ping]
        embed = discord.Embed(
            title=f"📊 {self.question_input.value.strip()}",
            description=(
                "\n\n".join(f"{POLL_EMOJIS[index]} {option}" for index, option in enumerate(options))
                + f"\n\n⏳ **Končí:** <t:{ends_at}:R> (<t:{ends_at}:f>)"
            ),
            color=self.config.panel_color,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_author(name="COSA NOSTRA • PRŮZKUM", icon_url=guild.icon.url if guild.icon else None)
        embed.set_footer(
            text=f"Hlasuj kliknutím na reakci • {self.config.footer_text}",
            icon_url=interaction.user.display_avatar.url,
        )

        try:
            message = await self.channel.send(
                content=mention or None,
                embed=embed,
                allowed_mentions=discord.AllowedMentions(everyone=self.ping != "none"),
            )
            for index in range(len(options)):
                await message.add_reaction(POLL_EMOJIS[index])
        except discord.Forbidden:
            await interaction.followup.send(
                f"Bot nemá v {self.channel.mention} potřebná oprávnění.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            await interaction.followup.send("Průzkum se nepodařilo odeslat.", ephemeral=True)
            return

        self.settings.add_poll(
            {
                "message_id": message.id,
                "channel_id": self.channel.id,
                "ends_at": ends_at,
                "question": self.question_input.value.strip(),
                "options": options,
            }
        )

        await interaction.followup.send(
            f"Průzkum byl odeslán do {self.channel.mention} a skončí <t:{ends_at}:R>: {message.jump_url}",
            ephemeral=True,
        )


class WelcomeModal(ui.Modal):
    def __init__(self, settings: SettingsStore) -> None:
        super().__init__(title="Uvítací zpráva")
        self.settings = settings
        current = settings.get_welcome()
        self.title_input = ui.TextInput(
            label="Nadpis",
            default=str(current["title"]),
            max_length=100,
        )
        self.message_input = ui.TextInput(
            label="Zpráva",
            style=discord.TextStyle.paragraph,
            default=str(current["message"]),
            placeholder="{user} {name} {server} {count} {date}",
            max_length=1000,
        )
        self.card_text_input = ui.TextInput(
            label="Nápis na kartě",
            default=str(current["card_text"]),
            max_length=20,
        )
        self.card_subtext_input = ui.TextInput(
            label="Podnápis na kartě",
            default=str(current["card_subtext"]),
            max_length=40,
        )
        self.color_input = ui.TextInput(
            label="Barva karty (HEX, např. #9F1D2A)",
            default=str(current["card_color"]),
            max_length=7,
        )
        self.add_item(self.title_input)
        self.add_item(self.message_input)
        self.add_item(self.card_text_input)
        self.add_item(self.card_subtext_input)
        self.add_item(self.color_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        color = self.color_input.value.strip()
        if re.fullmatch(r"#?[0-9a-fA-F]{6}", color) is None:
            await interaction.response.send_message(
                "Neplatná barva. Použij HEX ve tvaru `#9F1D2A`.",
                ephemeral=True,
            )
            return

        welcome = self.settings.get_welcome()
        welcome.update(
            {
                "title": self.title_input.value.strip(),
                "message": self.message_input.value.strip(),
                "card_text": self.card_text_input.value.strip(),
                "card_subtext": self.card_subtext_input.value.strip(),
                "card_color": "#" + color.lstrip("#").upper(),
            }
        )
        self.settings.set_welcome(welcome)
        await interaction.response.send_message(
            "Uvítací zpráva byla uložena. Vyzkoušej ji přes `/welcome` s akcí Náhled.",
            ephemeral=True,
        )


def build_panel_embed(
    guild: discord.Guild | None,
    divisions: tuple[DivisionSpec, ...],
    config: MafiaConfig,
) -> discord.Embed:
    embed = discord.Embed(
        title=config.syndicate_title,
        description=(
            "Vítej v náborovém systému rodiny **Cosa Nostra**.\n"
            "Vyber skupinu podle svého zaměření, otevři formulář a vyplň přihlášku."
        ),
        color=config.panel_color,
    )

    for division in divisions:
        role = guild.get_role(division.support_role_id) if guild is not None else None
        role_mention = role.mention if role is not None else f"<@&{division.support_role_id}>"
        embed.add_field(
            name=f"{division.emoji} {division.name}",
            value=(
                f"{division.role_summary}\n"
                f"Zaměření: *{division.focus_points}*\n"
                f"Dohled: {role_mention}"
            ),
            inline=False,
        )

    embed.add_field(
        name="📌 Pravidla náboru",
        value=(
            "• Vyplň pravdivé údaje a uveď své herní jméno.\n"
            "• Každá skupina má vlastní vedení, které přihlášku posoudí.\n"
            "• Zbytečné zakládání ticketů může být odmítnuto."
        ),
        inline=False,
    )

    thumbnail = config.panel_thumbnail_url or (guild.icon.url if guild and guild.icon else None)
    if thumbnail:
        embed.set_thumbnail(url=thumbnail)

    if config.panel_banner_url:
        embed.set_image(url=config.panel_banner_url)

    embed.set_footer(text=config.footer_text)
    return embed


class CosaNostraBot(commands.Bot):
    def __init__(self, config: MafiaConfig) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.members = True
        intents.message_content = True
        super().__init__(
            command_prefix="!",
            intents=intents,
            case_insensitive=True,
            help_command=None,
        )
        self.config = config
        self.divisions = build_divisions(config)
        self.roleall_lock = asyncio.Lock()
        self.shift_lock = asyncio.Lock()
        self.leaderboard_lock = asyncio.Lock()
        self.settings = SettingsStore(SETTINGS_FILE)
        self.state = SettingsStore(STATE_FILE)
        self.join_autorole_id: int | None = self.settings.get_autorole_id()
        self.punishments = PunishmentStore(config.punishments_file)

    async def setup_hook(self) -> None:
        self.add_view(CosaNostraPanelView(self.divisions, self.config))
        self.add_view(ShiftPanelView())
        self.add_view(TicketDecisionView(self.config))
        self.add_check(self._check_guild)
        self.add_command(self._create_shift_command())

        guild_obj = discord.Object(id=self.config.guild_id)
        self.tree.add_command(self._create_panel_command(), guild=guild_obj)
        self.tree.add_command(self._create_autorole_command(), guild=guild_obj)
        self.tree.add_command(self._create_warn_command(), guild=guild_obj)
        self.tree.add_command(self._create_ban_log_command(), guild=guild_obj)
        self.tree.add_command(self._create_history_command(), guild=guild_obj)
        self.tree.add_command(self._create_delcase_command(), guild=guild_obj)
        self.tree.add_command(self._create_promotion_command(), guild=guild_obj)
        self.tree.add_command(self._create_mafie_command(), guild=guild_obj)
        self.tree.add_command(self._create_roleall_command(), guild=guild_obj)
        self.tree.add_command(self._create_announcement_command(), guild=guild_obj)
        self.tree.add_command(self._create_poll_command(), guild=guild_obj)
        self.tree.add_command(self._create_leaderboard_command(), guild=guild_obj)
        self.tree.add_command(self._create_shiftpanel_command(), guild=guild_obj)
        self.tree.add_command(self._create_import_command(), guild=guild_obj)
        self.tree.add_command(self._create_clear_command(), guild=guild_obj)
        self.tree.add_command(self._create_welcome_command(), guild=guild_obj)
        self.tree.add_command(self._create_welcome_test_command(), guild=guild_obj)
        self.poll_checker.start()
        self.shift_watchdog.start()
        self.leaderboard_updater.start()
        await self.tree.sync(guild=guild_obj)

    async def _check_guild(self, ctx: commands.Context) -> bool:
        if ctx.guild is None or not isinstance(ctx.author, discord.Member):
            await ctx.send("Příkaz lze použít pouze na serveru.")
            return False
        return ctx.guild.id == self.config.guild_id

    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, (commands.CommandNotFound, commands.CheckFailure)):
            return
        if isinstance(error, commands.MissingRequiredArgument):
            signature = f" {ctx.command.signature}" if ctx.command and ctx.command.signature else ""
            name = ctx.command.qualified_name if ctx.command else ""
            await ctx.send(
                f"Chybí parametr `{error.param.name}`.\nPoužití: `{ctx.prefix}{name}{signature}`"
            )
            return
        if isinstance(error, (commands.UserNotFound, commands.MemberNotFound)):
            await ctx.send("Uživatel nebyl nalezen.")
            return
        if isinstance(error, commands.RoleNotFound):
            await ctx.send("Role nebyla nalezena.")
            return
        if isinstance(error, commands.ChannelNotFound):
            await ctx.send("Kanál nebyl nalezen.")
            return
        if isinstance(error, commands.BadArgument):
            await ctx.send("Neplatný formát argumentu.")
            return
        original = getattr(error, "original", error)
        log.exception("Chyba při provádění příkazu %s", ctx.command, exc_info=original)
        await ctx.send("Při provádění příkazu došlo k chybě.")

    async def _send_dm(self, member: discord.Member, text: str) -> None:
        try:
            await member.send(text)
        except (discord.Forbidden, discord.HTTPException) as error:
            log.warning("DM se nepodařilo odeslat uživateli %s: %s", member.id, error)

    async def _delete_command_message(self, ctx: commands.Context) -> None:
        try:
            await ctx.message.delete(delay=5)
        except (discord.Forbidden, discord.HTTPException) as error:
            log.warning("Smazání příkazu se nepodařilo: %s", error)

    def _shift_unlock_at(self, now: int) -> int | None:
        if self.state.get_mafie_active():
            return None
        off_at = self.state.get_mafie_off_at()
        if off_at is None:
            return None
        unlock_at = off_at + SHIFT_OFF_COOLDOWN_SECONDS
        return unlock_at if now < unlock_at else None

    async def set_shift(
        self,
        guild: discord.Guild,
        target: discord.Member,
        turn_on: bool,
        auto: bool = False,
    ) -> str:
        now = int(datetime.now(timezone.utc).timestamp())
        if turn_on and not auto:
            unlock_at = self._shift_unlock_at(now)
            if unlock_at is not None:
                return (
                    f"Mafie byla vypnuta. Směnu lze zahájit <t:{unlock_at}:R> (<t:{unlock_at}:T>), "
                    "nebo až admin zapne mafii přes `!mafie on`."
                )

        user_key = str(target.id)
        async with self.shift_lock:
            members = self.state.get_shift_members()
            if turn_on:
                if user_key in members:
                    return f"{target.mention} už je ve směně od <t:{members[user_key]}:T>."
                members[user_key] = now
                started, ended = now, None
            else:
                started_at = members.pop(user_key, None)
                if started_at is None:
                    return f"{target.mention} není ve směně."
                started = started_at
                ended = min(now, started_at + SHIFT_MAX_SECONDS) if auto else now
                self.state.add_shift_history(target.id, started, ended)
            self.state.set_shift_members(members)

        if ended is None:
            reply_text = f"🟢 {target.mention} zahájil směnu (<t:{started}:T>)."
        else:
            duration = _format_duration(ended - started)
            reply_text = f"🔴 {target.mention} ukončil směnu (**{duration}**)."

        await self.sync_leaderboard_message(guild)
        return reply_text

    async def _end_all_shifts(self, guild: discord.Guild) -> int:
        now = int(datetime.now(timezone.utc).timestamp())
        ended_count = 0
        async with self.shift_lock:
            members = self.state.get_shift_members()
            ended_count = len(members)
            for user_id, started in members.items():
                ended = min(now, int(started) + SHIFT_MAX_SECONDS)
                self.state.add_shift_history(int(user_id), int(started), ended)
            if members:
                self.state.set_shift_members({})

        await self.sync_leaderboard_message(guild)
        return ended_count

    @tasks.loop(minutes=5)
    async def shift_watchdog(self) -> None:
        guild = self.get_guild(self.config.guild_id)
        if guild is None:
            return
        now = int(datetime.now(timezone.utc).timestamp())
        for user_id, started in self.state.get_shift_members().items():
            if now - int(started) < SHIFT_MAX_SECONDS:
                continue
            member = guild.get_member(int(user_id))
            if member is None:
                async with self.shift_lock:
                    members = self.state.get_shift_members()
                    started_at = members.pop(user_id, None)
                    if started_at is not None:
                        self.state.add_shift_history(int(user_id), int(started_at), int(started_at) + SHIFT_MAX_SECONDS)
                        self.state.set_shift_members(members)
                continue
            try:
                await self.set_shift(guild, member, False, auto=True)
            except Exception:
                log.exception("Automatické ukončení směny %s selhalo", user_id)

    @shift_watchdog.before_loop
    async def before_shift_watchdog(self) -> None:
        await self.wait_until_ready()

    async def on_member_remove(self, member: discord.Member) -> None:
        if member.guild.id != self.config.guild_id:
            return
        now = int(datetime.now(timezone.utc).timestamp())
        async with self.shift_lock:
            members = self.state.get_shift_members()
            started_at = members.pop(str(member.id), None)
            if started_at is not None:
                ended = min(now, int(started_at) + SHIFT_MAX_SECONDS)
                self.state.add_shift_history(member.id, int(started_at), ended)
                self.state.set_shift_members(members)
        if started_at is not None:
            await self.sync_leaderboard_message(member.guild)

    def _build_leaderboard_embeds(
        self,
        dny: int | None = None,
        daily_label: str | None = None,
    ) -> list[discord.Embed]:
        now = int(datetime.now(timezone.utc).timestamp())
        window_start = 0 if dny is None else now - dny * 86400
        history = self.state.get_shift_history()
        members = self.state.get_shift_members()

        user_ids = {entry["user_id"] for entry in history} | {int(user_id) for user_id in members}
        rows: list[tuple[int, int, int]] = []
        for user_id in user_ids:
            seconds, count = _window_stats(_shift_intervals(history, members, user_id, now), window_start)
            if seconds > 0 or str(user_id) in members:
                rows.append((user_id, seconds, count))
        rows.sort(key=lambda row: row[1], reverse=True)

        if daily_label is not None:
            title = f"🏆 Žebříček směn • {daily_label}"
        elif dny is None:
            title = "🏆 Žebříček směn • Celkem"
        else:
            title = f"🏆 Žebříček směn • {dny} dní"

        active_count = len(members)
        if not rows:
            embed = discord.Embed(
                title=title,
                description=f"👥 Členů: **0** • 🟢 Ve směně: **{active_count}**\n\nZa toto období nejsou žádné směny.",
                color=SHIFT_COLOR,
                timestamp=discord.utils.utcnow(),
            )
            embed.set_footer(text=self.config.footer_text)
            return [embed]

        total_seconds = sum(row[1] for row in rows)
        top_uid, top_secs, top_cnt = rows[0]
        summary = (
            f"👥 Členů v žebříčku: **{len(rows)}** • 🟢 Ve směně: **{active_count}**\n"
            f"⏱️ Celkem odpracováno: **{_format_duration(total_seconds)}**\n"
            f"🥇 Nejvíce hodin: <@{top_uid}> — **{_format_duration(top_secs)}** ({top_cnt} {_plural_shifts(top_cnt)})"
        )

        lines = [
            f"**{pos}.** {'🟢 ' if str(uid) in members else ''}<@{uid}> — **{_format_duration(secs)}** ({cnt} {_plural_shifts(cnt)})"
            for pos, (uid, secs, cnt) in enumerate(rows, start=1)
        ]
        chunks = _chunk_lines(lines, limit=3400)
        embeds: list[discord.Embed] = []
        for index, chunk in enumerate(chunks[:10]):
            description = f"{summary}\n\n{chunk}" if index == 0 else chunk
            embed = discord.Embed(
                title=title if index == 0 else f"{title} ({index + 1}/{len(chunks)})",
                description=description,
                color=SHIFT_COLOR,
                timestamp=discord.utils.utcnow(),
            )
            if index == min(len(chunks), 10) - 1:
                embed.set_footer(text=f"Poslední aktualizace • {self.config.footer_text}")
            embeds.append(embed)
        return embeds

    async def _find_leaderboard_message(self, channel: discord.TextChannel) -> discord.Message | None:
        try:
            async for message in channel.history(limit=100):
                if message.author.id != self.user.id or not message.embeds:
                    continue
                if isinstance(message.embeds[0].title, str) and message.embeds[0].title.startswith("🏆 Žebříček směn"):
                    return message
        except discord.HTTPException as error:
            log.warning("Hledání existujícího leaderboardu selhalo: %s", error)
        return None

    async def sync_leaderboard_message(self, guild: discord.Guild | None = None) -> None:
        if guild is None:
            guild = self.get_guild(self.config.guild_id)
        if guild is None:
            return
        channel = guild.get_channel(self.config.leaderboard_channel_id)
        if not isinstance(channel, discord.TextChannel):
            return

        now_local = datetime.now(_prague_tz())
        today_key = now_local.strftime("%Y-%m-%d")
        embeds = self._build_leaderboard_embeds()

        async with self.leaderboard_lock:
            state = self.state.get_leaderboard_state()
            message_id = state.get("message_id")
            if isinstance(message_id, int):
                try:
                    message = await channel.fetch_message(message_id)
                    await message.edit(embeds=embeds)
                    return
                except discord.NotFound:
                    pass
                except discord.HTTPException as error:
                    log.warning("Aktualizace leaderboardu selhala: %s", error)
                    return

            existing = await self._find_leaderboard_message(channel)
            if existing is not None:
                await existing.edit(embeds=embeds)
                self.state.set_leaderboard_state(today_key, existing.id)
                return

            try:
                sent = await channel.send(embeds=embeds)
                self.state.set_leaderboard_state(today_key, sent.id)
            except discord.HTTPException as error:
                log.warning("Odeslání leaderboardu selhalo: %s", error)

    async def import_leaderboard_history(self, channel: discord.TextChannel) -> tuple[int, int]:
        snapshots: dict[str, dict[int, tuple[int, int]]] = {}
        async for message in channel.history(limit=500):
            if message.author.id != self.user.id or not message.embeds:
                continue
            title = message.embeds[0].title or ""
            date_match = LEADERBOARD_DATE_TITLE_PATTERN.match(title)
            if title == LEADERBOARD_TOTAL_TITLE:
                key = "celkem"
            elif date_match is not None:
                day, month, year = (int(part) for part in date_match.groups())
                key = f"{year:04d}-{month:02d}-{day:02d}"
            else:
                continue
            snapshot = snapshots.setdefault(key, {})
            for embed in message.embeds:
                for user_id, totals in _parse_leaderboard_rows(embed).items():
                    prev_seconds, prev_count = snapshot.get(user_id, (0, 0))
                    snapshot[user_id] = (max(prev_seconds, totals[0]), max(prev_count, totals[1]))

        now = int(datetime.now(timezone.utc).timestamp())
        history = self.state.get_shift_history()
        existing_starts = {(entry["user_id"], entry["start"]) for entry in history}
        added = 0
        recovered_users: set[int] = set()
        previous: dict[int, tuple[int, int]] = {}
        for key in sorted(snapshots):
            snapshot = snapshots[key]
            if key == "celkem":
                base = now
            else:
                year, month, day = (int(part) for part in key.split("-"))
                base = int(datetime(year, month, day, 12, 0, tzinfo=timezone.utc).timestamp())
            for user_id, totals in snapshot.items():
                delta_seconds = totals[0] - previous.get(user_id, (0, 0))[0]
                previous[user_id] = totals
                if delta_seconds <= 0:
                    continue
                start = base - delta_seconds
                if (user_id, start) in existing_starts:
                    continue
                history.append({"user_id": user_id, "start": start, "end": base})
                existing_starts.add((user_id, start))
                added += 1
                recovered_users.add(user_id)
        self.state.set_shift_history(history)
        return added, len(recovered_users), len(snapshots)

    @tasks.loop(minutes=2)
    async def leaderboard_updater(self) -> None:
        guild = self.get_guild(self.config.guild_id)
        if guild is None:
            return
        today_key = datetime.now(_prague_tz()).strftime("%Y-%m-%d")
        state = self.state.get_leaderboard_state()
        if state.get("date") != today_key or self.state.get_shift_members():
            await self.sync_leaderboard_message(guild)

    @leaderboard_updater.before_loop
    async def before_leaderboard_updater(self) -> None:
        await self.wait_until_ready()

    @tasks.loop(seconds=30)
    async def poll_checker(self) -> None:
        now = int(datetime.now(timezone.utc).timestamp())
        for poll in self.state.get_polls():
            if int(poll.get("ends_at", 0)) > now:
                continue
            try:
                await self._finish_poll(poll)
            except Exception:
                log.exception("Vyhodnocení průzkumu %s selhalo", poll.get("message_id"))
            self.state.remove_poll(poll.get("message_id", 0))

    @poll_checker.before_loop
    async def before_poll_checker(self) -> None:
        await self.wait_until_ready()

    async def _finish_poll(self, poll: dict[str, Any]) -> None:
        guild = self.get_guild(self.config.guild_id)
        if guild is None:
            return
        channel = guild.get_channel(int(poll["channel_id"]))
        if not isinstance(channel, discord.TextChannel):
            return
        try:
            message = await channel.fetch_message(int(poll["message_id"]))
        except discord.NotFound:
            return

        options: list[str] = poll["options"]
        votes: list[int] = []
        for index in range(len(options)):
            reaction = discord.utils.get(message.reactions, emoji=POLL_EMOJIS[index])
            if reaction is None:
                votes.append(0)
            else:
                votes.append(max(reaction.count - (1 if reaction.me else 0), 0))

        total = sum(votes)
        top = max(votes)
        lines = []
        for index, option in enumerate(options):
            percent = round(votes[index] / total * 100) if total else 0
            lines.append(f"{POLL_EMOJIS[index]} {option} — **{votes[index]}** ({percent} %)")

        if total == 0:
            winner_text = "Nikdo nehlasoval."
        else:
            winners = [f"{POLL_EMOJIS[index]} {options[index]}" for index, count in enumerate(votes) if count == top]
            winner_text = ("**Vyhrálo:** " if len(winners) == 1 else "**Remíza:** ") + ", ".join(winners)

        embed = discord.Embed(
            title="🏆 Průzkum skončil",
            description=f"**{poll['question']}**\n\n" + "\n".join(lines) + f"\n\n{winner_text}",
            color=0xF59E0B,
            timestamp=discord.utils.utcnow(),
        )
        embed.set_author(name="COSA NOSTRA • PRŮZKUM", icon_url=guild.icon.url if guild.icon else None)
        embed.set_footer(text=f"Celkem hlasů: {total} • {self.config.footer_text}")

        try:
            await message.reply(embed=embed)
        except discord.HTTPException:
            await channel.send(embed=embed)

        if message.embeds:
            closed = message.embeds[0]
            closed.title = f"🔒 {closed.title}" if closed.title else "🔒 Průzkum"
            closed.color = 0x6B7280
            try:
                await message.edit(embed=closed)
            except discord.HTTPException:
                pass

    async def _apply_autorole(self, member: discord.Member) -> None:
        if self.join_autorole_id is None:
            return
        role = member.guild.get_role(self.join_autorole_id)
        if role is None:
            return
        try:
            await member.add_roles(role, reason="Cosa Nostra join autorole")
        except (discord.Forbidden, discord.HTTPException) as error:
            log.warning("Autorole %s se nepodařilo přidělit uživateli %s: %s", role.id, member.id, error)

    async def _build_welcome_message(self, member: discord.Member) -> tuple[discord.Embed, discord.File | None]:
        welcome = self.settings.get_welcome()
        embed = discord.Embed(
            description=(
                f"**{_fill_welcome(str(welcome['title']), member)}**\n\n"
                f"{_fill_welcome(str(welcome['message']), member)}"
            ),
            color=self.config.panel_color,
        )

        file: discord.File | None = None
        if PIL_AVAILABLE:
            try:
                avatar_bytes = await member.display_avatar.replace(size=256, format="png").read()
                background_url = str(welcome["background_url"])
                background_bytes = await _download_bytes(background_url) if background_url else None
                card = await asyncio.to_thread(
                    _build_welcome_card,
                    avatar_bytes,
                    background_bytes,
                    member.display_name,
                    _fill_welcome(str(welcome["card_text"]), member, plain=True),
                    _fill_welcome(str(welcome["card_subtext"]), member, plain=True),
                    str(welcome["card_color"]),
                )
                file = discord.File(io.BytesIO(card), filename="welcome.png")
                embed.set_image(url="attachment://welcome.png")
            except (discord.HTTPException, OSError, ValueError) as error:
                log.warning("Uvítací kartu se nepodařilo vytvořit: %s", error)
                file = None

        if file is None:
            embed.set_thumbnail(url=member.display_avatar.url)
        return embed, file

    async def _send_welcome(self, member: discord.Member) -> None:
        welcome = self.settings.get_welcome()
        if not welcome["enabled"] or not welcome["channel_id"]:
            return
        channel = member.guild.get_channel(int(welcome["channel_id"]))
        if not isinstance(channel, discord.TextChannel):
            return
        embed, file = await self._build_welcome_message(member)
        try:
            if file is not None:
                await channel.send(embed=embed, file=file)
            else:
                await channel.send(embed=embed)
        except discord.HTTPException as error:
            log.warning("Uvítací zprávu se nepodařilo odeslat: %s", error)

    async def on_member_join(self, member: discord.Member) -> None:
        if member.guild.id != self.config.guild_id:
            return
        await self._apply_autorole(member)
        await self._send_welcome(member)

    async def _send_channel_embed(self, guild: discord.Guild, channel_id: int | None, embed: discord.Embed) -> None:
        if channel_id is None:
            return
        channel = guild.get_channel(channel_id)
        if isinstance(channel, discord.TextChannel):
            await channel.send(embed=embed)

    def _build_ban_embed(
        self,
        record: dict[str, Any],
        target: discord.User,
        moderator: discord.Member,
        duration: str,
        reason: str,
        ban_status: str,
    ) -> discord.Embed:
        embed = discord.Embed(
            title=f"🔨 Zapsán BAN • Case #{record['id']}",
            color=0xDC2626,
        )
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.add_field(name="Uživatel", value=f"{target.mention} (`{target.id}`)", inline=True)
        embed.add_field(name="Udělil", value=moderator.mention, inline=True)
        embed.add_field(name="Délka", value=f"**{duration}**", inline=True)
        embed.add_field(name="Stav", value=ban_status, inline=False)
        embed.add_field(name="Důvod", value=_format_code_block(reason)[:1024], inline=False)
        embed.set_footer(text=f"{self.config.footer_text} • {record['created_at']}")
        return embed

    def _create_panel_command(self) -> app_commands.Command:
        @app_commands.command(name="cosanostra", description="Odešle náborový panel skupin Cosa Nostra")
        async def panel_command(interaction: discord.Interaction) -> None:
            if not isinstance(interaction.user, discord.Member) or not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Tento příkaz může použít pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            if interaction.channel is None or not isinstance(interaction.channel, discord.TextChannel):
                await interaction.response.send_message("Příkaz lze použít pouze v textovém kanálu.", ephemeral=True)
                return

            await interaction.channel.send(
                embed=build_panel_embed(interaction.guild, self.divisions, self.config),
                view=CosaNostraPanelView(self.divisions, self.config),
            )
            await interaction.response.send_message("Panel byl odeslán.", ephemeral=True)

        return panel_command

    def _create_autorole_command(self) -> app_commands.Command:
        @app_commands.command(name="autorole", description="Nastaví nebo vypne automatickou roli při připojení na server")
        @app_commands.describe(role="Role pro nové členy (nevyplněním se autorole vypne)")
        async def autorole_command(
            interaction: discord.Interaction,
            role: discord.Role | None = None,
        ) -> None:
            if not isinstance(interaction.user, discord.Member) or not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Tento příkaz může použít pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            if interaction.guild is None:
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if role is None:
                self.join_autorole_id = None
                self.settings.set_autorole_id(None)
                await interaction.response.send_message("Automatická role při připojení byla vypnuta.", ephemeral=True)
                return

            if role.is_default() or role.managed:
                await interaction.response.send_message("Tuto roli nelze použít jako autorole.", ephemeral=True)
                return

            if role >= interaction.guild.me.top_role:
                await interaction.response.send_message(
                    f"Role {role.mention} je nad nebo na stejné pozici jako role bota. "
                    "Posuň roli bota v nastavení serveru výš než tuto roli.",
                    ephemeral=True,
                )
                return

            self.join_autorole_id = role.id
            self.settings.set_autorole_id(role.id)
            await interaction.response.send_message(
                f"Automatická role při připojení na server byla nastavena na {role.mention}.",
                ephemeral=True,
            )

        return autorole_command

    def _create_announcement_command(self) -> app_commands.Command:
        @app_commands.command(name="oznameni", description="Odešle oznámení nebo zprávu přes bota")
        @app_commands.describe(
            typ="Druh zprávy",
            kanal="Kanál pro odeslání (výchozí je tento kanál)",
            barva="Barva embedu",
            ping="Zmínka @everyone nebo @here",
        )
        @app_commands.choices(
            typ=[
                app_commands.Choice(name="Embed", value="embed"),
                app_commands.Choice(name="Obyčejná zpráva", value="text"),
            ],
            barva=[
                app_commands.Choice(name="Výchozí", value="default"),
                app_commands.Choice(name="Zelená", value="green"),
                app_commands.Choice(name="Červená", value="red"),
                app_commands.Choice(name="Modrá", value="blue"),
                app_commands.Choice(name="Zlatá", value="gold"),
            ],
            ping=[
                app_commands.Choice(name="Bez pingu", value="none"),
                app_commands.Choice(name="@everyone", value="everyone"),
                app_commands.Choice(name="@here", value="here"),
            ],
        )
        async def announcement_command(
            interaction: discord.Interaction,
            typ: app_commands.Choice[str],
            kanal: discord.TextChannel | None = None,
            barva: app_commands.Choice[str] | None = None,
            ping: app_commands.Choice[str] | None = None,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Tento příkaz může použít pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            target_channel = kanal or interaction.channel
            if not isinstance(target_channel, discord.TextChannel):
                await interaction.response.send_message("Vyber platný textový kanál.", ephemeral=True)
                return

            bot_permissions = target_channel.permissions_for(interaction.guild.me)
            if not bot_permissions.send_messages or not bot_permissions.embed_links:
                await interaction.response.send_message(
                    f"Bot nemá v {target_channel.mention} oprávnění psát zprávy a vkládat embedy.",
                    ephemeral=True,
                )
                return

            color = ANNOUNCEMENT_COLORS.get(barva.value if barva else "", self.config.panel_color)
            await interaction.response.send_modal(
                AnnouncementModal(
                    self.config,
                    target_channel,
                    as_embed=typ.value == "embed",
                    color=color,
                    ping=ping.value if ping else "none",
                )
            )

        return announcement_command

    def _create_poll_command(self) -> app_commands.Command:
        @app_commands.command(name="pruzkum", description="Vytvoří průzkum (poll) s hlasováním přes reakce")
        @app_commands.describe(
            kanal="Kanál pro odeslání (výchozí je tento kanál)",
            ping="Zmínka @everyone nebo @here",
        )
        @app_commands.choices(
            ping=[
                app_commands.Choice(name="Bez pingu", value="none"),
                app_commands.Choice(name="@everyone", value="everyone"),
                app_commands.Choice(name="@here", value="here"),
            ],
        )
        async def poll_command(
            interaction: discord.Interaction,
            kanal: discord.TextChannel | None = None,
            ping: app_commands.Choice[str] | None = None,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Tento příkaz může použít pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            target_channel = kanal or interaction.channel
            if not isinstance(target_channel, discord.TextChannel):
                await interaction.response.send_message("Vyber platný textový kanál.", ephemeral=True)
                return

            bot_permissions = target_channel.permissions_for(interaction.guild.me)
            if not (
                bot_permissions.send_messages
                and bot_permissions.embed_links
                and bot_permissions.add_reactions
                and bot_permissions.read_message_history
            ):
                await interaction.response.send_message(
                    f"Bot potřebuje v {target_channel.mention} oprávnění psát, vkládat embedy, "
                    "přidávat reakce a číst historii zpráv.",
                    ephemeral=True,
                )
                return

            await interaction.response.send_modal(
                PollModal(self.config, self.state, target_channel, ping.value if ping else "none")
            )

        return poll_command

    def _create_clear_command(self) -> app_commands.Command:
        @app_commands.command(name="clear", description="Smaže zprávy v tomto kanálu")
        @app_commands.describe(
            pocet="Kolik posledních zpráv zkontrolovat a smazat (1–100)",
            clen="Smazat jen zprávy tohoto člena",
        )
        async def clear_command(
            interaction: discord.Interaction,
            pocet: app_commands.Range[int, 1, 100],
            clen: discord.Member | None = None,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not (_can_create_panel(interaction.user) or interaction.user.guild_permissions.manage_messages):
                await interaction.response.send_message(
                    "Mazat zprávy může pouze administrátor nebo člen s oprávněním Správa zpráv.",
                    ephemeral=True,
                )
                return

            channel = interaction.channel
            if not isinstance(channel, discord.TextChannel):
                await interaction.response.send_message("Příkaz lze použít pouze v textovém kanálu.", ephemeral=True)
                return

            permissions = channel.permissions_for(interaction.guild.me)
            if not (permissions.manage_messages and permissions.read_message_history):
                await interaction.response.send_message(
                    "Bot potřebuje v tomto kanálu oprávnění Správa zpráv a Číst historii zpráv.",
                    ephemeral=True,
                )
                return

            await interaction.response.defer(ephemeral=True)
            try:
                deleted = await channel.purge(
                    limit=pocet,
                    check=lambda message: not message.pinned and (clen is None or message.author.id == clen.id),
                    reason=f"/clear by {interaction.user} ({interaction.user.id})",
                )
            except discord.HTTPException as error:
                log.warning("Mazání zpráv selhalo: %s", error)
                await interaction.followup.send("Zprávy se nepodařilo smazat.", ephemeral=True)
                return

            await interaction.followup.send(f"🧹 Smazáno zpráv: **{len(deleted)}**.", ephemeral=True)

        return clear_command

    def _create_welcome_command(self) -> app_commands.Command:
        @app_commands.command(name="welcome", description="Nastaví uvítací zprávu pro nové členy")
        @app_commands.describe(
            akce="Co chceš udělat",
            kanal="Kanál pro uvítání (u akce Nastavit kanál)",
            url="URL obrázku na pozadí karty (u akce Nastavit pozadí, prázdné = bez pozadí)",
        )
        @app_commands.choices(
            akce=[
                app_commands.Choice(name="Upravit texty a barvu", value="edit"),
                app_commands.Choice(name="Nastavit kanál", value="channel"),
                app_commands.Choice(name="Nastavit pozadí", value="background"),
                app_commands.Choice(name="Zapnout", value="on"),
                app_commands.Choice(name="Vypnout", value="off"),
                app_commands.Choice(name="Náhled", value="preview"),
            ]
        )
        async def welcome_command(
            interaction: discord.Interaction,
            akce: app_commands.Choice[str],
            kanal: discord.TextChannel | None = None,
            url: str | None = None,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Tento příkaz může použít pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            welcome = self.settings.get_welcome()

            if akce.value == "edit":
                await interaction.response.send_modal(WelcomeModal(self.settings))
                return

            if akce.value == "channel":
                target = kanal or interaction.channel
                if not isinstance(target, discord.TextChannel):
                    await interaction.response.send_message("Vyber platný textový kanál.", ephemeral=True)
                    return
                permissions = target.permissions_for(interaction.guild.me)
                if not (permissions.send_messages and permissions.embed_links and permissions.attach_files):
                    await interaction.response.send_message(
                        f"Bot potřebuje v {target.mention} oprávnění psát, vkládat embedy a přikládat soubory.",
                        ephemeral=True,
                    )
                    return
                welcome["channel_id"] = target.id
                self.settings.set_welcome(welcome)
                await interaction.response.send_message(
                    f"Uvítací zprávy se budou posílat do {target.mention}.",
                    ephemeral=True,
                )
                return

            if akce.value == "background":
                clean_url = (url or "").strip()
                if clean_url and not clean_url.startswith(("https://", "http://")):
                    await interaction.response.send_message("URL musí začínat na http:// nebo https://.", ephemeral=True)
                    return
                welcome["background_url"] = clean_url
                self.settings.set_welcome(welcome)
                await interaction.response.send_message(
                    "Pozadí karty bylo nastaveno." if clean_url else "Pozadí karty bylo odstraněno.",
                    ephemeral=True,
                )
                return

            if akce.value == "on":
                if not welcome["channel_id"]:
                    await interaction.response.send_message(
                        "Nejdřív nastav kanál přes akci Nastavit kanál.",
                        ephemeral=True,
                    )
                    return
                welcome["enabled"] = True
                self.settings.set_welcome(welcome)
                await interaction.response.send_message("Uvítací zprávy jsou zapnuté.", ephemeral=True)
                return

            if akce.value == "off":
                welcome["enabled"] = False
                self.settings.set_welcome(welcome)
                await interaction.response.send_message("Uvítací zprávy jsou vypnuté.", ephemeral=True)
                return

            await interaction.response.defer(ephemeral=True, thinking=True)
            embed, file = await self._build_welcome_message(interaction.user)
            if file is not None:
                await interaction.followup.send(embed=embed, file=file, ephemeral=True)
            else:
                await interaction.followup.send(embed=embed, ephemeral=True)

        return welcome_command

    def _create_welcome_test_command(self) -> app_commands.Command:
        @app_commands.command(name="welcometest", description="Pošle testovací uvítací zprávu, jako by se připojil člen")
        @app_commands.describe(clen="Člen, pro kterého se uvítání vytvoří (výchozí jsi ty)")
        async def welcome_test_command(
            interaction: discord.Interaction,
            clen: discord.Member | None = None,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Tento příkaz může použít pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            welcome = self.settings.get_welcome()
            channel = interaction.guild.get_channel(int(welcome["channel_id"])) if welcome["channel_id"] else None
            if not isinstance(channel, discord.TextChannel):
                channel = interaction.channel
            if not isinstance(channel, discord.TextChannel):
                await interaction.response.send_message("Vyber platný textový kanál.", ephemeral=True)
                return

            await interaction.response.defer(ephemeral=True, thinking=True)

            embed, file = await self._build_welcome_message(clen or interaction.user)
            try:
                if file is not None:
                    await channel.send(embed=embed, file=file)
                else:
                    await channel.send(embed=embed)
            except discord.HTTPException as error:
                log.warning("Testovací uvítání se nepodařilo odeslat: %s", error)
                await interaction.followup.send(
                    f"Zprávu se nepodařilo odeslat do {channel.mention}. Zkontroluj oprávnění bota.",
                    ephemeral=True,
                )
                return

            await interaction.followup.send(f"Testovací uvítání bylo odesláno do {channel.mention}.", ephemeral=True)

        return welcome_test_command

    def _create_roleall_command(self) -> app_commands.Command:
        @app_commands.command(name="roleall", description="Přidělí vybranou roli všem členům serveru")
        @app_commands.describe(
            role="Role, která se přidělí všem členům",
            boti="Přidělit roli i botům?",
        )
        async def roleall_command(
            interaction: discord.Interaction,
            role: discord.Role,
            boti: bool = False,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Tento příkaz může použít pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            if role.is_default() or role.managed:
                await interaction.response.send_message("Tuto roli nelze přidělovat.", ephemeral=True)
                return

            if role >= interaction.guild.me.top_role:
                await interaction.response.send_message(
                    f"Role {role.mention} je nad nebo na stejné pozici jako role bota. "
                    "Posuň roli bota v nastavení serveru výš než tuto roli.",
                    ephemeral=True,
                )
                return

            if self.roleall_lock.locked():
                await interaction.response.send_message("Přidělování rolí už právě probíhá.", ephemeral=True)
                return

            await interaction.response.defer(ephemeral=True, thinking=True)

            added = 0
            skipped = 0
            failed = 0
            async with self.roleall_lock:
                async for member in interaction.guild.fetch_members(limit=None):
                    if (member.bot and not boti) or role in member.roles:
                        skipped += 1
                        continue
                    try:
                        await member.add_roles(role, reason=f"Roleall by {interaction.user} ({interaction.user.id})")
                        added += 1
                    except (discord.Forbidden, discord.HTTPException) as error:
                        log.warning("Roleall: roli %s se nepodařilo přidat uživateli %s: %s", role.id, member.id, error)
                        failed += 1

            await interaction.followup.send(
                f"Role {role.mention} — přidáno: **{added}**, přeskočeno: **{skipped}**, selhalo: **{failed}**.",
                ephemeral=True,
            )

        return roleall_command

    def _build_mafie_embed(
        self,
        guild: discord.Guild,
        moderator: discord.Member,
        is_on: bool,
    ) -> discord.Embed:
        now = discord.utils.utcnow()
        unix_time = int(now.timestamp())
        divider = "▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬"

        if is_on:
            title = "🟢 MAFIE JE ZAPNUTA"
            summary = "**Cosa Nostra je nyní aktivní.**\nVšechny skupiny mohou zahájit činnost."
            status = "🟢 Aktivní"
            color = 0x16A34A
        else:
            title = "🔴 MAFIE JE VYPNUTA"
            summary = "**Cosa Nostra je nyní neaktivní.**\nVeškerá činnost skupin je pozastavena."
            status = "🔴 Neaktivní"
            color = 0xDC2626

        icon_url = guild.icon.url if guild.icon else None
        embed = discord.Embed(
            title=title,
            description=f"{divider}\n{summary}\n{divider}",
            color=color,
            timestamp=now,
        )
        embed.set_author(name="COSA NOSTRA", icon_url=icon_url)
        embed.add_field(name="📊 Stav", value=f"**{status}**", inline=True)
        embed.add_field(name="👤 Změnil", value=moderator.mention, inline=True)
        embed.add_field(name="🕒 Čas", value=f"<t:{unix_time}:F>\n<t:{unix_time}:R>", inline=True)

        thumbnail = self.config.panel_thumbnail_url or icon_url
        if thumbnail:
            embed.set_thumbnail(url=thumbnail)

        if self.config.panel_banner_url:
            embed.set_image(url=self.config.panel_banner_url)

        embed.set_footer(text=self.config.footer_text, icon_url=moderator.display_avatar.url)
        return embed

    def _create_mafie_command(self) -> app_commands.Command:
        @app_commands.command(name="mafie", description="Zapne nebo vypne mafii a odešle oznámení")
        @app_commands.describe(stav="Zapnout nebo vypnout mafii")
        @app_commands.choices(
            stav=[
                app_commands.Choice(name="on", value="on"),
                app_commands.Choice(name="off", value="off"),
            ]
        )
        async def mafie_command(
            interaction: discord.Interaction,
            stav: app_commands.Choice[str],
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Tento příkaz může použít pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            channel = interaction.guild.get_channel(self.config.mafie_channel_id)
            if not isinstance(channel, discord.TextChannel):
                await interaction.response.send_message("Kanál pro oznámení mafie nebyl nalezen.", ephemeral=True)
                return

            was_active = self.state.get_mafie_active()
            is_on = stav.value == "on"
            embed = self._build_mafie_embed(interaction.guild, interaction.user, is_on)

            try:
                await channel.send(
                    content="@everyone",
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions(everyone=True),
                )
            except discord.Forbidden:
                await interaction.response.send_message(
                    f"Bot nemá oprávnění psát do {channel.mention}.",
                    ephemeral=True,
                )
                return

            self.state.set_mafie_active(is_on)
            if is_on:
                self.state.set_mafie_off_at(None)
                await interaction.response.send_message(
                    f"Oznámení bylo odesláno do {channel.mention}.",
                    ephemeral=True,
                )
                return

            now = int(datetime.now(timezone.utc).timestamp())
            if was_active:
                self.state.set_mafie_off_at(now)
            ended_shifts = await self._end_all_shifts(interaction.guild)
            note = f"\nUkončeno směn: **{ended_shifts}**." if ended_shifts else ""
            await interaction.response.send_message(
                f"Oznámení bylo odesláno do {channel.mention}.{note}",
                ephemeral=True,
            )

        return mafie_command

    def _create_shift_command(self) -> commands.Group:
        @commands.group(name="shift", invoke_without_command=True, help="Zobrazí stav směny nebo ji spustí/ukončí")
        async def shift_group(ctx: commands.Context, clen: discord.Member | None = None) -> None:
            if ctx.guild is None or not isinstance(ctx.author, discord.Member):
                await ctx.send("Příkaz lze použít pouze na serveru.")
                return

            target = clen or ctx.author
            if target.id != ctx.author.id and not _can_create_panel(ctx.author):
                await ctx.send("Statistiky jiného člena může zobrazit pouze administrátor nebo oprávněná role.")
                return

            now = int(datetime.now(timezone.utc).timestamp())
            members = self.state.get_shift_members()
            intervals = _shift_intervals(self.state.get_shift_history(), members, target.id, now)
            week_seconds, week_count = _window_stats(intervals, now - 7 * 86400)
            month_seconds, month_count = _window_stats(intervals, now - 30 * 86400)
            total_seconds, total_count = _window_stats(intervals, 0)

            started = members.get(str(target.id))
            status_line = f"🟢 Ve směně od <t:{int(started)}:R> (<t:{int(started)}:T>)" if started is not None else "⚫ Mimo směnu"
            unlock_at = self._shift_unlock_at(now)
            if started is None and unlock_at is not None:
                status_line = f"{status_line}\n🔒 Další směna možná <t:{unlock_at}:R> (<t:{unlock_at}:T>)"

            embed = discord.Embed(
                title=f"🕒 Směna • {target.display_name}",
                description=status_line,
                color=0x16A34A if started is not None else SHIFT_COLOR,
            )
            embed.add_field(name="7 dní", value=f"{_format_duration(week_seconds)} ({week_count})", inline=True)
            embed.add_field(name="30 dní", value=f"{_format_duration(month_seconds)} ({month_count})", inline=True)
            embed.add_field(name="Celkem", value=f"{_format_duration(total_seconds)} ({total_count})", inline=True)
            embed.set_footer(text="Směnu si zapneš tlačítky na panelu směn (/shiftpanel)")
            await ctx.send(embed=embed)

        @shift_group.command(name="start", help="Zahájí směnu")
        async def shift_start(ctx: commands.Context) -> None:
            if ctx.guild is None or not isinstance(ctx.author, discord.Member):
                await ctx.send("Příkaz lze použít pouze na serveru.")
                return

            if ctx.author.bot:
                await ctx.send("Botovi nelze nastavit směnu.")
                return

            message = await self.set_shift(ctx.guild, ctx.author, True)
            await self._send_dm(ctx.author, message)
            await self._delete_command_message(ctx)

        @shift_group.command(name="end", help="Ukončí směnu")
        async def shift_end(ctx: commands.Context, clen: discord.Member | None = None) -> None:
            if ctx.guild is None or not isinstance(ctx.author, discord.Member):
                await ctx.send("Příkaz lze použít pouze na serveru.")
                return

            target = clen or ctx.author
            if target.id != ctx.author.id and not _can_create_panel(ctx.author):
                await ctx.send("Směnu jiného člena může ukončit pouze administrátor nebo oprávněná role.")
                return

            if target.bot:
                await ctx.send("Botovi nelze nastavit směnu.")
                return

            message = await self.set_shift(ctx.guild, target, False)
            await self._send_dm(target, message)
            await self._delete_command_message(ctx)

        return shift_group

    def _create_shiftpanel_command(self) -> app_commands.Command:
        @app_commands.command(name="shiftpanel", description="Odešle panel s tlačítky pro zapínání a vypínání směny")
        @app_commands.describe(kanal="Kanál, kam se panel pošle (nevyplněno: tady)")
        async def shiftpanel_command(
            interaction: discord.Interaction,
            kanal: discord.TextChannel | None = None,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Tento příkaz může použít pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            target_channel = kanal or interaction.channel
            if not isinstance(target_channel, discord.TextChannel):
                await interaction.response.send_message("Panel lze odeslat pouze do textového kanálu.", ephemeral=True)
                return

            embed = discord.Embed(
                title="🕒 Směny",
                description=(
                    "Zapni si směnu tlačítkem 🟢 **Zahájit směnu** a po skončení ji vypni tlačítkem 🔴 **Ukončit směnu**.\n"
                    "Odpověď uvidíš jen ty — do kanálu se nic nepíše."
                ),
                color=SHIFT_COLOR,
            )
            embed.set_footer(text=self.config.footer_text)

            try:
                await target_channel.send(embed=embed, view=ShiftPanelView())
            except discord.Forbidden:
                await interaction.response.send_message(
                    f"Bot nemá v {target_channel.mention} potřebná oprávnění.",
                    ephemeral=True,
                )
                return
            except discord.HTTPException:
                await interaction.response.send_message("Panel se nepodařilo odeslat.", ephemeral=True)
                return

            await interaction.response.send_message(
                f"Panel směn byl odeslán do {target_channel.mention}.",
                ephemeral=True,
            )

        return shiftpanel_command

    def _create_leaderboard_command(self) -> app_commands.Command:
        @app_commands.command(name="leaderboard", description="Zobrazí žebříček odpracovaných hodin všech členů")
        @app_commands.describe(dny="Za kolik posledních dní (nevyplněním vše)")
        async def leaderboard_command(
            interaction: discord.Interaction,
            dny: app_commands.Range[int, 1, 365] | None = None,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Tento příkaz může použít pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            embeds = self._build_leaderboard_embeds(dny=dny)
            await interaction.response.send_message(embeds=embeds, ephemeral=True)

        return leaderboard_command

    def _create_import_command(self) -> app_commands.Command:
        @app_commands.command(name="import_leaderboard", description="Obnoví historii směn ze starých leaderboard zpráv v kanálu")
        async def import_command(interaction: discord.Interaction) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Tento příkaz může použít pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            channel = interaction.guild.get_channel(self.config.leaderboard_channel_id)
            if not isinstance(channel, discord.TextChannel):
                await interaction.response.send_message("Leaderboard kanál nebyl nalezen.", ephemeral=True)
                return

            await interaction.response.defer(ephemeral=True, thinking=True)
            try:
                added, users, found = await self.import_leaderboard_history(channel)
            except Exception as error:
                log.exception("Import leaderboardu selhal")
                await interaction.followup.send(
                    f"Import selhal ({type(error).__name__}). Zkontroluj, že bot má v leaderboard kanálu oprávnění "
                    "**Zobrazit kanál** a **Číst historii zpráv**."
                )
                return

            try:
                await self.sync_leaderboard_message(interaction.guild)
            except Exception:
                log.exception("Aktualizace leaderboardu po importu selhala")

            if found == 0:
                await interaction.followup.send(
                    "Nenašel jsem žádné staré leaderboard zprávy v kanálu. "
                    "Pokud byly smazány, data z nich obnovit nejde."
                )
                return

            await interaction.followup.send(
                f"Nalezeno **{found}** starých tabulek. Obnoveno **{added}** směn pro **{users}** členů. "
                "Leaderboard byl aktualizován."
            )

        return import_command

    def _create_promotion_command(self) -> app_commands.Command:
        @app_commands.command(name="povyseni", description="Zapíše povýšení člena a upraví jeho role")
        @app_commands.describe(
            uzivatel="Povýšený člen",
            z_role="Předchozí role",
            do_role="Nová role",
            duvod="Důvod povýšení",
        )
        async def promotion_command(
            interaction: discord.Interaction,
            uzivatel: discord.Member,
            z_role: discord.Role,
            do_role: discord.Role,
            duvod: str,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_moderate(interaction.user, self.config):
                await interaction.response.send_message("Nemáš oprávnění zapisovat povýšení.", ephemeral=True)
                return

            clean_reason = duvod.strip()
            role_note = ""
            try:
                if z_role in uzivatel.roles:
                    await uzivatel.remove_roles(z_role, reason=f"Promoted by {interaction.user}: {clean_reason}")
                await uzivatel.add_roles(do_role, reason=f"Promoted by {interaction.user}: {clean_reason}")
            except discord.Forbidden:
                role_note = "\n*Role se nepodařilo upravit — zkontroluj oprávnění a pozici role bota.*"

            timestamp = datetime.now(timezone.utc).strftime("%d.%m.%Y %H:%M")
            embed = discord.Embed(
                title="POVÝŠENÍ",
                description=(
                    f"**Kdo:** {interaction.user.mention}\n"
                    f"**Koho:** {uzivatel.mention}\n"
                    f"**Z role:** {z_role.mention}\n"
                    f"**Do role:** {do_role.mention}\n"
                    f"**Důvod:** {clean_reason}{role_note}"
                ),
                color=0x0B0C0E,
            )
            embed.set_footer(text=f"Cosa Nostra • {timestamp}")

            target_channel_id = self.config.promotion_channel_id or self.config.log_channel_id
            if target_channel_id is not None:
                await self._send_channel_embed(interaction.guild, target_channel_id, embed)
                if self.config.log_channel_id and self.config.log_channel_id != target_channel_id:
                    await self._send_channel_embed(interaction.guild, self.config.log_channel_id, embed)
                await interaction.response.send_message("Povýšení bylo zapsáno.", ephemeral=True)
            else:
                await interaction.response.send_message(embed=embed)

        return promotion_command

    def _create_warn_command(self) -> app_commands.Command:
        @app_commands.command(name="warn", description="Zapíše warn členovi (po 3. warnu automaticky zapíše ban)")
        @app_commands.describe(
            uzivatel="Člen, kterému se zapisuje warn",
            duvod="Důvod warnu",
        )
        async def warn_command(
            interaction: discord.Interaction,
            uzivatel: discord.User,
            duvod: str,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_moderate(interaction.user, self.config):
                await interaction.response.send_message("Nemáš oprávnění zapisovat warny.", ephemeral=True)
                return

            clean_reason = duvod.strip()
            record = self.punishments.add_record(
                record_type="WARN",
                target_id=uzivatel.id,
                target_name=str(uzivatel),
                moderator_id=interaction.user.id,
                moderator_name=str(interaction.user),
                reason=clean_reason,
            )
            user_records = self.punishments.get_user_records(uzivatel.id)
            warn_count = sum(1 for r in user_records if r.get("type") == "WARN")

            warn_embed = discord.Embed(
                title=f"⚠️ Zapsán WARN • Case #{record['id']}",
                color=0xF59E0B,
            )
            warn_embed.set_thumbnail(url=uzivatel.display_avatar.url)
            warn_embed.add_field(name="Uživatel", value=f"{uzivatel.mention} (`{uzivatel.id}`)", inline=True)
            warn_embed.add_field(name="Udělil", value=interaction.user.mention, inline=True)
            warn_embed.add_field(name="Počet warnů", value=f"**{warn_count}/{THIRD_WARN_LIMIT}**", inline=True)
            warn_embed.add_field(name="Důvod", value=_format_code_block(clean_reason)[:1024], inline=False)
            warn_embed.set_footer(text=f"{self.config.footer_text} • {record['created_at']}")

            await self._send_channel_embed(interaction.guild, self.config.warn_channel_id, warn_embed)
            await self._send_channel_embed(interaction.guild, self.config.log_channel_id, warn_embed)

            auto_ban_embed: discord.Embed | None = None
            if warn_count >= THIRD_WARN_LIMIT:
                ban_reason = f"Dosažen limit {THIRD_WARN_LIMIT} warnů (poslední warn: {clean_reason})"
                ban_duration = "Permanentní"
                ban_status = "Automatický záznam po 3. warnu"

                if self.config.auto_ban_on_third_warn:
                    try:
                        await interaction.guild.ban(
                            uzivatel,
                            reason=f"{ban_reason} (udělil {interaction.user})",
                        )
                        ban_status = "Automaticky zabanován na Discordu po 3. warnu"
                    except discord.Forbidden:
                        ban_status = "Automatický záznam po 3. warnu (Discord ban selhal — chybí oprávnění)"

                ban_record = self.punishments.add_record(
                    record_type="BAN",
                    target_id=uzivatel.id,
                    target_name=str(uzivatel),
                    moderator_id=interaction.user.id,
                    moderator_name=str(interaction.user),
                    reason=ban_reason,
                    duration=ban_duration,
                )
                auto_ban_embed = self._build_ban_embed(
                    record=ban_record,
                    target=uzivatel,
                    moderator=interaction.user,
                    duration=ban_duration,
                    reason=ban_reason,
                    ban_status=ban_status,
                )
                await self._send_channel_embed(interaction.guild, self.config.ban_channel_id, auto_ban_embed)
                await self._send_channel_embed(interaction.guild, self.config.log_channel_id, auto_ban_embed)

            embeds_to_send = [warn_embed] if auto_ban_embed is None else [warn_embed, auto_ban_embed]
            await interaction.response.send_message(embeds=embeds_to_send, ephemeral=True)

        return warn_command

    def _create_ban_log_command(self) -> app_commands.Command:
        @app_commands.command(name="banlog", description="Zapíše ban do evidence (volitelně zabanuje i na Discordu)")
        @app_commands.describe(
            duvod="Důvod banu",
            uzivatel="Uživatel na serveru (nevyplňuj, pokud zadáváš ID)",
            id_uzivatele="ID uživatele, který nemusí být na serveru",
            delka="Délka banu (např. 7 dní, Permanentní)",
            discord_ban="Zabanovat uživatele rovnou i na Discord serveru?",
        )
        async def ban_log_command(
            interaction: discord.Interaction,
            duvod: str,
            uzivatel: discord.User | None = None,
            id_uzivatele: str | None = None,
            delka: str = "Permanentní",
            discord_ban: bool = False,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_moderate(interaction.user, self.config):
                await interaction.response.send_message("Nemáš oprávnění zapisovat bany.", ephemeral=True)
                return

            target = uzivatel
            if target is None:
                raw_id = (id_uzivatele or "").strip()
                if not raw_id.isdigit():
                    await interaction.response.send_message(
                        "Vyber uživatele nebo zadej platné ID uživatele.",
                        ephemeral=True,
                    )
                    return
                try:
                    target = await self.fetch_user(int(raw_id))
                except discord.NotFound:
                    await interaction.response.send_message("Uživatel s tímto ID neexistuje.", ephemeral=True)
                    return
                except discord.HTTPException:
                    await interaction.response.send_message("Uživatele se nepodařilo načíst.", ephemeral=True)
                    return

            clean_reason = duvod.strip()
            clean_duration = delka.strip() or "Permanentní"
            ban_status = "Pouze záznam v evidenci"
            if discord_ban:
                try:
                    await interaction.guild.ban(
                        discord.Object(id=target.id),
                        reason=f"[{clean_duration}] {clean_reason} (udělil {interaction.user})",
                    )
                    ban_status = "Zabanován na Discordu + zapsáno"
                except discord.Forbidden:
                    ban_status = "Zapsáno v evidenci (Discord ban selhal — chybí oprávnění)"
                except discord.HTTPException:
                    ban_status = "Zapsáno v evidenci (Discord ban selhal)"

            record = self.punishments.add_record(
                record_type="BAN",
                target_id=target.id,
                target_name=str(target),
                moderator_id=interaction.user.id,
                moderator_name=str(interaction.user),
                reason=clean_reason,
                duration=clean_duration,
            )

            embed = self._build_ban_embed(
                record=record,
                target=target,
                moderator=interaction.user,
                duration=clean_duration,
                reason=clean_reason,
                ban_status=ban_status,
            )

            await self._send_channel_embed(interaction.guild, self.config.ban_channel_id, embed)
            await self._send_channel_embed(interaction.guild, self.config.log_channel_id, embed)
            await interaction.response.send_message(embed=embed, ephemeral=True)

        return ban_log_command

    def _create_history_command(self) -> app_commands.Command:
        @app_commands.command(name="zaznamy", description="Zobrazí zapsané warny a bany uživatele")
        @app_commands.describe(uzivatel="Uživatel, jehož záznamy chceš zobrazit")
        async def history_command(
            interaction: discord.Interaction,
            uzivatel: discord.User,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_moderate(interaction.user, self.config):
                await interaction.response.send_message("Nemáš oprávnění prohlížet záznamy.", ephemeral=True)
                return

            records = self.punishments.get_user_records(uzivatel.id)
            if not records:
                await interaction.response.send_message(
                    f"Uživatel {uzivatel.mention} nemá žádné zapsané warny ani bany.",
                    ephemeral=True,
                )
                return

            warn_count = sum(1 for r in records if r.get("type") == "WARN")
            ban_count = sum(1 for r in records if r.get("type") == "BAN")

            embed = discord.Embed(
                title=f"📋 Záznamy trestů — {uzivatel}",
                description=f"Celkem: **{warn_count}** warnů • **{ban_count}** banů",
                color=self.config.panel_color,
            )
            embed.set_thumbnail(url=uzivatel.display_avatar.url)

            for rec in records[-10:]:
                duration_part = f" • Délka: `{rec['duration']}`" if rec.get("duration") else ""
                embed.add_field(
                    name=f"Case #{rec['id']} • {rec['type']} ({rec['created_at']})",
                    value=(
                        f"Udělil: <@{rec['moderator_id']}>{duration_part}\n"
                        f"Důvod: {rec['reason']}"
                    )[:1024],
                    inline=False,
                )

            embed.set_footer(text=self.config.footer_text)
            await interaction.response.send_message(embed=embed, ephemeral=True)

        return history_command

    def _create_delcase_command(self) -> app_commands.Command:
        @app_commands.command(name="smazatzaznam", description="Smaže zapsaný warn nebo ban podle čísla Case")
        @app_commands.describe(case_id="Číslo záznamu (Case ID)")
        async def delcase_command(
            interaction: discord.Interaction,
            case_id: int,
        ) -> None:
            if interaction.guild is None or not isinstance(interaction.user, discord.Member):
                await interaction.response.send_message("Příkaz lze použít pouze na serveru.", ephemeral=True)
                return

            if not _can_create_panel(interaction.user):
                await interaction.response.send_message(
                    "Mazat záznamy může pouze administrátor nebo oprávněná role.",
                    ephemeral=True,
                )
                return

            removed = self.punishments.delete_record(case_id)
            if removed is None:
                await interaction.response.send_message(f"Záznam `#{case_id}` nebyl nalezen.", ephemeral=True)
                return

            await interaction.response.send_message(
                f"Záznam **#{case_id}** ({removed['type']} pro <@{removed['target_id']}>) byl smazán.",
                ephemeral=True,
            )

        return delcase_command


def main() -> None:
    config = load_config()
    client = CosaNostraBot(config)
    client.run(config.token)


if __name__ == "__main__":
    main()