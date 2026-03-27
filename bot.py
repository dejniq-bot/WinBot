import os
import sqlite3
import logging
from typing import Optional, List

import discord
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = int(os.getenv("GUILD_ID", "0"))
TRACK_CHANNEL_ID = int(os.getenv("TRACK_CHANNEL_ID", "0"))
TOP_N = int(os.getenv("TOP_N", "10"))
DB_PATH = os.getenv("DB_PATH", "leaderboard.db")
COMMAND_PREFIX = os.getenv("COMMAND_PREFIX", "!")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
)
logger = logging.getLogger("white_sharks_image_rank_bot")

if not TOKEN:
    raise RuntimeError("DISCORD_TOKEN nije postavljen u .env fajlu")

if TRACK_CHANNEL_ID == 0:
    raise RuntimeError("TRACK_CHANNEL_ID nije postavljen u .env fajlu")

intents = discord.Intents.default()
intents.guilds = True
intents.messages = True
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix=COMMAND_PREFIX, intents=intents, help_command=None)


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_counts (
                user_id INTEGER PRIMARY KEY,
                username TEXT NOT NULL,
                count INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS counted_messages (
                message_id INTEGER PRIMARY KEY,
                user_id INTEGER NOT NULL,
                image_count INTEGER NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        conn.commit()


def reset_all_data() -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM counted_messages")
        conn.execute("DELETE FROM user_counts")
        conn.commit()


def is_image_attachment(attachment: discord.Attachment) -> bool:
    if attachment.content_type and attachment.content_type.startswith("image/"):
        return True

    filename = attachment.filename.lower()
    image_exts = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff", ".heic")
    return filename.endswith(image_exts)


def count_images_in_message(message: discord.Message) -> int:
    return sum(1 for attachment in message.attachments if is_image_attachment(attachment))


def was_message_counted(message_id: int) -> bool:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM counted_messages WHERE message_id = ?",
            (message_id,)
        ).fetchone()
        return row is not None


def add_images_for_user(user: discord.abc.User, image_count: int, message_id: int) -> None:
    username = user.name

    with get_conn() as conn:
        conn.execute(
            "INSERT INTO counted_messages (message_id, user_id, image_count) VALUES (?, ?, ?)",
            (message_id, user.id, image_count)
        )
        conn.execute(
            """
            INSERT INTO user_counts (user_id, username, count)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                count = count + excluded.count,
                updated_at = CURRENT_TIMESTAMP
            """,
            (user.id, username, image_count)
        )
        conn.commit()


def subtract_images_for_user(user_id: int, image_count: int) -> None:
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE user_counts
            SET count = CASE WHEN count - ? < 0 THEN 0 ELSE count - ? END,
                updated_at = CURRENT_TIMESTAMP
            WHERE user_id = ?
            """,
            (image_count, image_count, user_id)
        )
        conn.execute(
            "DELETE FROM user_counts WHERE user_id = ? AND count <= 0",
            (user_id,)
        )
        conn.commit()


def remove_counted_message(message_id: int) -> Optional[sqlite3.Row]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT user_id, image_count FROM counted_messages WHERE message_id = ?",
            (message_id,)
        ).fetchone()

        if row is None:
            return None

        conn.execute("DELETE FROM counted_messages WHERE message_id = ?", (message_id,))
        conn.commit()
        return row


def fetch_top_users(limit: int = 10) -> List[sqlite3.Row]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT user_id, username, count
            FROM user_counts
            WHERE count > 0
            ORDER BY count DESC, updated_at ASC, username ASC
            LIMIT ?
            """,
            (limit,)
        ).fetchall()
        return list(rows)


def fetch_user_rank(user_id: int) -> Optional[sqlite3.Row]:
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT user_id, username, count,
                   ROW_NUMBER() OVER (
                       ORDER BY count DESC, updated_at ASC, username ASC
                   ) AS rank_pos
            FROM user_counts
            WHERE count > 0
            """
        ).fetchall()

        for row in rows:
            if row["user_id"] == user_id:
                return row
        return None


def build_leaderboard_embed(rows: List[sqlite3.Row]) -> discord.Embed:
    color = discord.Color.gold() if rows else discord.Color.dark_grey()

    embed = discord.Embed(
        title="🐋 WHITE SHARKS • ELITE IMAGE RANKING",
        description=(
            "━━━━━━━━━━━━━━━━━━━━━━\n"
            "📸 **Premium leaderboard poslatih slika**\n"
            "━━━━━━━━━━━━━━━━━━━━━━"
        ),
        color=color
    )

    if not rows:
        embed.add_field(
            name="📭 Lista je prazna",
            value="Još nema registrovanih slika.",
            inline=False
        )
        embed.set_footer(text="White Sharks Ranking System")
        return embed

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}

    top_user = rows[0]
    embed.add_field(
        name="👑 SHARK OF THE DAY",
        value=(
            f"**{top_user['username']}**\n"
            f"╰┈➤ 📸 Poslato slika: **{top_user['count']}**"
        ),
        inline=False
    )

    body = []
    for index, row in enumerate(rows, start=1):
        icon = medals.get(index, "🔹")

        if index == 1:
            body.append(
                f"{icon} **#{index} • {row['username']}**\n"
                f"┗━━ 📸 **{row['count']}** slika\n"
                f"┗━━ 🌟 Trenutni lider"
            )
        elif index == 2:
            body.append(
                f"{icon} **#{index} • {row['username']}**\n"
                f"┗━━ 📸 **{row['count']}** slika\n"
                f"┗━━ ⚔️ Glavni izazivač"
            )
        elif index == 3:
            body.append(
                f"{icon} **#{index} • {row['username']}**\n"
                f"┗━━ 📸 **{row['count']}** slika\n"
                f"┗━━ 🔥 U top 3"
            )
        else:
            body.append(
                f"{icon} **#{index} • {row['username']}**\n"
                f"┗━━ 📸 **{row['count']}** slika"
            )

    embed.add_field(
        name="🏅 RANG LISTA",
        value="\n━━━━━━━━━━━━━━━━━━━━━━\n".join(body),
        inline=False
    )

    total_images = sum(row["count"] for row in rows)
    total_players = len(rows)

    embed.add_field(
        name="📊 PREGLED",
        value=(
            f"👥 Broj igrača: **{total_players}**\n"
            f"🖼️ Ukupno slika: **{total_images}**"
        ),
        inline=False
    )

    embed.set_footer(text="⚡ White Sharks Elite Board • !lista | !rank | !rank @ime | !reset_lista")
    return embed


def build_leaderboard_embed(rows):
    embed = discord.Embed(
        title="🦈 WHITE SHARKS Nagradna Ranking",
        description="━━━━━━━━━━━━━━━━━━━━━━\n📸 **Nagradna Igra Leaderboard**\n━━━━━━━━━━━━━━━━━━━━━━",
        color=discord.Color.from_rgb(0, 191, 255)  # Shark blue
    )

    if not rows:
        embed.add_field(
            name="📭 Prazno",
            value="Još nema slika.",
            inline=False
        )
        return embed

    medals = {1: "👑", 2: "🥈", 3: "🥉"}

    text = ""

    for i, row in enumerate(rows, start=1):
        icon = medals.get(i, "🔹")

        if i == 1:
            text += (
                f"{icon} **#{i} — {row['username']}**\n"
                f"┗━━ 📸 **{row['count']}** slika\n"
                f"┗━━ 🦈 **LEADER**\n"
                f"━━━━━━━━━━━━━━━━━━\n"
            )
        elif i == 2:
            text += (
                f"{icon} **#{i} — {row['username']}**\n"
                f"┗━━ 📸 **{row['count']}** slika\n"
                f"┗━━ ⚔️ Challenger\n"
                f"━━━━━━━━━━━━━━━━━━\n"
            )
        elif i == 3:
            text += (
                f"{icon} **#{i} — {row['username']}**\n"
                f"┗━━ 📸 **{row['count']}** slika\n"
                f"┗━━ 🔥 Top 3\n"
                f"━━━━━━━━━━━━━━━━━━\n"
            )
        else:
            text += (
                f"{icon} **#{i} — {row['username']}**\n"
                f"┗━━ 📸 **{row['count']}** slika\n"
                f"━━━━━━━━━━━━━━━━━━\n"
            )

    embed.add_field(
        name="🏆 LEADERBOARD",
        value=text,
        inline=False
    )

    embed.set_footer(text="🦈 White Sharks System • !lista | !rank | !reset_lista")

    return embed


async def send_leaderboard(channel: discord.abc.Messageable) -> None:
    rows = fetch_top_users(TOP_N)
    embed = build_leaderboard_embed(rows)
    await channel.send(embed=embed)


@bot.event
async def on_ready() -> None:
    logger.info("Bot je prijavljen kao %s (%s)", bot.user, bot.user.id)


@bot.event
async def on_message(message: discord.Message) -> None:
    if message.author.bot:
        return

    if message.guild is None:
        await bot.process_commands(message)
        return

    if GUILD_ID and message.guild.id != GUILD_ID:
        await bot.process_commands(message)
        return

    if message.channel.id != TRACK_CHANNEL_ID:
        await bot.process_commands(message)
        return

    image_count = count_images_in_message(message)

    if image_count <= 0:
        await bot.process_commands(message)
        return

    if was_message_counted(message.id):
        await bot.process_commands(message)
        return

    add_images_for_user(message.author, image_count, message.id)

    logger.info(
        "Korisnik %s je poslao %s slika u poruci %s",
        message.author,
        image_count,
        message.id
    )

    await send_leaderboard(message.channel)
    await bot.process_commands(message)


@bot.event
async def on_message_delete(message: discord.Message) -> None:
    if message.guild is None:
        return

    if GUILD_ID and message.guild.id != GUILD_ID:
        return

    if message.channel.id != TRACK_CHANNEL_ID:
        return

    removed = remove_counted_message(message.id)
    if removed is None:
        return

    subtract_images_for_user(removed["user_id"], removed["image_count"])

    logger.info(
        "Obrisana poruka %s, oduzeto %s slika korisniku %s",
        message.id,
        removed["image_count"],
        removed["user_id"]
    )


@bot.command(name="lista")
async def lista_command(ctx: commands.Context) -> None:
    rows = fetch_top_users(TOP_N)
    embed = build_leaderboard_embed(rows)
    await ctx.send(embed=embed)


@bot.command(name="top")
async def top_command(ctx: commands.Context) -> None:
    rows = fetch_top_users(TOP_N)
    embed = build_leaderboard_embed(rows)
    await ctx.send(embed=embed)


@bot.command(name="rank")
async def rank_command(ctx: commands.Context, member: Optional[discord.Member] = None) -> None:
    member = member or ctx.author
    row = fetch_user_rank(member.id)

    if row is None:
        embed = discord.Embed(
            title="📭 Nema podataka",
            description=f"{member.mention} još nema evidentiranih slika.",
            color=discord.Color.red()
        )
        await ctx.send(embed=embed)
        return

    embed = build_rank_embed(row, member)
    await ctx.send(embed=embed)


@bot.command(name="reset_lista")
@commands.has_permissions(administrator=True)
async def reset_lista_command(ctx: commands.Context) -> None:
    reset_all_data()

    embed = discord.Embed(
        title="🧹 Lista resetovana",
        description="Sva evidencija slika je uspešno obrisana.",
        color=discord.Color.red()
    )
    await ctx.send(embed=embed)


@reset_lista_command.error
async def reset_lista_error(ctx: commands.Context, error: commands.CommandError) -> None:
    if isinstance(error, commands.MissingPermissions):
        embed = discord.Embed(
            title="❌ Nemaš dozvolu",
            description="Samo administrator može koristiti ovu komandu.",
            color=discord.Color.red()
        )
        await ctx.send(embed=embed)
        return
    raise error


if __name__ == "__main__":
    init_db()
    bot.run(TOKEN)