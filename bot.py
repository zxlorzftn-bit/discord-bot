# bot.py
import os
import json
import logging
import discord
from discord.ext import commands
import random
from datetime import datetime
from collections import defaultdict, deque
from dotenv import load_dotenv

load_dotenv()  # charge .env local (utile pour dev)

# -------- Configuration (depuis .env) --------
TOKEN = os.getenv("DISCORD_TOKEN")  # obligatoire
WELCOME_CHANNEL_ID = int(os.getenv("WELCOME_CHANNEL_ID", "1399733742599409744"))
WELCOME_ROLE_ID = int(os.getenv("WELCOME_ROLE_ID", "1399881705783033878"))
LOG_CHANNEL_ID = int(os.getenv("LOG_CHANNEL_ID", "1412134879134744666"))
ADMIN_MENTION_ID = int(os.getenv("LOG_MENTION_USER_ID", "1398784567946645545"))

VOICE_DATA_FILE = os.path.join(os.path.dirname(__file__), "voice_times.json")

# -------- Intents & Bot --------
intents = discord.Intents.all()
bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

# -------- State in memory --------
user_messages = {}
# start times for current voice sessions {user_id: datetime}
voice_session_start = {}
# total voice times in seconds persisted {str(user_id): seconds}
voice_totals = {}
# spam tracking + warnings
spam_tracker = defaultdict(lambda: deque(maxlen=5))
user_warnings = defaultdict(int)

# -------- Logging console --------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("discord-bot")

# -------- Persistence helpers --------
def load_voice_totals():
    global voice_totals
    try:
        if os.path.isfile(VOICE_DATA_FILE):
            with open(VOICE_DATA_FILE, "r", encoding="utf-8") as f:
                voice_totals = json.load(f)
                # ensure keys are strings and values are numbers
                voice_totals = {str(k): float(v) for k, v in voice_totals.items()}
                logger.info("Loaded voice totals (%d users)", len(voice_totals))
        else:
            voice_totals = {}
    except Exception as e:
        logger.exception("Erreur en chargeant %s : %s", VOICE_DATA_FILE, e)
        voice_totals = {}

def save_voice_totals():
    try:
        tmp = VOICE_DATA_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(voice_totals, f)
        os.replace(tmp, VOICE_DATA_FILE)
        logger.debug("Saved voice totals (%d users)", len(voice_totals))
    except Exception as e:
        logger.exception("Erreur en sauvegardant %s : %s", VOICE_DATA_FILE, e)

# -------- Utilitaire logs (utilise bot.get_channel globalement) --------
async def send_log(embed: discord.Embed, important: bool = False):
    channel = bot.get_channel(LOG_CHANNEL_ID) or discord.utils.get(bot.get_all_channels(), id=LOG_CHANNEL_ID)
    if not channel:
        logger.warning("Salon logs introuvable (ID: %s)", LOG_CHANNEL_ID)
        return
    try:
        if important:
            # mention admin puis embed
            await channel.send(f"<@{ADMIN_MENTION_ID}>", embed=embed)
        else:
            await channel.send(embed=embed)
    except Exception as e:
        logger.exception("Erreur en envoyant log: %s", e)

# -------- Events --------
@bot.event
async def on_ready():
    load_voice_totals()
    await bot.change_presence(status=discord.Status.online, activity=discord.Game("modérer le serveur 👮"))
    logger.info("✅ Connecté en tant que %s (id: %s)", bot.user, bot.user.id)

@bot.event
async def on_member_join(member: discord.Member):
    try:
        ch = bot.get_channel(WELCOME_CHANNEL_ID)
        role = member.guild.get_role(WELCOME_ROLE_ID)
        if ch:
            await ch.send(f"👋 Bienvenue {member.mention} ! Nous sommes maintenant {member.guild.member_count} 🎉")
        if role:
            await member.add_roles(role, reason="Rôle auto (welcome)")
    except Exception:
        logger.exception("Erreur on_member_join")

    embed = discord.Embed(title="📥 Nouveau membre",
                          description=f"{member.mention} a rejoint le serveur.",
                          color=discord.Color.green())
    embed.set_footer(text=f"ID: {member.id}")
    await send_log(embed)

@bot.event
async def on_member_remove(member: discord.Member):
    embed = discord.Embed(title="📤 Départ membre",
                          description=f"{member} a quitté le serveur.",
                          color=discord.Color.red())
    embed.set_footer(text=f"ID: {member.id}")
    await send_log(embed)

@bot.event
async def on_message(message: discord.Message):
    try:
        if message.author.bot:
            return

        user_id = message.author.id
        channel = message.channel

        # anti-spam history
        spam_tracker[user_id].append(message)

        # detect spam : 3 messages in <5s
        if len(spam_tracker[user_id]) >= 3:
            first = spam_tracker[user_id][0]
            last = spam_tracker[user_id][-1]
            if (last.created_at - first.created_at).total_seconds() < 5:
                to_delete = list(spam_tracker[user_id])[:-1]
                try:
                    # bulk delete accepts Message objects
                    await channel.delete_messages(to_delete)
                except Exception:
                    for msg in to_delete:
                        try:
                            await msg.delete()
                        except Exception:
                            pass

                await channel.send(f"{message.author.mention}, arrête de spam ⚠️", delete_after=5)

                user_warnings[user_id] += 1
                spam_tracker[user_id].clear()

                # log warning
                embed = discord.Embed(title="⚠️ Avertissement spam",
                                      description=f"{message.author.mention} a reçu un avertissement pour spam.",
                                      color=discord.Color.orange())
                embed.add_field(name="Total avertissements", value=str(user_warnings[user_id]))
                await send_log(embed, important=True)

                # kick if >=3 warnings
                if user_warnings[user_id] >= 3:
                    try:
                        await message.author.kick(reason="Spam excessif")
                        await channel.send(f"👢 {message.author} a été expulsé pour spam.")
                        embed = discord.Embed(title="👢 Expulsion automatique",
                                              description=f"{message.author} a été expulsé pour spam excessif.",
                                              color=discord.Color.red())
                        await send_log(embed, important=True)
                    except discord.Forbidden:
                        await channel.send("❌ Je n'ai pas la permission de kick ce membre.")
        # count messages for stats
        user_messages[user_id] = user_messages.get(user_id, 0) + 1

    except Exception:
        logger.exception("Erreur dans on_message")
    finally:
        await bot.process_commands(message)

@bot.event
async def on_voice_state_update(member, before, after):
    try:
        now = datetime.utcnow()

        # joined a voice channel
        if (before.channel is None) and (after.channel is not None):
            voice_session_start[member.id] = now
            embed = discord.Embed(title="🎙️ Connexion vocale",
                                  description=f"{member.mention} a rejoint **{after.channel.name}**",
                                  color=discord.Color.blue())
            await send_log(embed)

        # left a voice channel
        elif (before.channel is not None) and (after.channel is None):
            start = voice_session_start.pop(member.id, None)
            if start:
                time_spent = (now - start).total_seconds()
                voice_totals[str(member.id)] = voice_totals.get(str(member.id), 0.0) + time_spent
                save_voice_totals()
            embed = discord.Embed(title="🔇 Déconnexion vocale",
                                  description=f"{member.mention} a quitté **{before.channel.name}**",
                                  color=discord.Color.dark_blue())
            if start:
                embed.add_field(name="Durée session", value=f"{round(time_spent/60,2)} minutes", inline=False)
            await send_log(embed)

        # switched voice channels (A -> B)
        elif (before.channel is not None) and (after.channel is not None) and (before.channel.id != after.channel.id):
            # count time from previous channel
            start = voice_session_start.get(member.id)
            if start:
                time_spent = (now - start).total_seconds()
                voice_totals[str(member.id)] = voice_totals.get(str(member.id), 0.0) + time_spent
            # set new start time
            voice_session_start[member.id] = now
            save_voice_totals()
            embed = discord.Embed(title="🔁 Chang. vocal",
                                  description=f"{member.mention} a changé {before.channel.name} → {after.channel.name}",
                                  color=discord.Color.blurple())
            if start:
                embed.add_field(name="Durée précédent", value=f"{round(time_spent/60,2)} minutes", inline=False)
            await send_log(embed)

    except Exception:
        logger.exception("Erreur dans on_voice_state_update")

# -------- Commands & moderation (kept from your code) --------
@bot.command()
async def stats(ctx, member: discord.Member = None):
    member = member or ctx.author
    msg_count = user_messages.get(member.id, 0)
    # total voice time from persistence + active session if present
    total_seconds = voice_totals.get(str(member.id), 0.0)
    if member.id in voice_session_start:
        total_seconds += (datetime.utcnow() - voice_session_start[member.id]).total_seconds()
    voice_hours = round(total_seconds / 3600, 2)

    embed = discord.Embed(title=f"📊 Stats de {member}", color=discord.Color.blue())
    embed.add_field(name="💬 Messages envoyés", value=msg_count, inline=False)
    embed.add_field(name="🎙️ Temps en vocal", value=f"{voice_hours} heures", inline=False)
    embed.add_field(name="📅 Compte créé le", value=member.created_at.strftime("%d/%m/%Y"), inline=False)
    embed.add_field(name="📥 Arrivé sur le serveur le", value=member.joined_at.strftime("%d/%m/%Y"), inline=False)
    await ctx.send(embed=embed)

@bot.command()
@commands.has_permissions(kick_members=True)
async def kick(ctx, member: discord.Member, *, reason=None):
    try:
        await member.kick(reason=reason)
        await ctx.send(f"👢 {member.mention} expulsé !")
        embed = discord.Embed(title="👢 Expulsion",
                              description=f"{member} a été expulsé par {ctx.author.mention}",
                              color=discord.Color.red())
        if reason:
            embed.add_field(name="Raison", value=reason, inline=False)
        await send_log(embed, important=True)
    except Exception:
        logger.exception("Erreur dans kick")
        await ctx.send("❌ Échec de l'expulsion.")

@bot.command()
@commands.has_permissions(ban_members=True)
async def ban(ctx, member: discord.Member, *, reason=None):
    try:
        await member.ban(reason=reason)
        await ctx.send(f"⛔ {member.mention} banni !")
        embed = discord.Embed(title="⛔ Bannissement",
                              description=f"{member} a été banni par {ctx.author.mention}",
                              color=discord.Color.dark_red())
        if reason:
            embed.add_field(name="Raison", value=reason, inline=False)
        await send_log(embed, important=True)
    except Exception:
        logger.exception("Erreur dans ban")
        await ctx.send("❌ Échec du ban.")

@bot.command()
@commands.has_permissions(manage_messages=True)
async def clear(ctx, amount: int):
    try:
        await ctx.channel.purge(limit=amount)
        await ctx.send(f"🧹 {amount} messages supprimés", delete_after=5)
        embed = discord.Embed(title="🧹 Nettoyage",
                              description=f"{ctx.author.mention} a supprimé {amount} messages dans {ctx.channel.mention}",
                              color=discord.Color.orange())
        await send_log(embed, important=True)
    except Exception:
        logger.exception("Erreur dans clear")
        await ctx.send("❌ Échec de purge.")

# Fun commands
@bot.command()
async def ping(ctx):
    await ctx.send("🏓 Pong !")

@bot.command()
async def dice(ctx):
    await ctx.send(f"🎲 Résultat : {random.randint(1,6)}")

@bot.command()
async def coinflip(ctx):
    await ctx.send(f"🪙 {random.choice(['Pile','Face'])}")

# -------- Run (secure: require TOKEN via env) --------
def main():
    if not TOKEN:
        logger.error("DISCORD_TOKEN absent. Crée un fichier .env avec DISCORD_TOKEN=ton_token")
        raise RuntimeError("La variable d'environnement DISCORD_TOKEN est absente.")
    bot.run(TOKEN)

if __name__ == "__main__":
    main()
