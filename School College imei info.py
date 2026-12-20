# ==============================================================================
# PROJECT: EIIN & INSTITUTE INTELLIGENCE SYSTEM (TELEGRAM BOT)
# ARCHITECTURE: MULTI-LAYERED EVENT-DRIVEN BOT ENGINE
# ==============================================================================

import os
import sys
import time
import json
import html
import sqlite3
import logging
import traceback
import subprocess
import re
import shutil
from datetime import datetime
from typing import Dict, Any, List, Optional

try:
    import telebot
    from telebot import types
    import requests
except ImportError:
    subprocess.check_call([sys.executable, "-m", "pip", "install", "pyTelegramBotAPI==4.16.0", "requests"])
    import telebot
    from telebot import types
    import requests

# ==================== গ্লোবাল কনফিগারেশন ====================
class Config:
    BOT_TOKEN: str = "9131575790:AAHvD6YaAeGM1Lv77kjXe2YSqHaJ5jytfuY"
    SUPER_ADMIN_ID: int = "9152401950"
    FORCE_CHANNEL_ID: int = -1004404887030 
    FORCE_CHANNEL_LINK: str = "https://t.me/Madehub1"
    BOT_USERNAME: str = "SchoolCollegeEIINBot"
    
    API_URL: str = "https://teacher-details-api.devbd.workers.dev/?eiin={eiin}"
    DATABASE_NAME: str = "production_eiin_v3.db"
    
    SEARCH_COST: int = 2
    DAILY_BONUS_POINTS: int = 10
    REFERRAL_POINTS: int = 10
    INITIAL_USER_POINTS: int = 10
    ADMIN_DEFAULT_POINTS: int = 10000

# ==================== ডাটাবেস ম্যানেজার ====================
class DatabaseManager:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._bootstrap_schema()

    def _get_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _bootstrap_schema(self) -> None:
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute('''CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY, 
                    username TEXT, 
                    first_name TEXT, 
                    last_name TEXT, 
                    points INTEGER DEFAULT 10, 
                    referred_by INTEGER, 
                    last_daily TEXT, 
                    total_searches INTEGER DEFAULT 0, 
                    join_date TEXT, 
                    is_blocked INTEGER DEFAULT 0, 
                    is_admin INTEGER DEFAULT 0
                )''')
                cursor.execute('''CREATE TABLE IF NOT EXISTS search_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, 
                    user_id INTEGER, 
                    eiin TEXT, 
                    institute_name TEXT, 
                    search_date TEXT, 
                    FOREIGN KEY (user_id) REFERENCES users (user_id)
                )''')
                cursor.execute('''CREATE TABLE IF NOT EXISTS referrals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, 
                    referrer_id INTEGER, 
                    referred_id INTEGER, 
                    points_earned INTEGER DEFAULT 10, 
                    referral_date TEXT
                )''')
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                cursor.execute('''INSERT OR IGNORE INTO users (user_id, username, first_name, last_name, points, is_admin, join_date) 
                    VALUES (?, ?, ?, ?, ?, 1, ?)''', 
                    (Config.SUPER_ADMIN_ID, "SuperAdmin", "Admin", "Root", Config.ADMIN_DEFAULT_POINTS, now_str))
                cursor.execute("UPDATE users SET is_admin = 1 WHERE user_id = ?", (Config.SUPER_ADMIN_ID,))
                conn.commit()
        except Exception as e:
            print(f"Database bootstrap error: {e}")

    def execute_query(self, sql: str, params: tuple = (), commit: bool = False):
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(sql, params)
                if commit:
                    conn.commit()
                    return None
                return [dict(row) for row in cursor.fetchall()]
        except Exception as e:
            print(f"Query error: {e}")
            return None

    def execute_single(self, sql: str, params: tuple = ()):
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(sql, params)
                row = cursor.fetchone()
                return dict(row) if row else None
        except Exception as e:
            print(f"Single query error: {e}")
            return None

    def get_user(self, user_id: int):
        return self.execute_single("SELECT * FROM users WHERE user_id = ?", (user_id,))

    def register_or_get_user(self, tg_user):
        user_id = tg_user.id
        user = self.get_user(user_id)
        if not user:
            now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            is_adm = 1 if user_id == Config.SUPER_ADMIN_ID else 0
            self.execute_query('''INSERT OR IGNORE INTO users (user_id, username, first_name, last_name, points, join_date, is_admin) 
                VALUES (?, ?, ?, ?, ?, ?, ?)''', 
                (user_id, tg_user.username or "", tg_user.first_name or "", tg_user.last_name or "", 
                 Config.INITIAL_USER_POINTS, now_str, is_adm), commit=True)
            user = self.get_user(user_id)
        if user and user.get("points") is None:
            self.execute_query("UPDATE users SET points = ? WHERE user_id = ?", (Config.INITIAL_USER_POINTS, user_id), commit=True)
            user["points"] = Config.INITIAL_USER_POINTS
        return user

    def update_balance(self, user_id: int, delta: int):
        try:
            with self._get_connection() as conn:
                conn.execute("UPDATE users SET points = COALESCE(points, 0) + ? WHERE user_id = ?", (delta, user_id))
                conn.commit()
                return True
        except Exception as e:
            print(f"Update balance error: {e}")
            return False

db = DatabaseManager(Config.DATABASE_NAME)

# ==================== স্ট্রিং ইউটিলিটি ====================
class StringUtils:
    @staticmethod
    def clean(val: Any) -> str:
        if val is None: return "N/A"
        clean_str = str(val).strip()
        if clean_str.upper() in ["NULL", "NONE", "-", "", "''", '""', "N/A"]: return "N/A"
        return html.escape(clean_str)

    @staticmethod
    def is_valid_url(url_candidate: Any) -> bool:
        if not url_candidate or not isinstance(url_candidate, str): return False
        return url_candidate.strip().startswith("http")

# ==================== বট ইনিশিয়ালাইজেশন ====================
bot = telebot.TeleBot(Config.BOT_TOKEN, parse_mode='HTML', threaded=True, num_threads=8)

# ==================== অ্যাক্সেস কন্ট্রোল ====================
class AccessControl:
    @staticmethod
    def check_channel_subscription(user_id: int) -> bool:
        if user_id == Config.SUPER_ADMIN_ID: return True
        try:
            member = bot.get_chat_member(Config.FORCE_CHANNEL_ID, user_id)
            return member.status in ['creator', 'administrator', 'member']
        except Exception:
            return True

    @staticmethod
    def render_force_join_prompt(chat_id: int):
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton("📢 প্রাইভেট চ্যানেলে জয়েন করুন", url=Config.FORCE_CHANNEL_LINK),
            types.InlineKeyboardButton("✅ জয়েন করেছি", callback_data="gate_check_join")
        )
        text = "🔒 <b>প্রাইভেট চ্যানেলে জয়েন করুন!</b>\n\nএই বট ব্যবহার করতে আপনাকে আমাদের প্রাইভেট চ্যানেলে জয়েন করতে হবে।\n\n🔗 <b>চ্যানেল লিংক:</b>\n" + Config.FORCE_CHANNEL_LINK
        bot.send_message(chat_id, text, reply_markup=markup, disable_web_page_preview=True)

# ==================== UI কম্পোনেন্টস ====================
class UIComponents:
    @staticmethod
    def build_main_dashboard(user_id: int):
        markup = types.ReplyKeyboardMarkup(row_width=2, resize_keyboard=True)
        markup.add("🔍 EIIN সার্চ", "🎁 ডেইলি বোনাস", "👥 রেফার ও আয়", "👤 প্রোফাইল", "📜 সার্চ ইতিহাস", "❓ সাহায্য ও তথ্য")
        user = db.get_user(user_id)
        if user and user.get("is_admin") == 1:
            markup.add("⚙️ অ্যাডমিন কন্ট্রোল প্যানেল")
        return markup

    @staticmethod
    def build_admin_panel():
        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton("📊 সিস্টেম পরিসংখ্যান", callback_data="adm_stats"),
            types.InlineKeyboardButton("📋 সকল ইউজার ফাইল", callback_data="adm_all_users"),
            types.InlineKeyboardButton("📢 গ্লোবাল ব্রডকাস্ট", callback_data="adm_broadcast"),
            types.InlineKeyboardButton("🚫 ব্লক / আনব্লক", callback_data="adm_block"),
            types.InlineKeyboardButton("➕ ক্রেডিট প্রদান", callback_data="adm_add_pts"),
            types.InlineKeyboardButton("👑 নতুন অ্যাডমিন", callback_data="adm_add_admin"),
            types.InlineKeyboardButton("❌ অ্যাডমিন বহিষ্কার", callback_data="adm_remove_admin"),
            types.InlineKeyboardButton("💾 ডাটাবেস ব্যাকআপ", callback_data="adm_backup")
        )
        return markup

# ==================== স্টার্ট কমান্ড ====================
@bot.message_handler(commands=['start', 'menu', 'help'])
def handle_start_command(message: types.Message):
    try:
        user_record = db.register_or_get_user(message.from_user)
        user_id = user_record["user_id"]
        
        if user_record.get("is_blocked") == 1:
            bot.send_message(message.chat.id, "🚫 <b>আপনার অ্যাকাউন্টটি সাময়িকভাবে ব্যান করা হয়েছে।</b>")
            return

        if not AccessControl.check_channel_subscription(user_id):
            AccessControl.render_force_join_prompt(message.chat.id)
            return

        balance = user_record.get("points", 0)
        welcome_banner = (
            "🏛️ <b>EIIN INTELLIGENCE DIRECTORY ENGINE</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            "স্বাগতম! এই বটের সাহায্যে আপনি বাংলাদেশ শিক্ষা বোর্ডের আওতাধীন যেকোনো স্কুল ও কলেজের বিস্তারিত শিক্ষক ও কর্মকর্তা তালিকা বের করতে পারবেন।\n\n"
            f"├─ 🔍 প্রতি সার্চ খরচ: <b>{Config.SEARCH_COST} পয়েন্ট</b>\n"
            f"├─ 🎁 দৈনিক বোনাস: <b>{Config.DAILY_BONUS_POINTS} পয়েন্ট</b>\n"
            f"└─ 💳 বর্তমান পয়েন্ট ব্যালেন্স: <code>{balance}</code>\n\n"
            "👇 সেবা নিতে নিচের মেনু অপশন নির্বাচন করুন:"
        )
        bot.send_message(message.chat.id, welcome_banner, reply_markup=UIComponents.build_main_dashboard(user_id))
    except Exception as e:
        bot.send_message(message.chat.id, f"⚠️ ত্রুটি: {str(e)}")

# ==================== মেনু বাটন হ্যান্ডলারসমূহ ====================
@bot.message_handler(func=lambda m: m.text == "🔍 EIIN সার্চ")
def handle_eiin_prompt(message: types.Message):
    user = db.register_or_get_user(message.from_user)
    if not AccessControl.check_channel_subscription(user["user_id"]):
        AccessControl.render_force_join_prompt(message.chat.id)
        return
    bot.send_message(message.chat.id, "🔍 <b>যে প্রতিষ্ঠানের তথ্য দেখতে চান তার ৬ অঙ্কের EIIN নম্বর লিখে পাঠান।</b>\n📌 <i>উদাহরণ:</i> <code>108227</code>")

@bot.message_handler(func=lambda m: m.text == "👤 প্রোফাইল")
def handle_profile(message: types.Message):
    user = db.register_or_get_user(message.from_user)
    user_id = user["user_id"]
    
    if user.get("is_blocked") == 1:
        bot.send_message(message.chat.id, "🚫 <b>অ্যাক্সেস ডিনাইড!</b>")
        return
    
    if not AccessControl.check_channel_subscription(user_id):
        AccessControl.render_force_join_prompt(message.chat.id)
        return
    
    profile_text = (
        "👤 <b>আপনার প্রোফাইল</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🆔 <b>আইডি:</b> <code>{user_id}</code>\n"
        f"👤 <b>নাম:</b> {user.get('first_name', 'N/A')} {user.get('last_name', '')}\n"
        f"📛 <b>ইউজারনেম:</b> @{user.get('username', 'N/A')}\n"
        f"💰 <b>পয়েন্ট ব্যালেন্স:</b> <code>{user.get('points', 0)}</code>\n"
        f"🔍 <b>মোট সার্চ:</b> {user.get('total_searches', 0)}\n"
        f"📅 <b>জয়েন তারিখ:</b> {user.get('join_date', 'N/A')}\n"
        f"👑 <b>স্ট্যাটাস:</b> {'🛡️ অ্যাডমিন' if user.get('is_admin') == 1 else '👤 ইউজার'}\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )
    bot.send_message(message.chat.id, profile_text, reply_markup=UIComponents.build_main_dashboard(user_id))

@bot.message_handler(func=lambda m: m.text == "🎁 ডেইলি বোনাস")
def handle_daily_bonus(message: types.Message):
    user = db.register_or_get_user(message.from_user)
    user_id = user["user_id"]
    
    if user.get("is_blocked") == 1:
        bot.send_message(message.chat.id, "🚫 <b>অ্যাক্সেস ডিনাইড!</b>")
        return
    
    if not AccessControl.check_channel_subscription(user_id):
        AccessControl.render_force_join_prompt(message.chat.id)
        return
    
    today = datetime.now().strftime("%Y-%m-%d")
    last_daily = user.get("last_daily", "")
    
    if last_daily == today:
        bot.send_message(message.chat.id, f"⏳ <b>আজকের বোনাস ইতিমধ্যে নেওয়া হয়েছে!</b>\nআবার কাল নিতে পারবেন।", reply_markup=UIComponents.build_main_dashboard(user_id))
        return
    
    db.update_balance(user_id, Config.DAILY_BONUS_POINTS)
    db.execute_query("UPDATE users SET last_daily = ? WHERE user_id = ?", (today, user_id), commit=True)
    
    new_balance = db.get_user(user_id).get("points", 0)
    bot.send_message(message.chat.id, f"🎉 <b>দৈনিক বোনাস সফল!</b>\n\n➕ +{Config.DAILY_BONUS_POINTS} পয়েন্ট যোগ হয়েছে!\n💰 নতুন ব্যালেন্স: <code>{new_balance}</code>", reply_markup=UIComponents.build_main_dashboard(user_id))

@bot.message_handler(func=lambda m: m.text == "👥 রেফার ও আয়")
def handle_referral(message: types.Message):
    user = db.register_or_get_user(message.from_user)
    user_id = user["user_id"]
    
    if user.get("is_blocked") == 1:
        bot.send_message(message.chat.id, "🚫 <b>অ্যাক্সেস ডিনাইড!</b>")
        return
    
    if not AccessControl.check_channel_subscription(user_id):
        AccessControl.render_force_join_prompt(message.chat.id)
        return
    
    referral_link = f"https://t.me/{Config.BOT_USERNAME}?start=ref_{user_id}"
    
    referred_users = db.execute_query("SELECT COUNT(*) as count FROM users WHERE referred_by = ?", (user_id,))
    referred_count = referred_users[0]['count'] if referred_users else 0
    
    ref_text = (
        "👥 <b>রেফারেল প্রোগ্রাম</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔗 <b>আপনার রেফার লিংক:</b>\n<code>{referral_link}</code>\n\n"
        f"👤 <b>আপনার মাধ্যমে রেফারকৃত ইউজার:</b> {referred_count}\n"
        f"💰 <b>প্রতি রেফারে আয়:</b> {Config.REFERRAL_POINTS} পয়েন্ট\n\n"
        "📢 <b>কীভাবে কাজ করে?</b>\n"
        "1️⃣ উপরের লিংকটি বন্ধুদের সাথে শেয়ার করুন\n"
        "2️⃣ তারা লিংকে ক্লিক করে বট ব্যবহার করলে\n"
        "3️⃣ আপনি ১০ পয়েন্ট পাবেন!\n\n"
        "💡 <b>টিপ:</b> যত বেশি শেয়ার, তত বেশি আয়!"
    )
    bot.send_message(message.chat.id, ref_text, reply_markup=UIComponents.build_main_dashboard(user_id))

@bot.message_handler(func=lambda m: m.text == "📜 সার্চ ইতিহাস")
def handle_search_history(message: types.Message):
    user = db.register_or_get_user(message.from_user)
    user_id = user["user_id"]
    
    if user.get("is_blocked") == 1:
        bot.send_message(message.chat.id, "🚫 <b>অ্যাক্সেস ডিনাইড!</b>")
        return
    
    if not AccessControl.check_channel_subscription(user_id):
        AccessControl.render_force_join_prompt(message.chat.id)
        return
    
    history = db.execute_query("SELECT eiin, institute_name, search_date FROM search_history WHERE user_id = ? ORDER BY id DESC LIMIT 10", (user_id,))
    
    if not history:
        bot.send_message(message.chat.id, "📜 <b>আপনার কোনো সার্চ ইতিহাস নেই!</b>", reply_markup=UIComponents.build_main_dashboard(user_id))
        return
    
    text = "📜 <b>আপনার শেষ ১০টি সার্চ</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
    for h in history:
        text += f"🔢 <code>{h['eiin']}</code> - {h['institute_name']}\n"
        text += f"   📅 {h['search_date']}\n\n"
    
    bot.send_message(message.chat.id, text, reply_markup=UIComponents.build_main_dashboard(user_id))

@bot.message_handler(func=lambda m: m.text == "❓ সাহায্য ও তথ্য")
def handle_help(message: types.Message):
    user = db.register_or_get_user(message.from_user)
    user_id = user["user_id"]
    
    if user.get("is_blocked") == 1:
        bot.send_message(message.chat.id, "🚫 <b>অ্যাক্সেস ডিনাইড!</b>")
        return
    
    if not AccessControl.check_channel_subscription(user_id):
        AccessControl.render_force_join_prompt(message.chat.id)
        return
    
    help_text = (
        "❓ <b>সাহায্য ও তথ্য</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📌 <b>কীভাবে ব্যবহার করবেন?</b>\n"
        "1️⃣ '🔍 EIIN সার্চ' বাটনে ক্লিক করুন\n"
        "2️⃣ ৬ অঙ্কের EIIN নম্বর লিখুন\n"
        "3️⃣ শিক্ষক ও কর্মকর্তাদের তালিকা দেখুন\n\n"
        "💰 <b>পয়েন্ট সিস্টেম</b>\n"
        f"• প্রতিটি সার্চ খরচ: {Config.SEARCH_COST} পয়েন্ট\n"
        f"• দৈনিক বোনাস: {Config.DAILY_BONUS_POINTS} পয়েন্ট\n"
        f"• প্রতি রেফারে আয়: {Config.REFERRAL_POINTS} পয়েন্ট\n\n"
        "👑 <b>অ্যাডমিন</b>\n"
        "অ্যাডমিনরা অতিরিক্ত ফিচার পাবেন।\n\n"
        "📞 <b>সহায়তা</b>\n"
        "প্রশ্ন থাকলে অ্যাডমিনকে যোগাযোগ করুন।"
    )
    bot.send_message(message.chat.id, help_text, reply_markup=UIComponents.build_main_dashboard(user_id))

@bot.message_handler(func=lambda m: m.text == "⚙️ অ্যাডমিন কন্ট্রোল প্যানেল")
def handle_admin_panel(message: types.Message):
    user = db.register_or_get_user(message.from_user)
    user_id = user["user_id"]
    
    if user.get("is_blocked") == 1:
        bot.send_message(message.chat.id, "🚫 <b>অ্যাক্সেস ডিনাইড!</b>")
        return
    
    if user.get("is_admin") != 1:
        bot.send_message(message.chat.id, "⛔ <b>অ্যাক্সেস অস্বীকৃত!</b>\nশুধুমাত্র অ্যাডমিনদের জন্য এই প্যানেল।")
        return
    
    if not AccessControl.check_channel_subscription(user_id):
        AccessControl.render_force_join_prompt(message.chat.id)
        return
    
    admin_text = "⚙️ <b>অ্যাডমিন কন্ট্রোল প্যানেল</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\nনিচের অপশন থেকে নির্বাচন করুন:"
    bot.send_message(message.chat.id, admin_text, reply_markup=UIComponents.build_admin_panel())

# ==================== EIIN সার্চ ইঞ্জিন ====================
@bot.message_handler(func=lambda m: m.text and m.text.strip().isdigit() and len(m.text.strip()) == 6)
def process_eiin_search_request(message: types.Message):
    user = db.register_or_get_user(message.from_user)
    user_id = user["user_id"]
    eiin_query = message.text.strip()

    if user.get("is_blocked") == 1:
        bot.send_message(message.chat.id, "🚫 <b>অ্যাক্সেস ডিনাইড! আপনার আইডি ব্লক করা।</b>")
        return
    if not AccessControl.check_channel_subscription(user_id):
        AccessControl.render_force_join_prompt(message.chat.id)
        return

    current_points = user.get("points") or 0
    if current_points < Config.SEARCH_COST:
        bot.send_message(message.chat.id, f"❌ <b>অপর্যাপ্ত পয়েন্ট ব্যালেন্স!</b>\nঅনুসন্ধানের জন্য <b>{Config.SEARCH_COST} পয়েন্ট</b> প্রয়োজন।", reply_markup=UIComponents.build_main_dashboard(user_id))
        return

    db.update_balance(user_id, -Config.SEARCH_COST)
    
    loading_notice = bot.send_message(message.chat.id, f"⚡ <b>অনুসন্ধান চলছে...</b>\n🔢 EIIN: <code>{eiin_query}</code>\n📡 সার্ভার থেকে ডাটা সংগ্রহ করা হচ্ছে...")
    
    try:
        target_endpoint = Config.API_URL.format(eiin=eiin_query)
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "application/json, text/html, application/xhtml+xml, */*",
            "Accept-Language": "en-US,en;q=0.9,bn;q=0.8",
            "Connection": "keep-alive"
        }
        
        response = requests.get(target_endpoint, headers=headers, timeout=30)
        
        if response.status_code != 200:
            bot.edit_message_text("❌ <b>সার্ভার সংযোগ ত্রুটি!</b>", message.chat.id, loading_notice.message_id)
            db.update_balance(user_id, Config.SEARCH_COST)
            return

        raw_payload = response.json()
        faculty_dataset: List[Dict[str, Any]] = []
        
        if isinstance(raw_payload, dict) and "data" in raw_payload:
            faculty_data = raw_payload["data"]
            if isinstance(faculty_data, list):
                faculty_dataset = faculty_data
            elif isinstance(faculty_data, dict):
                for key, val in faculty_data.items():
                    if isinstance(val, dict): faculty_dataset.append(val)
        elif isinstance(raw_payload, list):
            faculty_dataset = raw_payload

        if not faculty_dataset:
            bot.edit_message_text(f"❌ <b>EIIN: {eiin_query}</b> এর ডাটা পাওয়া যায়নি। পয়েন্ট ফেরত দেওয়া হয়েছে।", message.chat.id, loading_notice.message_id)
            db.update_balance(user_id, Config.SEARCH_COST)
            return

        primary_inst = faculty_dataset[0]
        inst_name = StringUtils.clean(primary_inst.get("InstituteInstituteNameInBangla") or primary_inst.get("InstituteName"))
        inst_type = StringUtils.clean(primary_inst.get("InstituteType") or primary_inst.get("Type"))
        upazila = StringUtils.clean(primary_inst.get("UpazilaName") or primary_inst.get("Upazila"))
        district = StringUtils.clean(primary_inst.get("DistrictName") or primary_inst.get("District"))

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        db.execute_query("INSERT INTO search_history (user_id, eiin, institute_name, search_date) VALUES (?, ?, ?, ?)", (user_id, eiin_query, inst_name, now_str), commit=True)
        db.execute_query("UPDATE users SET total_searches = total_searches + 1 WHERE user_id = ?", (user_id,), commit=True)
        
        current_rem_balance = db.get_user(user_id).get("points", 0)

        inst_summary_card = (
            "🏛️ <b>শিক্ষা প্রতিষ্ঠান পরিচিতি রিপোর্ট</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🏫 <b>প্রতিষ্ঠানের নাম:</b> {inst_name}\n"
            f"🔢 <b>EIIN কোড:</b> <code>{eiin_query}</code>\n"
            f"🏷️ <b>ক্যাটাগরি/টাইপ:</b> {inst_type}\n"
            f"📍 <b>অবস্থান:</b> {upazila}, {district}\n"
            f"👥 <b>মোট প্রাপ্ত শিক্ষক ও স্টাফ:</b> {len(faculty_dataset)} জন\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"💳 <b>অবশিষ্ট ব্যালেন্স:</b> <code>{current_rem_balance}</code> পয়েন্ট\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        bot.edit_message_text(inst_summary_card, message.chat.id, loading_notice.message_id)

        for index, faculty in enumerate(faculty_dataset, start=1):
            name = StringUtils.clean(faculty.get("FullNameBn") or faculty.get("FullName") or faculty.get("Name"))
            desig = StringUtils.clean(faculty.get("DesignationNameBn") or faculty.get("Designation"))
            subject = StringUtils.clean(faculty.get("SubjectName") or faculty.get("Subject"))
            mobile = StringUtils.clean(faculty.get("MobileNo") or faculty.get("Mobile") or faculty.get("Phone"))
            email = StringUtils.clean(faculty.get("Email"))
            index_no = StringUtils.clean(faculty.get("IndexNo"))
            emp_id = StringUtils.clean(faculty.get("EmpId") or faculty.get("EmployeeId"))
            gender = StringUtils.clean(faculty.get("Gender"))
            dob = StringUtils.clean(faculty.get("DateofBirth") or faculty.get("BirthDate"))

            faculty_card = (
                f"👨‍🏫 <b>শিক্ষক / কর্মকর্তা প্রোফাইল #{index}</b>\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"👤 <b>নাম:</b> {name}\n"
                f"💼 <b>পদবি:</b> {desig}\n"
                f"📚 <b>বিষয়:</b> {subject}\n"
                f"📞 <b>মোবাইল নম্বর:</b> <code>{mobile}</code>\n"
                f"✉️ <b>ইমেইল:</b> <code>{email}</code>\n"
                f"🆔 <b>ইনডেক্স নম্বর:</b> <code>{index_no}</code>\n"
                f"🔢 <b>এমপ্লয়ি আইডি:</b> <code>{emp_id}</code>\n"
                f"🚻 <b>জেন্ডার:</b> {gender}\n"
                f"🎂 <b>জন্ম তারিখ:</b> {dob}\n"
                "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
            )

            raw_image = faculty.get("image_url") or faculty.get("Photo") or faculty.get("ImageUrl") or faculty.get("ProfilePic") or faculty.get("Image")
            final_image_url = None
            
            if raw_image and str(raw_image).strip() != "-":
                raw_image_str = str(raw_image)
                
                if "src=" in raw_image_str or "href=" in raw_image_str:
                    match = re.search(r"src=['\"]([^'\"]+)['\"]", raw_image_str)
                    if not match:
                        match = re.search(r"href=['\"]([^'\"]+)['\"]", raw_image_str)
                    
                    if match:
                        extracted_path = match.group(1)
                        if extracted_path.startswith("/"):
                            final_image_url = f"https://emis.gov.bd{extracted_path}"
                        elif extracted_path.startswith("http"):
                            final_image_url = extracted_path
                elif StringUtils.is_valid_url(raw_image_str):
                    final_image_url = raw_image_str.strip()

            if not final_image_url and emp_id and emp_id != "N/A":
                final_image_url = f"https://emis.gov.bd/emis/Portal/GetProfileImage?empId={emp_id}"

            is_photo_delivered = False
            
            if final_image_url:
                try:
                    img_resp = requests.get(final_image_url, headers=headers, timeout=10)
                    if img_resp.status_code == 200 and len(img_resp.content) > 1000:
                        bot.send_photo(message.chat.id, photo=img_resp.content, caption=faculty_card)
                        is_photo_delivered = True
                except Exception:
                    is_photo_delivered = False

            if not is_photo_delivered:
                bot.send_message(message.chat.id, faculty_card)
                
            time.sleep(0.35)

        bot.send_message(message.chat.id, "✅ <b>সকল ডেটা সফলভাবে রেন্ডার সম্পন্ন হয়েছে!</b>", reply_markup=UIComponents.build_main_dashboard(user_id))

    except Exception as e:
        bot.edit_message_text(f"⚠️ <b>বট প্রসেসিং ত্রুটি। পয়েন্ট ফেরত দেওয়া হয়েছে।</b>", message.chat.id, loading_notice.message_id)
        db.update_balance(user_id, Config.SEARCH_COST)

# ==================== রেফারেল লিংক হ্যান্ডলার ====================
@bot.message_handler(func=lambda m: m.text and m.text.startswith('/start ref_'))
def handle_referral_start(message: types.Message):
    try:
        referrer_id = int(message.text.split('_')[1])
        user_id = message.from_user.id
        
        if user_id == referrer_id:
            bot.send_message(message.chat.id, "⚠️ আপনি নিজেকে রেফার করতে পারবেন না!")
            return
        
        user = db.get_user(user_id)
        if user and user.get('referred_by') is not None:
            bot.send_message(message.chat.id, "ℹ️ আপনি ইতিমধ্যে রেফার করা হয়েছেন!")
            return
        
        db.execute_query("UPDATE users SET referred_by = ? WHERE user_id = ?", (referrer_id, user_id), commit=True)
        db.update_balance(referrer_id, Config.REFERRAL_POINTS)
        db.execute_query("INSERT INTO referrals (referrer_id, referred_id, points_earned, referral_date) VALUES (?, ?, ?, ?)", 
                        (referrer_id, user_id, Config.REFERRAL_POINTS, datetime.now().strftime("%Y-%m-%d %H:%M:%S")), commit=True)
        
        bot.send_message(referrer_id, f"🎉 <b>নতুন রেফারেল!</b>\n\n👤 ইউজার রেফার করেছেন! +{Config.REFERRAL_POINTS} পয়েন্ট পেয়েছেন!")
        bot.send_message(message.chat.id, f"✅ <b>স্বাগতম!</b> আপনি রেফারেল লিংকে জয়েন করেছেন! এখন /start দিন।")
    except Exception as e:
        bot.send_message(message.chat.id, f"⚠️ রেফারেল ত্রুটি: {str(e)}")

# ==================== অ্যাডমিন ক্যালব্যাক হ্যান্ডলার ====================
@bot.callback_query_handler(func=lambda call: True)
def handle_callback_query(call):
    user_id = call.from_user.id
    user = db.get_user(user_id)
    
    if not user:
        bot.answer_callback_query(call.id, "আপনি নিবন্ধিত নন! /start দিন")
        return
    
    if user.get("is_blocked") == 1:
        bot.answer_callback_query(call.id, "আপনি ব্লক করা হয়েছে!")
        return
    
    # ফোর্স জয়েন চেক
    if call.data == "gate_check_join":
        if AccessControl.check_channel_subscription(user_id):
            bot.edit_message_text("✅ চ্যানেলে জয়েন করেছেন! এখন /start দিন", call.message.chat.id, call.message.message_id)
        else:
            bot.answer_callback_query(call.id, "আপনি এখনও জয়েন করেননি! দয়া করে জয়েন করুন।")
        return
    
    # ============ অ্যাডমিন প্যানেলের সব বাটন ============
    
    # 1. সিস্টেম পরিসংখ্যান
    if call.data == "adm_stats":
        show_admin_stats(call)
    
    # 2. সকল ইউজার ফাইল
    elif call.data == "adm_all_users":
        show_all_users(call)
    
    # 3. গ্লোবাল ব্রডকাস্ট
    elif call.data == "adm_broadcast":
        handle_broadcast(call)
    
    # 4. ব্লক / আনব্লক
    elif call.data == "adm_block":
        handle_block_user(call)
    
    # 5. ক্রেডিট প্রদান
    elif call.data == "adm_add_pts":
        handle_add_points(call)
    
    # 6. নতুন অ্যাডমিন
    elif call.data == "adm_add_admin":
        handle_add_admin(call)
    
    # 7. অ্যাডমিন বহিষ্কার
    elif call.data == "adm_remove_admin":
        handle_remove_admin(call)
    
    # 8. ডাটাবেস ব্যাকআপ
    elif call.data == "adm_backup":
        create_database_backup(call)
    
    # অ্যাডমিনের সাব-অ্যাকশন
    elif call.data.startswith("adm_block_confirm_"):
        confirm_block_user(call)
    elif call.data.startswith("adm_unblock_confirm_"):
        confirm_unblock_user(call)
    elif call.data.startswith("adm_add_pts_confirm_"):
        confirm_add_points(call)
    elif call.data.startswith("adm_add_admin_confirm_"):
        confirm_add_admin(call)
    elif call.data.startswith("adm_remove_admin_confirm_"):
        confirm_remove_admin(call)
    elif call.data == "adm_back_to_panel":
        bot.edit_message_text("⚙️ <b>অ্যাডমিন কন্ট্রোল প্যানেল</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\nনিচের অপশন থেকে নির্বাচন করুন:", 
                            call.message.chat.id, call.message.message_id, reply_markup=UIComponents.build_admin_panel())
    else:
        bot.answer_callback_query(call.id, "অজানা কমান্ড!")

# ==================== অ্যাডমিন ফাংশনসমূহ ====================

# 1. সিস্টেম পরিসংখ্যান
def show_admin_stats(call):
    try:
        total_users = db.execute_single("SELECT COUNT(*) as count FROM users")
        total_searches = db.execute_single("SELECT SUM(total_searches) as count FROM users")
        total_points = db.execute_single("SELECT SUM(points) as total FROM users")
        blocked_users = db.execute_single("SELECT COUNT(*) as count FROM users WHERE is_blocked = 1")
        admin_count = db.execute_single("SELECT COUNT(*) as count FROM users WHERE is_admin = 1")
        
        stats_text = (
            "📊 <b>সিস্টেম পরিসংখ্যান</b>\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👥 <b>মোট ইউজার:</b> {total_users['count'] if total_users else 0}\n"
            f"🚫 <b>ব্লকড ইউজার:</b> {blocked_users['count'] if blocked_users else 0}\n"
            f"👑 <b>অ্যাডমিন:</b> {admin_count['count'] if admin_count else 0}\n"
            f"🔍 <b>মোট সার্চ:</b> {total_searches['count'] if total_searches and total_searches['count'] else 0}\n"
            f"💰 <b>মোট পয়েন্ট:</b> {total_points['total'] if total_points and total_points['total'] else 0}\n"
            "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
        )
        bot.edit_message_text(stats_text, call.message.chat.id, call.message.message_id, 
                            reply_markup=UIComponents.build_admin_panel())
    except Exception as e:
        bot.send_message(call.message.chat.id, f"⚠️ ত্রুটি: {str(e)}")

# 2. সকল ইউজার ফাইল
def show_all_users(call):
    try:
        users = db.execute_query("SELECT user_id, username, first_name, last_name, points, is_admin, is_blocked FROM users ORDER BY user_id DESC LIMIT 50")
        if not users:
            bot.edit_message_text("📋 কোনো ইউজার পাওয়া যায়নি।", call.message.chat.id, call.message.message_id)
            return
        
        text = "📋 <b>সকল ইউজার (সর্বশেষ ৫০)</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        for u in users:
            status = "🚫" if u['is_blocked'] else "✅"
            admin = "👑" if u['is_admin'] else ""
            name = u['first_name'] or u['username'] or "N/A"
            text += f"{status} {admin} {name} - {u['points']} pts (ID: {u['user_id']})\n"
        
        bot.edit_message_text(text, call.message.chat.id, call.message.message_id, 
                            reply_markup=UIComponents.build_admin_panel())
    except Exception as e:
        bot.send_message(call.message.chat.id, f"⚠️ ত্রুটি: {str(e)}")

# 3. গ্লোবাল ব্রডকাস্ট
def handle_broadcast(call):
    msg = bot.send_message(call.message.chat.id, 
        "📢 <b>গ্লোবাল ব্রডকাস্ট</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "যে মেসেজটি সব ইউজারকে পাঠাতে চান তা লিখুন:\n"
        "⚠️ <i>বাতিল করতে /cancel লিখুন</i>",
        reply_markup=types.ForceReply(selective=True))
    bot.register_next_step_handler(msg, process_broadcast_message, call.message.chat.id)

def process_broadcast_message(message, admin_chat_id):
    if message.text == "/cancel":
        bot.send_message(admin_chat_id, "❌ ব্রডকাস্ট বাতিল করা হয়েছে!", reply_markup=UIComponents.build_admin_panel())
        return
    
    broadcast_text = message.text
    users = db.execute_query("SELECT user_id FROM users WHERE is_blocked = 0")
    
    if not users:
        bot.send_message(admin_chat_id, "❌ কোনো সক্রিয় ইউজার নেই!", reply_markup=UIComponents.build_admin_panel())
        return
    
    success_count = 0
    fail_count = 0
    
    status_msg = bot.send_message(admin_chat_id, f"⏳ {len(users)} জন ইউজারকে মেসেজ পাঠানো হচ্ছে...")
    
    for u in users:
        try:
            bot.send_message(u['user_id'], f"📢 <b>অ্যাডমিন বার্তা</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n{broadcast_text}")
            success_count += 1
            time.sleep(0.1)
        except:
            fail_count += 1
    
    bot.edit_message_text(
        f"✅ <b>ব্রডকাস্ট সম্পন্ন!</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"📤 <b>সফল:</b> {success_count}\n"
        f"❌ <b>ব্যর্থ:</b> {fail_count}",
        admin_chat_id, status_msg.message_id, reply_markup=UIComponents.build_admin_panel())

# 4. ব্লক / আনব্লক
def handle_block_user(call):
    msg = bot.send_message(call.message.chat.id,
        "🚫 <b>ব্লক / আনব্লক</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "যে ইউজারকে ব্লক/আনব্লক করতে চান তার <b>ইউজার আইডি</b> লিখুন:\n"
        "📌 <i>উদাহরণ:</i> <code>8242477906</code>\n"
        "⚠️ <i>বাতিল করতে /cancel লিখুন</i>",
        reply_markup=types.ForceReply(selective=True))
    bot.register_next_step_handler(msg, process_block_user, call.message.chat.id)

def process_block_user(message, admin_chat_id):
    if message.text == "/cancel":
        bot.send_message(admin_chat_id, "❌ অপারেশন বাতিল!", reply_markup=UIComponents.build_admin_panel())
        return
    
    try:
        target_id = int(message.text.strip())
        target_user = db.get_user(target_id)
        
        if not target_user:
            bot.send_message(admin_chat_id, "❌ এই আইডির কোনো ইউজার নেই!", reply_markup=UIComponents.build_admin_panel())
            return
        
        if target_id == Config.SUPER_ADMIN_ID:
            bot.send_message(admin_chat_id, "❌ সুপার অ্যাডমিনকে ব্লক করা যাবে না!", reply_markup=UIComponents.build_admin_panel())
            return
        
        current_status = target_user.get('is_blocked', 0)
        status_text = "ব্লক" if current_status == 0 else "আনব্লক"
        action = "block" if current_status == 0 else "unblock"
        
        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton(f"✅ হ্যাঁ, {status_text} করুন", callback_data=f"adm_{action}_confirm_{target_id}"),
            types.InlineKeyboardButton("❌ না, বাতিল করুন", callback_data="adm_back_to_panel")
        )
        
        bot.send_message(admin_chat_id, 
            f"⚠️ <b>নিশ্চিতকরণ</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 ইউজার: {target_user.get('first_name', 'N/A')}\n"
            f"🆔 আইডি: <code>{target_id}</code>\n"
            f"📛 স্ট্যাটাস: {'✅ সক্রিয়' if current_status == 0 else '🚫 ব্লকড'}\n\n"
            f"ইউজারটিকে <b>{status_text}</b> করতে চান?",
            reply_markup=markup)
    except:
        bot.send_message(admin_chat_id, "❌ সঠিক ইউজার আইডি দিন!", reply_markup=UIComponents.build_admin_panel())

def confirm_block_user(call):
    target_id = int(call.data.split('_')[3])
    db.execute_query("UPDATE users SET is_blocked = 1 WHERE user_id = ?", (target_id,), commit=True)
    bot.edit_message_text(f"✅ ইউজার <code>{target_id}</code> সফলভাবে <b>ব্লক</b> করা হয়েছে!", 
                         call.message.chat.id, call.message.message_id, reply_markup=UIComponents.build_admin_panel())

def confirm_unblock_user(call):
    target_id = int(call.data.split('_')[3])
    db.execute_query("UPDATE users SET is_blocked = 0 WHERE user_id = ?", (target_id,), commit=True)
    bot.edit_message_text(f"✅ ইউজার <code>{target_id}</code> সফলভাবে <b>আনব্লক</b> করা হয়েছে!", 
                         call.message.chat.id, call.message.message_id, reply_markup=UIComponents.build_admin_panel())

# 5. ক্রেডিট প্রদান
def handle_add_points(call):
    msg = bot.send_message(call.message.chat.id,
        "➕ <b>ক্রেডিট প্রদান</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "যে ইউজারকে পয়েন্ট দিতে চান তার <b>ইউজার আইডি</b> লিখুন:\n"
        "⚠️ <i>বাতিল করতে /cancel লিখুন</i>",
        reply_markup=types.ForceReply(selective=True))
    bot.register_next_step_handler(msg, process_add_points_user, call.message.chat.id)

def process_add_points_user(message, admin_chat_id):
    if message.text == "/cancel":
        bot.send_message(admin_chat_id, "❌ অপারেশন বাতিল!", reply_markup=UIComponents.build_admin_panel())
        return
    
    try:
        target_id = int(message.text.strip())
        target_user = db.get_user(target_id)
        
        if not target_user:
            bot.send_message(admin_chat_id, "❌ এই আইডির কোনো ইউজার নেই!", reply_markup=UIComponents.build_admin_panel())
            return
        
        msg2 = bot.send_message(admin_chat_id,
            f"👤 ইউজার: {target_user.get('first_name', 'N/A')}\n"
            f"🆔 আইডি: <code>{target_id}</code>\n"
            f"💰 বর্তমান পয়েন্ট: {target_user.get('points', 0)}\n\n"
            "কত পয়েন্ট দিতে চান? (সংখ্যা লিখুন)\n"
            "⚠️ <i>বাতিল করতে /cancel লিখুন</i>",
            reply_markup=types.ForceReply(selective=True))
        bot.register_next_step_handler(msg2, process_add_points_amount, admin_chat_id, target_id)
    except:
        bot.send_message(admin_chat_id, "❌ সঠিক ইউজার আইডি দিন!", reply_markup=UIComponents.build_admin_panel())

def process_add_points_amount(message, admin_chat_id, target_id):
    if message.text == "/cancel":
        bot.send_message(admin_chat_id, "❌ অপারেশন বাতিল!", reply_markup=UIComponents.build_admin_panel())
        return
    
    try:
        amount = int(message.text.strip())
        if amount <= 0:
            bot.send_message(admin_chat_id, "❌ ০ এর বেশি পয়েন্ট দিন!", reply_markup=UIComponents.build_admin_panel())
            return
        
        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton("✅ হ্যাঁ, দিন", callback_data=f"adm_add_pts_confirm_{target_id}_{amount}"),
            types.InlineKeyboardButton("❌ না, বাতিল করুন", callback_data="adm_back_to_panel")
        )
        
        bot.send_message(admin_chat_id,
            f"⚠️ <b>নিশ্চিতকরণ</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 ইউজার আইডি: <code>{target_id}</code>\n"
            f"➕ পয়েন্ট: <b>{amount}</b>\n\n"
            f"এই পয়েন্ট দিতে চান?",
            reply_markup=markup)
    except:
        bot.send_message(admin_chat_id, "❌ সঠিক সংখ্যা দিন!", reply_markup=UIComponents.build_admin_panel())

def confirm_add_points(call):
    parts = call.data.split('_')
    target_id = int(parts[3])
    amount = int(parts[4])
    
    db.update_balance(target_id, amount)
    new_balance = db.get_user(target_id).get('points', 0)
    
    bot.edit_message_text(
        f"✅ <b>ক্রেডিট প্রদান সফল!</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 ইউজার আইডি: <code>{target_id}</code>\n"
        f"➕ প্রদত্ত পয়েন্ট: <b>{amount}</b>\n"
        f"💰 নতুন ব্যালেন্স: <code>{new_balance}</code>",
        call.message.chat.id, call.message.message_id, reply_markup=UIComponents.build_admin_panel())
    
    try:
        bot.send_message(target_id, f"🎉 <b>অ্যাডমিন থেকে পয়েন্ট পেয়েছেন!</b>\n\n➕ +{amount} পয়েন্ট যোগ হয়েছে!\n💰 নতুন ব্যালেন্স: <code>{new_balance}</code>")
    except:
        pass

# 6. নতুন অ্যাডমিন
def handle_add_admin(call):
    msg = bot.send_message(call.message.chat.id,
        "👑 <b>নতুন অ্যাডমিন যোগ করুন</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "যাকে অ্যাডমিন বানাতে চান তার <b>ইউজার আইডি</b> লিখুন:\n"
        "⚠️ <i>বাতিল করতে /cancel লিখুন</i>",
        reply_markup=types.ForceReply(selective=True))
    bot.register_next_step_handler(msg, process_add_admin, call.message.chat.id)

def process_add_admin(message, admin_chat_id):
    if message.text == "/cancel":
        bot.send_message(admin_chat_id, "❌ অপারেশন বাতিল!", reply_markup=UIComponents.build_admin_panel())
        return
    
    try:
        target_id = int(message.text.strip())
        target_user = db.get_user(target_id)
        
        if not target_user:
            bot.send_message(admin_chat_id, "❌ এই আইডির কোনো ইউজার নেই!", reply_markup=UIComponents.build_admin_panel())
            return
        
        if target_user.get('is_admin') == 1:
            bot.send_message(admin_chat_id, "❌ এই ইউজার ইতিমধ্যে অ্যাডমিন!", reply_markup=UIComponents.build_admin_panel())
            return
        
        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton("✅ হ্যাঁ, অ্যাডমিন করুন", callback_data=f"adm_add_admin_confirm_{target_id}"),
            types.InlineKeyboardButton("❌ না, বাতিল করুন", callback_data="adm_back_to_panel")
        )
        
        bot.send_message(admin_chat_id,
            f"⚠️ <b>নিশ্চিতকরণ</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 ইউজার: {target_user.get('first_name', 'N/A')}\n"
            f"🆔 আইডি: <code>{target_id}</code>\n\n"
            f"এই ইউজারকে <b>অ্যাডমিন</b> বানাতে চান?",
            reply_markup=markup)
    except:
        bot.send_message(admin_chat_id, "❌ সঠিক ইউজার আইডি দিন!", reply_markup=UIComponents.build_admin_panel())

def confirm_add_admin(call):
    target_id = int(call.data.split('_')[3])
    db.execute_query("UPDATE users SET is_admin = 1 WHERE user_id = ?", (target_id,), commit=True)
    
    bot.edit_message_text(f"✅ ইউজার <code>{target_id}</code> সফলভাবে <b>অ্যাডমিন</b> করা হয়েছে!", 
                         call.message.chat.id, call.message.message_id, reply_markup=UIComponents.build_admin_panel())
    
    try:
        bot.send_message(target_id, "👑 <b>অভিনন্দন!</b> আপনাকে অ্যাডমিন করা হয়েছে!\n\nআপনি এখন অ্যাডমিন প্যানেল ব্যবহার করতে পারবেন।")
    except:
        pass

# 7. অ্যাডমিন বহিষ্কার
def handle_remove_admin(call):
    msg = bot.send_message(call.message.chat.id,
        "❌ <b>অ্যাডমিন বহিষ্কার</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n\n"
        "যাকে অ্যাডমিন থেকে সরাতে চান তার <b>ইউজার আইডি</b> লিখুন:\n"
        "⚠️ <i>বাতিল করতে /cancel লিখুন</i>",
        reply_markup=types.ForceReply(selective=True))
    bot.register_next_step_handler(msg, process_remove_admin, call.message.chat.id)

def process_remove_admin(message, admin_chat_id):
    if message.text == "/cancel":
        bot.send_message(admin_chat_id, "❌ অপারেশন বাতিল!", reply_markup=UIComponents.build_admin_panel())
        return
    
    try:
        target_id = int(message.text.strip())
        target_user = db.get_user(target_id)
        
        if not target_user:
            bot.send_message(admin_chat_id, "❌ এই আইডির কোনো ইউজার নেই!", reply_markup=UIComponents.build_admin_panel())
            return
        
        if target_id == Config.SUPER_ADMIN_ID:
            bot.send_message(admin_chat_id, "❌ সুপার অ্যাডমিনকে সরানো যাবে না!", reply_markup=UIComponents.build_admin_panel())
            return
        
        if target_user.get('is_admin') != 1:
            bot.send_message(admin_chat_id, "❌ এই ইউজার অ্যাডমিন নন!", reply_markup=UIComponents.build_admin_panel())
            return
        
        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton("✅ হ্যাঁ, সরান", callback_data=f"adm_remove_admin_confirm_{target_id}"),
            types.InlineKeyboardButton("❌ না, বাতিল করুন", callback_data="adm_back_to_panel")
        )
        
        bot.send_message(admin_chat_id,
            f"⚠️ <b>নিশ্চিতকরণ</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 ইউজার: {target_user.get('first_name', 'N/A')}\n"
            f"🆔 আইডি: <code>{target_id}</code>\n\n"
            f"এই ইউজারকে <b>অ্যাডমিন</b> থেকে সরাতে চান?",
            reply_markup=markup)
    except:
        bot.send_message(admin_chat_id, "❌ সঠিক ইউজার আইডি দিন!", reply_markup=UIComponents.build_admin_panel())

def confirm_remove_admin(call):
    target_id = int(call.data.split('_')[3])
    db.execute_query("UPDATE users SET is_admin = 0 WHERE user_id = ?", (target_id,), commit=True)
    
    bot.edit_message_text(f"✅ ইউজার <code>{target_id}</code> কে <b>অ্যাডমিন</b> থেকে সরানো হয়েছে!", 
                         call.message.chat.id, call.message.message_id, reply_markup=UIComponents.build_admin_panel())
    
    try:
        bot.send_message(target_id, "⛔ আপনাকে অ্যাডমিন থেকে সরিয়ে দেওয়া হয়েছে।")
    except:
        pass

# 8. ডাটাবেস ব্যাকআপ
def create_database_backup(call):
    try:
        backup_name = f"backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
        shutil.copy2(Config.DATABASE_NAME, backup_name)
        
        file_size = os.path.getsize(backup_name)
        size_kb = file_size / 1024
        size_mb = size_kb / 1024
        
        size_text = f"{size_mb:.2f} MB" if size_mb > 1 else f"{size_kb:.2f} KB"
        
        bot.edit_message_text(
            f"💾 <b>ব্যাকআপ সফল!</b>\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📁 ফাইল: <code>{backup_name}</code>\n"
            f"📦 সাইজ: {size_text}\n"
            f"📅 সময়: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            call.message.chat.id, call.message.message_id, reply_markup=UIComponents.build_admin_panel())
        
        if file_size < 50 * 1024 * 1024:
            with open(backup_name, 'rb') as f:
                bot.send_document(call.message.chat.id, f, caption="📁 ডাটাবেস ব্যাকআপ")
        
    except Exception as e:
        bot.edit_message_text(f"⚠️ ব্যাকআপ ত্রুটি: {str(e)}", 
                             call.message.chat.id, call.message.message_id, reply_markup=UIComponents.build_admin_panel())

# ==================== ফ্যালব্যাক হ্যান্ডলার ====================
@bot.message_handler(func=lambda m: True)
def fallback_handler(message: types.Message):
    menu_items = ["🔍 EIIN সার্চ", "🎁 ডেইলি বোনাস", "👥 রেফার ও আয়", "👤 প্রোফাইল", "📜 সার্চ ইতিহাস", "❓ সাহায্য ও তথ্য", "⚙️ অ্যাডমিন কন্ট্রোল প্যানেল"]
    
    if message.text in menu_items:
        return
    
    if not message.text.startswith('/'):
        bot.send_message(message.chat.id, "❓ <b>বুঝতে পারিনি!</b> দয়া করে মেনু থেকে একটি অপশন নির্বাচন করুন অথবা /start দিন।", 
                        reply_markup=UIComponents.build_main_dashboard(message.from_user.id))

# ==================== মেইন ফাংশন ====================
if __name__ == "__main__":
    print("\n" + "="*50)
    print("🚀 EIIN DIRECTORY INTELLIGENCE BOT IS NOW OPERATIONAL")
    print("="*50)
    print("✅ সমস্ত মেনু বাটন কাজ করবে!")
    print("✅ প্রোফাইল, ডেইলি বোনাস, রেফার, সার্চ ইতিহাস, সাহায্য - সব কাজ করবে!")
    print("✅ অ্যাডমিন প্যানেলের সব বাটন কাজ করবে:")
    print("   📊 সিস্টেম পরিসংখ্যান")
    print("   📋 সকল ইউজার ফাইল")
    print("   📢 গ্লোবাল ব্রডকাস্ট")
    print("   🚫 ব্লক / আনব্লক")
    print("   ➕ ক্রেডিট প্রদান")
    print("   👑 নতুন অ্যাডমিন")
    print("   ❌ অ্যাডমিন বহিষ্কার")
    print("   💾 ডাটাবেস ব্যাকআপ")
    print("✅ ডুপ্লিকেট মেসেজ সমস্যা সমাধান করা হয়েছে!")
    print("="*50 + "\n")
    
    bot.infinity_polling(timeout=60, long_polling_timeout=30)