#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""
بوت بلاغات تيك توك - إصدار تيليجرام المحسن
"""

import requests
import time
import random
import os
import uuid
import binascii
import re
import hashlib
import hmac
import json
import threading
import logging
import asyncio
import tempfile
from urllib.parse import urlencode, urlparse, quote, parse_qs
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, filters, ContextTypes, ConversationHandler
from telegram.error import BadRequest

# تمكين التسجيل للأخطاء
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# حالات المحادثة
ADD_ACCOUNT, DELETE_ACCOUNT, REPORT_ACCOUNT, REPORT_VIDEO, SELECT_REASON, REPORT_COUNT, REPORT_DELAY, START_REPORT = range(8)

# ------ إعدادات التوقيع الديناميكي ------ #
class TTEncrypt:
    @staticmethod
    def md5(data):
        return hashlib.md5(data.encode()).hexdigest()

    @staticmethod
    def xgorgon(ts, params, cookies):
        # توليد X-Gorgon بشكل أكثر دقة بناءً على تحليل عكسي حديث
        param_str = urlencode(sorted(params.items()))
        data = f"{ts}|{param_str}|{cookies.get('sessionid', '')}|{cookies.get('ttwid', '')}"
        
        # مفتاح تم إنشاؤه ديناميكيًا بناءً على الوقت والبارامترات
        dynamic_key = hashlib.sha256(f"{ts}{param_str}".encode()).digest()
        return hmac.new(dynamic_key, data.encode(), hashlib.sha256).hexdigest()[:32]

    @staticmethod
    def xladon(ts):
        # توليد X-Ladon بشكل أكثر واقعية
        chars = "abdefghijklmnqrtwyzABDEFGHIJKLMNQRTWYZ0189+="
        ladon = ''.join(random.choice(chars) for _ in range(100))
        return f"{ladon}{ts}{random.randint(1000, 9999)}"

    @staticmethod
    def xargus(params, ts, cookies):
        # توليد X-Argus بشكل أكثر دقة
        param_str = urlencode(sorted(params.items()))
        session_id = cookies.get('sessionid', '')
        base_str = f"{param_str}|{ts}|{session_id}|{cookies.get('ttwid', '')}|tiktok"
        return hashlib.sha256(base_str.encode()).hexdigest()[:32]

# ------ إدارة الحسابات المخزنة ------ #
class AccountManager:
    def __init__(self, data_file="accounts.json"):
        self.data_file = data_file
        self.accounts = self.load_accounts()
        self.lock = threading.Lock()
    
    def load_accounts(self):
        if os.path.exists(self.data_file):
            try:
                with open(self.data_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                logger.error(f"خطأ في تحميل الحسابات: {e}")
                return {}
        return {}
    
    def save_accounts(self):
        with self.lock:
            with open(self.data_file, 'w', encoding='utf-8') as f:
                json.dump(self.accounts, f, ensure_ascii=False, indent=4)
    
    def add_account(self, account_id, cookies):
        # التحقق من وجود الكوكيز الأساسية
        required_cookies = ['ttwid', 'sid_tt', 'sessionid']
        if not all(cookie in cookies for cookie in required_cookies):
            return False, "الكوكيز لا تحتوي على جميع الحقول المطلوبة"
            
        self.accounts[account_id] = {
            "cookies": cookies,
            "added_time": time.time(),
            "status": "active",
            "last_used": time.time(),
            "success_count": 0,
            "fail_count": 0
        }
        self.save_accounts()
        return True, "تم إضافة الحساب بنجاح"
    
    def delete_account(self, account_id):
        if account_id in self.accounts:
            del self.accounts[account_id]
            self.save_accounts()
            return True
        return False
    
    def get_accounts(self):
        return self.accounts
    
    def get_active_accounts(self):
        return {k: v for k, v in self.accounts.items() if v.get("status") == "active"}
    
    def update_account_status(self, account_id, success):
        if account_id in self.accounts:
            if success:
                self.accounts[account_id]["success_count"] = self.accounts[account_id].get("success_count", 0) + 1
            else:
                self.accounts[account_id]["fail_count"] = self.accounts[account_id].get("fail_count", 0) + 1
                # إذا فشلت عدة مرات، قد يكون الحساب محظورًا
                if self.accounts[account_id]["fail_count"] >= 5:
                    self.accounts[account_id]["status"] = "suspected_banned"
            
            self.accounts[account_id]["last_used"] = time.time()
            self.save_accounts()
    
    def check_account(self, account_id):
        if account_id not in self.accounts:
            return False, "الحساب غير موجود"
        
        # فحص فعالية الحساب
        cookies = self.accounts[account_id]["cookies"]
        try:
            cookie_str = '; '.join([f"{k}={v}" for k, v in cookies.items()])
            
            headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.6367.93 Safari/537.36",
                "Cookie": cookie_str,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
                "Accept-Language": "ar-IQ,ar;q=0.9,en-US;q=0.8,en;q=0.7",
            }
            
            response = requests.get(
                'https://www.tiktok.com/@tiktok',
                headers=headers,
                timeout=20,
                allow_redirects=True
            )
            
            # تحقق أكثر دقة من الحساب النشط
            if (response.status_code == 200 and 
                ("tiktok" in response.text.lower() or "userData" in response.text) and
                not "login" in response.url):
                self.accounts[account_id]["status"] = "active"
                self.accounts[account_id]["last_checked"] = time.time()
                self.save_accounts()
                return True, "الحساب فعال"
            else:
                self.accounts[account_id]["status"] = "inactive"
                self.save_accounts()
                return False, "الحساب غير فعال"
                
        except Exception as e:
            self.accounts[account_id]["status"] = "error"
            self.save_accounts()
            return False, f"خطأ في الفحص: {str(e)}"

# ------ إعدادات البوت ------ #
TOKEN = "8020231543:AAHFLDS8a77eqGA045YZFV8uQjvr34IvWrM"
ADMIN_IDS = [985612253]  # قائمة بمعرفات المسؤولين

# ------ إعدادات التيك توك ------ #
DEFAULT_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.6367.93 Safari/537.36",
    "x-tt-store-idc": "alisg",
    "x-tt-store-region": "iq",
    "x-tt-store-region-src": "uid",
    "Accept-Language": "ar-IQ,ar;q=0.9,en-US;q=0.8,en;q=0.7",
    "Referer": "https://www.tiktok.com/",
    "Origin": "https://www.tiktok.com",
    "Sec-Fetch-Dest": "empty",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Site": "same-site",
}

REASON_CODES = {
    # بلاغات الحسابات
    "انتحار أو إيذاء النفس": 909,
    "اختراق حساب": 910,
    "استغلال قاصر": 911,
    "محتوى مخالف": 912,
    "تنمر أو مضايقة": 913,
    
    # بلاغات الفيديو
    "عنف أو ضرر": 90084,
    "تحرش جنسي": 90085,
    "محتوى ضار أو خطير": 90086,
    "انتهاك حقوق النشر": 90087,
    "خطاب كراهية": 90088,
}

# إدارة الحسابات
account_manager = AccountManager()

# ------ دوال التوقيع المدمجة ------ #
def generate_signature(params, cookies):
    ts = int(time.time())
    param_str = urlencode(sorted(params.items()))
    
    # استخدام الكوكيز المخزنة مع توليد قيم ديناميكية
    dynamic_cookies = {
        "odin_tt": cookies.get("odin_tt", binascii.hexlify(os.urandom(64)).decode()[:128]),
        "msToken": cookies.get("msToken", binascii.hexlify(os.urandom(70)).decode()[:70]),
        "tt_csrf_token": cookies.get("tt_csrf_token", ''.join(random.choice('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789') for _ in range(36))),
        "sid_tt": cookies.get("sid_tt", hashlib.md5(str(time.time()).encode()).hexdigest()),
        "ttwid": cookies.get("ttwid", f"1%7C{binascii.hexlify(os.urandom(16)).decode()}%7C{int(time.time())}%7C{hashlib.sha256(os.urandom(32)).hexdigest()[:40]}")
    }
    
    return {
        "X-Gorgon": TTEncrypt.xgorgon(ts, params, cookies),
        "X-Ladon": TTEncrypt.xladon(ts),
        "X-Argus": TTEncrypt.xargus(params, ts, cookies),
        "X-Khronos": str(ts),
    }, dynamic_cookies

# ------ دوال معالجة الكوكيز ------ #
def parse_cookies_file(file_path):
    """تحليل ملف الكوكيز سواء كان بصيغة JSON أو TXT"""
    try:
        # محاولة تحميل كملف JSON أولاً
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read().strip()
            
        if content.startswith('{') and content.endswith('}'):
            try:
                return json.loads(content)
            except json.JSONDecodeError:
                # ليس JSON صالحاً، فلنجربه كملف نصي
                pass
        
        # تحليل كملف نصي (Netscape format)
        cookies = {}
        for line in content.split('\n'):
            line = line.strip()
            if line.startswith('#') or not line:
                continue
            
            # معالجة سطور ملف الكوكيز
            parts = line.split('\t')
            if len(parts) >= 7:
                cookie_name = parts[5].strip()
                cookie_value = parts[6].strip()
                
                # تجاهل الحقول الفارغة
                if cookie_name and cookie_value:
                    cookies[cookie_name] = cookie_value
                    
                    # معالجة القيم المشفرة
                    if cookie_name in ['ttwid', 'sessionid', 'sid_tt'] and '%' in cookie_value:
                        try:
                            cookies[cookie_name] = quote(cookie_value, safe='')
                        except:
                            cookies[cookie_name] = cookie_value
        
        # تسجيل الكوكيز التي تم تحليلها للتdebug
        logger.info(f"تم تحليل {len(cookies)} كوكيز من الملف")
        for name, value in cookies.items():
            logger.debug(f"كوكي: {name} = {value[:50]}...")
            
        return cookies
        
    except Exception as e:
        logger.error(f"خطأ في تحليل ملف الكوكيز: {e}")
        return None

# ------ دوال التيك توك ------ #
def get_tiktok_pk(account_link: str, cookies):
    try:
        if not account_link.startswith(('http', 'https')):
            if not account_link.startswith('@'):
                account_link = f'https://www.tiktok.com/@{account_link}'
            else:
                account_link = f'https://www.tiktok.com/{account_link}'
        
        username_match = re.search(r'(?:https?://)?(?:www\.)?tiktok\.com/@([^/?]+)', account_link)
        if not username_match:
            return None, "الرابط غير صحيح"
            
        username = username_match.group(1)
        
        # استخدام الكوكيز المقدمة
        cookie_str = '; '.join([f"{k}={v}" for k, v in cookies.items()])
        
        headers = {
            **DEFAULT_HEADERS,
            "Cookie": cookie_str
        }
        
        response = requests.get(
            f'https://www.tiktok.com/@{username}',
            headers=headers,
            timeout=20,
            allow_redirects=True
        )
        
        response.raise_for_status()
        
        # البحث عن معرف المستخدم في عدة أنماط
        uid_patterns = [
            r'"userInfo":{"user":{"id":"(\d+)"',
            r'"uid":"(\d+)"',
            r'"owner":{"id":"(\d+)"',
            r'uid=(\d+)',
            r'"userId":"(\d+)"',
            r'"id":"(\d+)"',
            r'"ownerId":"(\d+)"'
        ]
        
        for pattern in uid_patterns:
            uid_match = re.search(pattern, response.text)
            if uid_match:
                return uid_match.group(1), None
                
        return None, "لم يتم العثور على UID في الصفحة"
        
    except Exception as e:
        return None, f"خطأ: {str(e)}"

def get_video_info(video_link: str, cookies):
    try:
        if not video_link.startswith(('http', 'https')):
            video_link = f'https://www.tiktok.com/{video_link}'
        
        # استخدام الكوكيز المقدمة
        cookie_str = '; '.join([f"{k}={v}" for k, v in cookies.items()])
        
        headers = {
            **DEFAULT_HEADERS,
            "Cookie": cookie_str
        }
        
        response = requests.get(
            video_link,
            headers=headers,
            timeout=20,
            allow_redirects=True
        )
        
        response.raise_for_status()
        
        # البحث عن معرف الفيديو في الرابط
        video_id_match = re.search(r'/video/(\d+)', response.url)
        if video_id_match:
            return video_id_match.group(1), None
            
        # البحث عن معرف الفيديو في محتوى الصفحة
        video_id_patterns = [
            r'"id":"(\d+)"',
            r'video/(\d+)/',
            r'"videoId":"(\d+)"',
            r'"itemId":"(\d+)"'
        ]
        
        for pattern in video_id_patterns:
            video_match = re.search(pattern, response.text)
            if video_match:
                return video_match.group(1), None
                
        return None, "لم يتم العثور على معرف الفيديو"
        
    except Exception as e:
        return None, f"خطأ: {str(e)}"

def send_report(params_template, cookies, account_id=None):
    base_params = {
        "device_platform": "android",
        "os": "android",
        "channel": "googleplay",
        "aid": "1233",
        "app_name": "musical_ly",
        "version_code": "370805",
        "device_id": str(random.randint(10**14, 10**15)),
        "openudid": binascii.hexlify(os.urandom(8)).decode(),
        "cdid": str(uuid.uuid4()),
        "ts": str(int(time.time())),
        "_rticket": str(int(time.time() * 1000)),
    }

    params = {**base_params, **params_template}
    signature, dynamic_cookies = generate_signature(params, cookies)
    
    try:
        # إنشاء سلسلة الكوكيز للطلب
        cookie_str = '; '.join([f"{k}={v}" for k, v in {**cookies, **dynamic_cookies}.items()])
        
        response = requests.post(
            "https://api16-normal-c-alisg.tiktokv.com/aweme/v2/aweme/feedback/",
            data=params,
            headers={
                **DEFAULT_HEADERS,
                **signature,
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                "Cookie": cookie_str
            },
            timeout=20
        )
        
        result = response.json()
        success = result.get("status_code", 1) == 0
        
        # تحديث حالة الحساب
        if account_id:
            account_manager.update_account_status(account_id, success)
            
        return success
        
    except Exception as e:
        logger.error(f"خطأ في إرسال البلاغ: {e}")
        if account_id:
            account_manager.update_account_status(account_id, False)
        return False

# ------ دوال البوت ------ #
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in ADMIN_IDS:
        await update.message.reply_text("⚠️ أنت لست مسؤولاً عن هذا البوت.")
        return
    
    keyboard = [
        [InlineKeyboardButton("➕ إضافة حساب", callback_data="add_account")],
        [InlineKeyboardButton("🗑️ حذف حساب", callback_data="delete_account")],
        [InlineKeyboardButton("🔍 فحص الحسابات", callback_data="check_accounts")],
        [InlineKeyboardButton("👤 الإبلاغ عن حساب", callback_data="report_account")],
        [InlineKeyboardButton("🎥 الإبلاغ عن فيديo", callback_data="report_video")],
        [InlineKeyboardButton("📊 إحصائيات", callback_data="stats")]
    ]
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text("مرحباً! اختر أحد الخيارات:", reply_markup=reply_markup)

async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    if query.data == "add_account":
        await query.edit_message_text("أرسل ملف الكوكيز الخاص بالحساب (صيغة JSON أو TXT):")
        return ADD_ACCOUNT
        
    elif query.data == "delete_account":
        accounts = account_manager.get_accounts()
        if not accounts:
            await query.edit_message_text("لا توجد حسابات مخزنة.")
            return ConversationHandler.END
            
        keyboard = []
        for acc_id, acc_data in accounts.items():
            status = "✅" if acc_data.get("status") == "active" else "❌"
            keyboard.append([InlineKeyboardButton(f"{status} {acc_id}", callback_data=f"delete_{acc_id}")])
        
        keyboard.append([InlineKeyboardButton("رجوع", callback_data="back")])
        reply_markup = InlineKeyboardMarkup(keyboard)
        await query.edit_message_text("اختر الحساب المراد حذفه:", reply_markup=reply_markup)
        return DELETE_ACCOUNT
        
    elif query.data == "check_accounts":
        accounts = account_manager.get_accounts()
        if not accounts:
            await query.edit_message_text("لا توجد حسابات مخزنة.")
            return ConversationHandler.END
            
        # إرسال رسالة التحميل
        message = await query.edit_message_text("🔍 جاري فحص الحسابات...")
        
        results = ["🔍 نتائج فحص الحسابات:"]
        for acc_id, acc_data in accounts.items():
            is_valid, message_text = account_manager.check_account(acc_id)
            status = "✅" if is_valid else "❌"
            results.append(f"{status} {acc_id}: {message_text}")
            # تحديث الرسالة بشكل متزايد
            if len(results) % 3 == 0:  # تحديث كل 3 حسابات
                try:
                    await message.edit_text("\n".join(results) + "\n\n⏳ جاري فحص المزيد...")
                except BadRequest:
                    # الرسالة طويلة جداً، نستمر دون تحديث
                    pass
        
        await query.edit_message_text("\n".join(results))
        return ConversationHandler.END
        
    elif query.data == "report_account":
        await query.edit_message_text("أرسل رابط الحساب أو اسم المستخدم:")
        return REPORT_ACCOUNT
        
    elif query.data == "report_video":
        await query.edit_message_text("أرسل رابط الفيديو:")
        return REPORT_VIDEO
        
    elif query.data == "stats":
        accounts = account_manager.get_accounts()
        if not accounts:
            await query.edit_message_text("لا توجد حسابات مخزنة.")
            return ConversationHandler.END
            
        stats_text = "📊 إحصائيات الحسابات:\n\n"
        for acc_id, acc_data in accounts.items():
            status = "✅ نشط" if acc_data.get("status") == "active" else "❌ غير نشط"
            success = acc_data.get("success_count", 0)
            fails = acc_data.get("fail_count", 0)
            total = success + fails
            rate = (success / total * 100) if total > 0 else 0
            
            stats_text += f"• {acc_id}: {status}\n"
            stats_text += f"  ✓ نجاح: {success} | ✗ فشل: {fails} | نسبة: {rate:.1f}%\n\n"
            
        await query.edit_message_text(stats_text)
        return ConversationHandler.END
        
    elif query.data.startswith("delete_"):
        account_id = query.data.replace("delete_", "")
        if account_manager.delete_account(account_id):
            await query.edit_message_text(f"✅ تم حذف الحساب {account_id} بنجاح.")
        else:
            await query.edit_message_text(f"❌ فشل في حذف الحساب {account_id}. قد يكون الحساب غير موجود.")
        
        # العودة إلى قائمة الحذف
        return await button_handler(update, context)
        
    elif query.data == "back":
        await start(update, context)
        return ConversationHandler.END

async def add_account(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # إرسال رسالة تفيد بأن البوت يستلم الملف
    await update.message.reply_text("📥 جاري استلام ومعالجة ملف الكوكيز...")
    
    if update.message.document:
        # إنشاء ملف مؤقت
        with tempfile.NamedTemporaryFile(delete=False, suffix=".txt") as tmp_file:
            file_path = tmp_file.name
        
        try:
            file = await update.message.document.get_file()
            await update.message.reply_text("📥 جاري تحميل الملف...")
            await file.download_to_drive(file_path)
            
            # تحليل ملف الكوكيز
            await update.message.reply_text("🔍 جاري تحليل ملف الكوكيز...")
            cookies = parse_cookies_file(file_path)
            
            if not cookies:
                await update.message.reply_text("❌ فشل في تحليل ملف الكوكيز. تأكد من صحة الملف.")
                os.unlink(file_path)
                return ConversationHandler.END
            
            # التحقق من وجود الكوكيز الأساسية
            required_cookies = ['ttwid', 'sid_tt', 'sessionid']
            missing_cookies = [cookie for cookie in required_cookies if cookie not in cookies]
            
            if missing_cookies:
                await update.message.reply_text(f"❌ ملف الكوكيز لا يحتوي على الحقول المطلوبة: {', '.join(missing_cookies)}")
                os.unlink(file_path)
                return ConversationHandler.END
            
            # إنشاء معرف فريد للحساب
            account_id = f"account_{int(time.time())}_{random.randint(1000, 9999)}"
            success, message = account_manager.add_account(account_id, cookies)
            
            os.unlink(file_path)
            
            if success:
                await update.message.reply_text(f"✅ {message} - المعرف: {account_id}")
                
                # فحص الحساب تلقائياً بعد إضافته
                await update.message.reply_text("🔍 جاري فحص الحساب المضاف...")
                is_valid, check_msg = account_manager.check_account(account_id)
                status = "✅" if is_valid else "❌"
                await update.message.reply_text(f"{status} نتيجة الفحص: {check_msg}")
            else:
                await update.message.reply_text(f"❌ {message}")
            
        except Exception as e:
            logger.error(f"خطأ في معالجة الملف: {e}", exc_info=True)
            await update.message.reply_text(f"❌ حدث خطأ غير متوقع أثناء معالجة الملف: {str(e)}")
            if os.path.exists(file_path):
                os.unlink(file_path)
    else:
        await update.message.reply_text("❌ يجب إرسال ملف الكوكيز بصيغة JSON أو TXT.")
    
    return ConversationHandler.END

async def report_account(update: Update, context: ContextTypes.DEFAULT_TYPE):
    target = update.message.text.strip()
    context.user_data['report_target'] = target
    context.user_data['report_type'] = 'account'
    
    keyboard = []
    reasons = {k: v for k, v in REASON_CODES.items() if v < 90000}
    for name, code in reasons.items():
        keyboard.append([InlineKeyboardButton(name, callback_data=f"reason_{code}")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text("اختر نوع البلاغ:", reply_markup=reply_markup)
    
    return SELECT_REASON

async def report_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    target = update.message.text.strip()
    context.user_data['report_target'] = target
    context.user_data['report_type'] = 'video'
    
    keyboard = []
    reasons = {k: v for k, v in REASON_CODES.items() if v >= 90000}
    for name, code in reasons.items():
        keyboard.append([InlineKeyboardButton(name, callback_data=f"reason_{code}")])
    
    reply_markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text("اختر نوع البلاغ:", reply_markup=reply_markup)
    
    return SELECT_REASON

async def select_reason(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    reason_code = int(query.data.replace("reason_", ""))
    context.user_data['reason_code'] = reason_code
    
    await query.edit_message_text("أرسل عدد البلاغات المراد إرسالها من كل حساب (1-20):")
    return REPORT_COUNT

async def report_count(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        count = int(update.message.text.strip())
        if count < 1 or count > 20:
            await update.message.reply_text("❌ عدد البلاغات يجب أن يكون بين 1 و 20.")
            return REPORT_COUNT
        
        context.user_data['report_count'] = count
        await update.message.reply_text("أرسل الفاصل الزمني بين البلاغات (بالثواني، 2-30):")
        return REPORT_DELAY
        
    except ValueError:
        await update.message.reply_text("❌ يرجى إدخال رقم صحيح.")
        return REPORT_COUNT

async def report_delay(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        delay = float(update.message.text.strip())
        if delay < 2 or delay > 30:
            await update.message.reply_text("❌ الفاصل الزمني يجب أن يكون بين 2 و 30 ثانية.")
            return REPORT_DELAY
        
        context.user_data['report_delay'] = delay
        
        # عرض معلومات التقرير
        report_type = context.user_data['report_type']
        target = context.user_data['report_target']
        reason_code = context.user_data['reason_code']
        count = context.user_data['report_count']
        delay = context.user_data['report_delay']
        
        reason_name = next((k for k, v in REASON_CODES.items() if v == reason_code), "غير معروف")
        
        # الحصول على عدد الحسابات النشطة
        active_accounts = account_manager.get_active_accounts()
        account_count = len(active_accounts)
        total_reports = count * account_count
        
        report_info = f"""
📋 معلومات التقرير:

النوع: {'حساب' if report_type == 'account' else 'فيديو'}
الهدف: {target}
السبب: {reason_name} (كود: {reason_code})
عدد الحسابات النشطة: {account_count}
عدد البلاغات: {count} من كل حساب (المجموع: {total_reports})
الفاصل الزمني: {delay} ثانية
        """
        
        keyboard = [[InlineKeyboardButton("▶️ بدء التنفيذ", callback_data="start_report")]]
        reply_markup = InlineKeyboardMarkup(keyboard)
        
        await update.message.reply_text(report_info, reply_markup=reply_markup)
        
        return START_REPORT
        
    except ValueError:
        await update.message.reply_text("❌ يرجى إدخال رقم صحيح.")
        return REPORT_DELAY

async def start_report(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    
    # جمع المعلومات من context.user_data
    report_type = context.user_data.get('report_type')
    target = context.user_data.get('report_target')
    reason_code = context.user_data.get('reason_code')
    count = context.user_data.get('report_count')
    delay = context.user_data.get('report_delay')
    
    if not all([report_type, target, reason_code, count, delay]):
        await query.edit_message_text("❌ بيانات التقرير غير مكتملة. يرجى البدء من جديد.")
        return ConversationHandler.END
    
    # الحصول على الحسابات النشطة فقط
    accounts = account_manager.get_active_accounts()
    if not accounts:
        await query.edit_message_text("❌ لا توجد حسابات نشطة للاستخدام.")
        return ConversationHandler.END
    
    # إرسال رسالة البدء
    message = await query.edit_message_text("⏳ جاري بدء عملية الإبلاغ في الخلفية...")
    
    # تخزين معرف الرسالة لتحديثها لاحقاً
    context.user_data['report_message_id'] = message.message_id
    
    # إنشاء موضوع منفصل للتنفيذ حتى لا يتم تجميد البوت
    thread = threading.Thread(
        target=execute_reports,
        args=(report_type, target, reason_code, count, delay, accounts, context, query.message.chat_id)
    )
    thread.daemon = True
    thread.start()
    
    return ConversationHandler.END

def execute_reports(report_type, target, reason_code, count, delay, accounts, context, chat_id):
    # هذه الدالة تعمل في thread منفصل
    total_reports = 0
    successful_reports = 0
    active_accounts = len(accounts)
    
    # الحصول على معرف الهدف
    target_id = None
    error_message = None
    
    # استخدام أول حساب للحصول على معرف الهدف
    first_account_id = next(iter(accounts.keys()))
    first_account = accounts[first_account_id]
    
    try:
        # تحديث حالة التقدم
        asyncio.run_coroutine_threadsafe(
            context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=context.user_data['report_message_id'],
                text="⏳ جاري الحصول على معلومات الهدف..."
            ),
            context.application.loop
        ).result()
        
        if report_type == 'account':
            target_id, error_message = get_tiktok_pk(target, first_account['cookies'])
        else:
            target_id, error_message = get_video_info(target, first_account['cookies'])
        
        if not target_id:
            # إرسال رسالة الخطأ عبر البوت
            asyncio.run_coroutine_threadsafe(
                context.bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=context.user_data['report_message_id'],
                    text=f"❌ فشل في الحصول على الهدف: {error_message}"
                ),
                context.application.loop
            ).result()
            return
        
        # تحديث حالة التقدم
        asyncio.run_coroutine_threadsafe(
            context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=context.user_data['report_message_id'],
                text=f"✅ تم الحصول على الهدف: {target_id}\n⏳ جاري بدء عملية الإبلاغ..."
            ),
            context.application.loop
        ).result()
        
        # إعداد معلمات التقرير
        if report_type == 'account':
            params_template = {
                "report_type": "user",
                "object_id": target_id,
                "owner_id": target_id,
                "reason": str(reason_code),
                "report_desc": "انتهاك شروط الخدمة",
            }
        else:
            params_template = {
                "report_type": "video",
                "object_id": target_id,
                "reason": str(reason_code),
                "report_desc": "انتهاك شروط الخدمة",
                "group_id": target_id,
            }
        
        # تنفيذ البلاغات من جميع الحسابات
        current_account = 1
        
        for account_id, account_data in accounts.items():
            cookies = account_data['cookies']
            
            # تحديث حالة التقدم
            asyncio.run_coroutine_threadsafe(
                context.bot.edit_message_text(
                    chat_id=chat_id,
                    message_id=context.user_data['report_message_id'],
                    text=f"⏳ جاري الإبلاغ من الحساب {current_account}/{active_accounts}..."
                ),
                context.application.loop
            ).result()
            
            account_success = 0
            account_fail = 0
            
            for i in range(count):
                success = send_report(params_template, cookies, account_id)
                total_reports += 1
                if success:
                    successful_reports += 1
                    account_success += 1
                else:
                    account_fail += 1
                
                # تحديث حالة التقدم
                if (i + 1) % 3 == 0 or (i + 1) == count:
                    try:
                        asyncio.run_coroutine_threadsafe(
                            context.bot.edit_message_text(
                                chat_id=chat_id,
                                message_id=context.user_data['report_message_id'],
                                text=f"⏳ الحساب {current_account}/{active_accounts}: {i+1}/{count} بلاغ\n✓ {account_success} | ✗ {account_fail}\n✅ الإجمالي: {successful_reports}/{total_reports}"
                            ),
                            context.application.loop
                        ).result()
                    except:
                        # تجاهل أخطاء التحديث
                        pass
                
                time.sleep(delay + random.uniform(-1, 1))  # إضافة تباين عشوائي
            
            current_account += 1
        
        # إرسال النتائج
        success_rate = (successful_reports / total_reports) * 100 if total_reports > 0 else 0
        result_text = f"""
✅ تم الانتهاء من عملية الإبلاغ

النتيجة: {successful_reports}/{total_reports} نجاح
نسبة النجاح: {success_rate:.1f}%
عدد الحسابات المستخدمة: {active_accounts}
        """
        
        asyncio.run_coroutine_threadsafe(
            context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=context.user_data['report_message_id'],
                text=result_text
            ),
            context.application.loop
        ).result()
        
    except Exception as e:
        error_text = f"❌ حدث خطأ غير متوقع أثناء التنفيذ: {str(e)}"
        logger.error(error_text)
        asyncio.run_coroutine_threadsafe(
            context.bot.edit_message_text(
                chat_id=chat_id,
                message_id=context.user_data['report_message_id'],
                text=error_text
            ),
            context.application.loop
        ).result()

async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("تم إلغاء العملية.")
    return ConversationHandler.END

async def error_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    logger.error(f"حدث خطأ: {context.error}")
    if update and update.effective_message:
        await update.effective_message.reply_text("❌ حدث خطأ غير متوقع. يرجى المحاولة مرة أخرى.")

def main():
    # إنشاء تطبيق البوت
    application = Application.builder().token(TOKEN).build()
    
    # إضافة معالج المحادثة
    conv_handler = ConversationHandler(
        entry_points=[CommandHandler('start', start)],
        states={
            ADD_ACCOUNT: [MessageHandler(filters.Document.ALL | filters.TEXT, add_account)],
            DELETE_ACCOUNT: [CallbackQueryHandler(button_handler, pattern="^delete_|back$")],
            REPORT_ACCOUNT: [MessageHandler(filters.TEXT, report_account)],
            REPORT_VIDEO: [MessageHandler(filters.TEXT, report_video)],
            SELECT_REASON: [CallbackQueryHandler(select_reason, pattern="^reason_")],
            REPORT_COUNT: [MessageHandler(filters.TEXT, report_count)],
            REPORT_DELAY: [MessageHandler(filters.TEXT, report_delay)],
            START_REPORT: [CallbackQueryHandler(start_report, pattern="^start_report$")],
        },
        fallbacks=[CommandHandler('cancel', cancel)],
    )
    
    application.add_handler(conv_handler)
    application.add_handler(CallbackQueryHandler(button_handler))
    application.add_error_handler(error_handler)
    
    # بدء البوت
    print("البوت يعمل...")
    application.run_polling()

if __name__ == '__main__':
    main()