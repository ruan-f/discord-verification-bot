import discord
from discord.ext import commands
import logging
from dotenv import load_dotenv
import os
import random
from email.mime.text import MIMEText
from datetime import datetime, timezone, timedelta
import json
import requests
import threading
import shutil
import sqlite3


file_lock = threading.Lock()
load_dotenv()
token = os.getenv('DISCORD_TOKEN')
email_user = os.getenv('EMAIL')
email_pass = os.getenv('EMAIL_PASS')

handler = logging.FileHandler(filename='discord.log', encoding='utf-8', mode='w')
intents = discord.Intents.default()
intents.message_content = True
intents.members = True

DB_FILE = 'verifications.db'

def init_db():
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    # Table for verified users
    c.execute('''
        CREATE TABLE IF NOT EXISTS verified_users (
            user_id INTEGER PRIMARY KEY,
            email TEXT NOT NULL,
            university TEXT NOT NULL
        )
    ''')

    # Table for pending verifications
    c.execute('''
        CREATE TABLE IF NOT EXISTS pending_codes (
            user_id INTEGER PRIMARY KEY,
            code TEXT NOT NULL,
            email TEXT NOT NULL,
            university TEXT NOT NULL,
            expires_at TEXT NOT NULL
        )
    ''')

    conn.commit()
    conn.close()

init_db()

bot = commands.Bot(command_prefix='/', intents=intents)

def get_verified_user(user_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('SELECT email, university FROM verified_users WHERE user_id = ?', (user_id,))
    row = c.fetchone()
    conn.close()
    return {'email': row[0], 'university': row[1]} if row else None

def add_verified_user(user_id, email, university):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('REPLACE INTO verified_users (user_id, email, university) VALUES (?, ?, ?)',
              (user_id, email, university))
    conn.commit()
    conn.close()

def remove_verified_user(user_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('DELETE FROM verified_users WHERE user_id = ?', (user_id,))
    conn.commit()
    conn.close()

def set_verification_code(user_id, code, email, university, expires_at):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('''
        REPLACE INTO pending_codes (user_id, code, email, university, expires_at)
        VALUES (?, ?, ?, ?, ?)
    ''', (user_id, code, email, university, expires_at.isoformat()))
    conn.commit()
    conn.close()


def get_verification_code(user_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('SELECT code, email, university, expires_at FROM pending_codes WHERE user_id = ?', (user_id,))
    row = c.fetchone()
    conn.close()
    return {
        'code': row[0],
        'email': row[1],
        'university': row[2],
        'expires': datetime.fromisoformat(row[3])
    } if row else None

def delete_verification_code(user_id):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()
    c.execute('DELETE FROM pending_codes WHERE user_id = ?', (user_id,))
    conn.commit()
    conn.close()

with open('universities.json', 'r', encoding='utf-8') as f:
    university_data = json.load(f)
    

domain_map = {}
for uni in university_data:
    for domain in uni.get('domains', []):
        domain_map[domain.lower()] = uni.get('name', 'Unknown University')

def generate_code():
    return str(random.randint(100000, 999999))


def send_verification_email(to_email, code):
    api_key = os.getenv('MAILGUN_API_KEY')
    domain = os.getenv('MAILGUN_DOMAIN')

    if not api_key or not domain:
        print("❌ Missing Mailgun credentials.")
        return

    response = requests.post(
        f"https://api.mailgun.net/v3/{domain}/messages",
        auth=("api", api_key),
        data={
            "from": f"Engineering Launchpad <verify@{domain}>",
            "to": [to_email],
            "subject": "Engineering Launchpad Verification Code",
            "text": f"Hi there,\n\nYour Engineering Launchpad Discord verification code is: {code}\n\nThis code was requested recently to verify your account on the Engineering Launchpad Discord server.\n\nIf you did not request this, you can safely ignore this email.\n\nBest regards,\nEngineering Launchpad Team"
        }
    )

    if response.status_code == 200:
        print(f"✅ Email sent to {to_email}")
    else:
        print(f"❌ Mailgun failed: {response.status_code} - {response.text}")

def get_university(email):
    email_domain = email.split('@')[-1].lower()
    for domain, university in domain_map.items():
        if domain in email_domain:
            return university
    return None

@bot.event
async def on_ready():
    print(f"Hello World, {bot.user.name}")

@bot.command()
@commands.cooldown(rate=3, per=60, type=commands.BucketType.user)
async def verify(ctx, email: str):
    if get_verification_code(ctx.author.id):
        delete_verification_code(ctx.author.id)
    
    if get_verified_user(ctx.author.id):
        await ctx.send("You are already verified. Use /unverify first if you wish to verify a different email.")
        return

    if '@' not in email:
        await ctx.send("Invalid email address.")
        return
    
    university = get_university(email)
    if university is None:
        await ctx.send("Email domain is not recognized as a valid university.")
        return

    code = generate_code()
    university = get_university(email)
    expires = datetime.now(timezone.utc) + timedelta(minutes=10)

    code = generate_code()
    expires = datetime.now(timezone.utc) + timedelta(minutes=10)

    set_verification_code(ctx.author.id, code, email, university, expires)
    send_verification_email(email, code)

    await ctx.send(f"A verification code has been sent to {email}. If you don't see in in your inbox, please refer to the pinned comment. Use /verifycode <code> to complete verification.")

@verify.error
async def verify_error(ctx, error):
    if isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"⏳ You must wait {round(error.retry_after)} seconds before trying again.")

@bot.command()
@commands.cooldown(rate=3, per=60, type=commands.BucketType.user)
async def verifycode(ctx, input_code: str):
    try:
        data = get_verification_code(ctx.author.id)

        if not data:
            await ctx.send("No verification in progress. Use /verify <email> first.")
            return

        if datetime.now(timezone.utc) > data['expires']:
            await ctx.send("Verification code expired. Please try again.")
            delete_verification_code(ctx.author.id)
            return

        if data['code'] != input_code:
            await ctx.send("Invalid code. Please try again.")
            return

        add_verified_user(ctx.author.id, data['email'], data['university'])
        delete_verification_code(ctx.author.id)

        role = discord.utils.get(ctx.guild.roles, name='🎓 Verified Student')
        if role:
            await ctx.author.add_roles(role)

        
        if data['university']:
            try:
                university = data['university']
                suffix = f" | {university}"
                max_length = 32
                allowed_base_length = max_length - len(suffix)
                base = ctx.author.display_name[:allowed_base_length]
                nick1 = f"{base}{suffix}"

                await ctx.author.edit(nick=nick1)
                print(f"✅ Nickname changed to: {nick1}")
            except discord.Forbidden:
                print("❌ Missing permission to change nickname.")
            except discord.HTTPException as e:
                print(f"❌ Failed to change nickname: {e}")
            except Exception as e:
                print(f"❌ Unexpected error changing nickname: {e}")

        await ctx.send(f"You are now verified at {data['university']}!")
        print(f"Sent verification confirmation to {ctx.author.name}")

    except Exception as e:
        print(f"Unhandled error in /verifycode: {e}")
        await ctx.send("Something went wrong during verification.")

@verifycode.error
async def verify_error(ctx, error):
    if isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"⏳ You must wait {round(error.retry_after)} seconds before trying again.")

@bot.command()
@commands.cooldown(rate=3, per=60, type=commands.BucketType.user)
async def unverify(ctx):
    if not get_verified_user(ctx.author.id):
        await ctx.send("You are not currently verified.")
        return

    remove_verified_user(ctx.author.id)

    role = discord.utils.get(ctx.guild.roles, name='🎓 Verified Student')
    if role:
        try:
            await ctx.author.remove_roles(role)
            print(f"✅ Removed role from {ctx.author.name}")
        except discord.Forbidden:
            print(f"❌ Missing permission to remove role from {ctx.author.name}")
        except Exception as e:
            print(f"❌ Error removing role from {ctx.author.name}: {e}")

    try:
        await ctx.author.edit(nick=None)
        print(f"✅ Nickname reset for {ctx.author.name}")
    except discord.Forbidden:
        print("❌ Missing permission to reset nickname.")
    except discord.HTTPException as e:
        print(f"❌ Failed to reset nickname: {e}")

    await ctx.send("You have been unverified and your role has been removed.")

@unverify.error
async def verify_error(ctx, error):
    if isinstance(error, commands.CommandOnCooldown):
        await ctx.send(f"⏳ You must wait {round(error.retry_after)} seconds before trying again.")

@bot.command()
@commands.has_permissions(administrator=True)
@commands.has_role("Moderator")
async def adduniversity(ctx, domain: str, *, university: str):
    domain = domain.lower()
    updated = False

    # Load existing university data
    try:
        with open('universities.json', 'r', encoding='utf-8') as f:
            university_data = json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        university_data = []

    # Look for matching university name
    for entry in university_data:
        if entry["name"].lower() == university.lower():
            if domain.lower() not in [d.lower() for d in entry["domains"]]:
                entry["domains"].append(domain)
                updated = True
            break
    else:
        # No existing university found, create new
        new_entry = {
            "name": university,
            "domains": [domain],
            "web_pages": [],
            "country": "Unknown",
            "alpha_two_code": "XX",
            "state-province": None
        } 
        university_data.append(new_entry)
        updated = True

    if updated:
        # Save changes to file
        try:
            with open('universities.json', 'w', encoding='utf-8') as f:
                json.dump(university_data, f, indent=4)
                f.flush()
                os.fsync(f.fileno())
                print("✅ Saved to:", os.path.abspath('universities.json'))
        except Exception as e:
            print(f"❌ Failed to save universities.json: {e}")
            await ctx.send("⚠️ Failed to write to file. Check permissions.")
            return

        # Update in-memory map
        domain_map[domain] = university
        await ctx.send(f"✅ Added domain `{domain}` under **{university}**.")
    else:
        await ctx.send(f"⚠️ Domain `{domain}` is already registered under **{university}**.")

@bot.command(name="admin_getuser")
@commands.has_permissions(administrator=True)
@commands.has_role("Moderator")
async def admin_getuser(ctx, member: discord.Member):
    try:
        verified = get_verified_user(member.id)
        if verified:
            await ctx.send(
                f"✅ **{member.display_name}** is verified:\n"
                f"- Email: `{verified['email']}`\n"
                f"- University: {verified['university']}"
            )
            return

        pending = get_verification_code(member.id)
        if pending:
            expires_in = int((pending['expires'] - datetime.now(timezone.utc)).total_seconds() // 60)
            await ctx.send(
                f"🕒 **{member.display_name}** has a pending verification:\n"
                f"- Email: `{pending['email']}`\n"
                f"- University: {pending['university']}\n"
                f"- Expires in: {expires_in} minutes"
            )
            return

        await ctx.send(f"❌ **{member.display_name}** is not verified and has no pending code.")

    except Exception as e:
        print(f"[ERROR] admin_getuser failed: {e}")
        await ctx.send("⚠️ Something went wrong. Check console logs.")


@bot.command()
@commands.has_permissions(administrator=True)
@commands.has_role("Moderator")
async def admin_removeuser(ctx, member: discord.Member):
    if not get_verified_user(member.id):
        await ctx.send(f"❌ {member.display_name} is not verified.")
        return

    remove_verified_user(member.id)

    role = discord.utils.get(ctx.guild.roles, name='🎓 Verified Student')
    if role:
        try:
            await member.remove_roles(role)
        except discord.Forbidden:
            await ctx.send("⚠️ I lack permissions to remove roles.")
        except Exception as e:
            print(f"Error removing role: {e}")

    try:
        await member.edit(nick=None)
    except discord.Forbidden:
        await ctx.send("⚠️ I lack permissions to change nicknames.")
    except Exception as e:
        print(f"Error resetting nickname: {e}")

    await ctx.send(f"✅ {member.display_name} has been force-unverified.")


@bot.command()
@commands.has_permissions(administrator=True)
@commands.has_role("Moderator")
async def admin_stats(ctx):
    conn = sqlite3.connect(DB_FILE)
    c = conn.cursor()

    # Count verified users
    c.execute('SELECT COUNT(*) FROM verified_users')
    verified_count = c.fetchone()[0]

    # Count pending verifications
    c.execute('SELECT COUNT(*) FROM pending_codes')
    pending_count = c.fetchone()[0]

    # Count how many are expired
    now = datetime.now(timezone.utc).isoformat()
    c.execute('SELECT COUNT(*) FROM pending_codes WHERE expires_at < ?', (now,))
    expired_count = c.fetchone()[0]

    conn.close()

    await ctx.send(
        f"📊 **Verification Stats**\n"
        f"- Verified users: {verified_count}\n"
        f"- Pending verifications: {pending_count}\n"
    )



bot.run(token, log_handler=handler, log_level=logging.DEBUG)
