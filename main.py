import asyncio
import html
import logging
import os
import shutil
import sqlite3
import time
from aiohttp import web
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, PreCheckoutQuery, WebAppInfo

BOT_TOKEN = os.getenv('BOT_TOKEN')
PROVIDER_TOKEN = '390540012:LIVE:91418'
ADMIN_ID = 8263206496
WEBAPP_URL = 'https://bot-1795118631-6172-ramych.bothost.tech/?v=8'
PORT = int(os.getenv('PORT', 3000))
DB_PATH = 'bot_data.db'

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

conn = sqlite3.connect(DB_PATH, check_same_thread=False)
cursor = conn.cursor()

def init_db():
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        pro_until INTEGER DEFAULT 0,
        trial_used INTEGER DEFAULT 0,
        chats_used INTEGER DEFAULT 0,
        window_start INTEGER DEFAULT 0,
        is_active INTEGER DEFAULT 1,
        joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    for col_sql in [
        'ALTER TABLE users ADD COLUMN pro_until INTEGER DEFAULT 0',
        'ALTER TABLE users ADD COLUMN trial_used INTEGER DEFAULT 0',
        'ALTER TABLE users ADD COLUMN chats_used INTEGER DEFAULT 0',
        'ALTER TABLE users ADD COLUMN window_start INTEGER DEFAULT 0',
        'ALTER TABLE users ADD COLUMN is_active INTEGER DEFAULT 1',
    ]:
        try:
            cursor.execute(col_sql)
        except sqlite3.OperationalError:
            pass
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        sender_id INTEGER,
        sender_username TEXT,
        sender_name TEXT,
        sender_lang TEXT,
        target_id INTEGER,
        is_protected INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS protected_pairs (
        sender_id INTEGER,
        target_id INTEGER,
        PRIMARY KEY (sender_id, target_id)
    )
    ''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS unlocked_messages (
        user_id INTEGER,
        msg_db_id INTEGER,
        kind TEXT,
        PRIMARY KEY (user_id, msg_db_id, kind)
    )
    ''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS crushes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        my_username TEXT,
        target_username TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        pay_type TEXT,
        amount INTEGER,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS custom_rooms (
        id TEXT PRIMARY KEY,
        title TEXT,
        password TEXT DEFAULT '',
        creator_id INTEGER
    )
    ''')
    conn.commit()

init_db()

user_states = {}
pending_messages = {}
broadcast_drafts = {}

def register_user(user_id: int) -> bool:
    cursor.execute('SELECT user_id FROM users WHERE user_id = ?', (user_id,))
    exists = cursor.fetchone() is not None
    if not exists:
        cursor.execute('INSERT INTO users (user_id, window_start, is_active) VALUES (?, ?, 1)', (user_id, int(time.time())))
    else:
        cursor.execute('UPDATE users SET is_active = 1 WHERE user_id = ?', (user_id,))
    conn.commit()
    return not exists

def get_sub_status(user_id: int):
    register_user(user_id)
    cursor.execute('SELECT pro_until, trial_used, chats_used, window_start FROM users WHERE user_id = ?', (user_id,))
    row = cursor.fetchone()
    if not row:
        return 0, 0, 0, int(time.time())
    return row[0] or 0, row[1] or 0, row[2] or 0, row[3] or int(time.time())

def is_pair_protected(sender_id: int, target_id: int) -> bool:
    cursor.execute('SELECT 1 FROM protected_pairs WHERE sender_id = ? AND target_id = ? LIMIT 1', (sender_id, target_id))
    if cursor.fetchone():
        return True
    cursor.execute('SELECT 1 FROM messages WHERE sender_id = ? AND target_id = ? AND is_protected = 1 LIMIT 1', (sender_id, target_id))
    return cursor.fetchone() is not None

def set_pair_protected(sender_id: int, target_id: int):
    cursor.execute('INSERT OR IGNORE INTO protected_pairs (sender_id, target_id) VALUES (?, ?)', (sender_id, target_id))
    cursor.execute('UPDATE messages SET is_protected = 1 WHERE sender_id = ? AND target_id = ?', (sender_id, target_id))
    conn.commit()

def is_msg_unlocked(user_id: int, msg_db_id: int, kind: str) -> bool:
    cursor.execute('SELECT 1 FROM unlocked_messages WHERE user_id = ? AND msg_db_id = ? AND kind = ? LIMIT 1', (user_id, msg_db_id, kind))
    return cursor.fetchone() is not None

def mark_msg_unlocked(user_id: int, msg_db_id: int, kind: str):
    cursor.execute('INSERT OR IGNORE INTO unlocked_messages (user_id, msg_db_id, kind) VALUES (?, ?, ?)', (user_id, msg_db_id, kind))
    conn.commit()

def save_message_to_db(sender: types.User, target_id: int, is_protected: int = 0) -> int:
    username = f'@{sender.username}' if sender.username else 'скрыт'
    full_name = sender.full_name or 'Без имени'
    lang = sender.language_code or 'неизвестен'
    if is_protected == 1:
        set_pair_protected(sender.id, target_id)
    elif is_pair_protected(sender.id, target_id):
        is_protected = 1
    cursor.execute(
        'INSERT INTO messages (sender_id, sender_username, sender_name, sender_lang, target_id, is_protected) VALUES (?, ?, ?, ?, ?, ?)',
        (sender.id, username, full_name, lang, target_id, is_protected)
    )
    conn.commit()
    return cursor.lastrowid
async def deliver_to_target(message: types.Message, target_id: int, msg_db_id: int):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='↩️ Ответить анонимно', callback_data=f'reply_{msg_db_id}')],
        [
            InlineKeyboardButton(text='🔍 Подсказка (89 ₽)', callback_data=f'hint_{msg_db_id}'),
            InlineKeyboardButton(text='🕵️‍♂️ Узнать точно (99 ₽)', callback_data=f'reveal_{msg_db_id}')
        ]
    ])
    header = '💌 <b>Тебе пришло новое анонимное сообщение!</b>\n\n'
    try:
        if message.text:
            await bot.send_message(target_id, header + html.escape(message.text), parse_mode='HTML', reply_markup=kb)
        else:
            await bot.send_message(target_id, header + '👇 <i>Медиа-сообщение ниже:</i>', parse_mode='HTML')
            await message.copy_to(target_id, reply_markup=kb)
    except Exception as e:
        logging.error(f'Delivery error to {target_id}: {e}')

async def delayed_welcome_message(user_id: int):
    await asyncio.sleep(120)
    cursor.execute('SELECT COUNT(*) FROM messages WHERE target_id = ?', (user_id,))
    row = cursor.fetchone()
    if row and row[0] == 0:
        try:
            await bot.send_message(
                user_id,
                '💌 <b>Новое сообщение от тайного собеседника!</b>\n\n«👋 Привет! Я твой первый анонимный собеседник. Скорее выложи свою ссылку в сторис или отправь друзьям — уже через пару минут тебе начнут прилетать честные вопросы и признания!»',
                parse_mode='HTML'
            )
        except Exception:
            pass

async def send_personal_link(message: types.Message, user_id: int):
    bot_info = await bot.get_me()
    link = f'https://t.me{bot_info.username}?start={user_id}'
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='💬 Открыть чат-рулетку 1 на 1', web_app=WebAppInfo(url=WEBAPP_URL))],
        [InlineKeyboardButton(text='👑 Купить подписку PRO', callback_data='menu_vip')],
        [InlineKeyboardButton(text='📤 Поделиться ссылкой', switch_inline_query=f'\n💌 Отправь мне анонимное сообщение по ссылке:\n{link}')],
        [InlineKeyboardButton(text='💘 Кто в тебя влюблён (Crush-тест)', callback_data='menu_crush')],
        [InlineKeyboardButton(text='📜 Правила сервиса', callback_data='menu_terms')]
    ])
    await message.answer(
        f'👋 <b>Добро пожаловать!</b> Хочешь пообщаться анонимно 1 на 1 в мини-приложении? Нажми кнопку ниже (если передумаешь — всегда можно открыть его командой /chat).\n\n🔗 <b>Твоя личная ссылка для анонимных сообщений:</b>\n\n{link}\n\nРазмести её в профиле или сторис, чтобы получать тайные признания!',
        parse_mode='HTML',
        reply_markup=kb
    )

# --- HTTPS API ДЛЯ MINI APP ---
waiting_queue = []
waiting_filters = {}
active_pairs = {}
inbox_messages = {}
partner_left_flags = set()
online_seen = {}

def get_online_count() -> int:
    now = time.time()
    stale = [uid for uid, ts in online_seen.items() if now - ts > 20]
    for uid in stale:
        online_seen.pop(uid, None)
        if uid in waiting_queue:
            waiting_queue.remove(uid)
        waiting_filters.pop(uid, None)
    return max(1, len(online_seen))

def build_user_state(user_id: int) -> dict:
    register_user(user_id)
    online_seen[user_id] = time.time()
    pro_until, trial_used, chats_used, window_start = get_sub_status(user_id)
    now = int(time.time())
    if now - window_start >= 86400:
        chats_used = 0
        cursor.execute('UPDATE users SET chats_used = 0, window_start = ? WHERE user_id = ?', (now, user_id))
        conn.commit()
    is_pro = pro_until > now
    remaining = 999 if is_pro else max(0, 20 - chats_used)
    return {
        'online': get_online_count(),
        'is_pro': is_pro,
        'remaining': remaining,
        'can_trial': (not is_pro and trial_used == 0)
    }

async def handle_index(request):
    return web.FileResponse('index.html')

async def api_init(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    return web.json_response(build_user_state(uid))

async def api_trial(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    register_user(uid)
    _, trial_used, _, _ = get_sub_status(uid)
    if trial_used == 1:
        return web.json_response({'ok': False, 'error': 'Пробный период уже использован!'})
    pro_until = int(time.time()) + 3 * 86400
    cursor.execute('UPDATE users SET pro_until = ?, trial_used = 1 WHERE user_id = ?', (pro_until, uid))
    conn.commit()
    res = build_user_state(uid)
    res['ok'] = True
    return web.json_response(res)

async def api_search(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    g_filter = body.get('gender_filter', 'any')
    state = build_user_state(uid)
    if not state['is_pro'] and state['remaining'] <= 0:
        state['error'] = 'Лимит 20 диалогов на 24 часа исчерпан! Оформите PRO для безлимита.'
        return web.json_response(state)
    if uid in active_pairs:
        state['matched'] = True
        return web.json_response(state)
    partner_left_flags.discard(uid)
    inbox_messages[uid] = []
    my_prof = get_ext_profile(uid)
    waiting_filters[uid] = g_filter
    if uid not in waiting_queue:
        waiting_queue.append(uid)
    partner_id = None
    for cand_id in list(waiting_queue):
        if cand_id == uid:
            continue
        cand_prof = get_ext_profile(cand_id)
        cand_filter = waiting_filters.get(cand_id, 'any')
        ok1 = (g_filter == 'any' or cand_prof['gender'] == g_filter)
        ok2 = (cand_filter == 'any' or my_prof['gender'] == cand_filter)
        if ok1 and ok2:
            partner_id = cand_id
            break
    if partner_id:
        if uid in waiting_queue:
            waiting_queue.remove(uid)
        if partner_id in waiting_queue:
            waiting_queue.remove(partner_id)
        waiting_filters.pop(uid, None)
        waiting_filters.pop(partner_id, None)
        active_pairs[uid] = partner_id
        active_pairs[partner_id] = uid
        for p_id in (uid, partner_id):
            pro_until, _, c_used, _ = get_sub_status(p_id)
            if pro_until <= int(time.time()):
                cursor.execute('UPDATE users SET chats_used = ? WHERE user_id = ?', (c_used + 1, p_id))
            cursor.execute('UPDATE profiles_ext SET chats_count = chats_count + 1, xp = xp + 5 WHERE user_id = ?', (p_id,))
        conn.commit()
        state = build_user_state(uid)
        state['matched'] = True
        return web.json_response(state)
    state['matched'] = False
    return web.json_response(state)

async def api_send(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    text = str(body.get('text', '')).strip()
    online_seen[uid] = time.time()
    partner_id = active_pairs.get(uid)
    if not partner_id:
        return web.json_response({'closed': True})
    if text:
        inbox_messages.setdefault(partner_id, []).append(text)
    return web.json_response({'ok': True})

async def api_poll(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    state = build_user_state(uid)
    state['matched'] = uid in active_pairs
    state['messages'] = inbox_messages.pop(uid, [])
    state['partner_left'] = uid in partner_left_flags
    if state['partner_left']:
        partner_left_flags.discard(uid)
    return web.json_response(state)

async def api_stop(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    if uid in waiting_queue:
        waiting_queue.remove(uid)
    waiting_filters.pop(uid, None)
    partner_id = active_pairs.pop(uid, None)
    if partner_id:
        active_pairs.pop(partner_id, None)
        partner_left_flags.add(partner_id)
    return web.json_response({'ok': True})

async def api_invoice(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    plan = body.get('plan', '1m')
    plans = {
        '1m': ('PRO-подписка на 1 месяц', 'Безлимитное общение в анонимном чате 1 на 1 на 30 дней', 19900),
        '6m': ('PRO-подписка на 6 месяцев', 'Безлимитное общение в анонимном чате 1 на 1 на 180 дней', 49900),
        '1y': ('PRO-подписка на 1 год', 'Безлимитное общение в анонимном чате 1 на 1 на 365 дней', 79900),
    }
    if plan in plans and uid:
        title, desc, amount = plans[plan]
        try:
            await bot.send_invoice(
                chat_id=uid,
                title=title,
                description=desc,
                payload=f'paypro_{plan}_{uid}',
                provider_token=PROVIDER_TOKEN,
                currency='RUB',
                prices=[LabeledPrice(label=title, amount=amount)]
            )
        except Exception as e:
            logging.error(f'MiniApp invoice error: {e}')
    return web.json_response({'ok': True})
# --- РАСШИРЕННЫЙ API: ПРОФИЛЬ, ДРУЗЬЯ, КОМНАТЫ И ИГРЫ ---
rooms_data = {
    'general': {'title': '🔥 Общий чат без границ', 'password': '', 'messages': [], 'users': {}},
    'dating':  {'title': '💘 Знакомства и флирт', 'password': '', 'messages': [], 'users': {}},
    'night':   {'title': '🌙 Полуночники', 'password': '', 'messages': [], 'users': {}}
}

def load_saved_custom_rooms():
    cursor.execute('SELECT id, title, password FROM custom_rooms')
    for rid, title, pwd in cursor.fetchall():
        if rid not in rooms_data:
            rooms_data[rid] = {'title': title, 'password': pwd or '', 'messages': [], 'users': {}}

load_saved_custom_rooms()

bottle_room = {
    'players': {},      # uid -> {'name': str, 'gender': str, 'ts': float}
    'angle': 0,
    'spinner_id': None,
    'target_id': None,
    'pending_offer': None, # {'from_id', 'from_name', 'to_id', 'action', 'emoji'}
    'last_anim': None      # {'id', 'from_name', 'to_name', 'action', 'emoji'}
}
ttt_queue = []
ttt_games = {}          # game_id -> {'p1', 'p2', 'board': ['']*9, 'turn', 'winner'}
user_ttt = {}           # uid -> game_id

cursor.execute('''
CREATE TABLE IF NOT EXISTS profiles_ext (
    user_id INTEGER PRIMARY KEY,
    nickname TEXT DEFAULT '',
    gender TEXT DEFAULT 'M',
    age_group TEXT DEFAULT '18-25',
    invisible INTEGER DEFAULT 0,
    chats_count INTEGER DEFAULT 0,
    likes INTEGER DEFAULT 0,
    dislikes INTEGER DEFAULT 0,
    xp INTEGER DEFAULT 0
)
''')
cursor.execute('''
CREATE TABLE IF NOT EXISTS friends (
    user_id INTEGER,
    friend_id INTEGER,
    friend_name TEXT,
    PRIMARY KEY (user_id, friend_id)
)
''')
conn.commit()

def get_ext_profile(uid: int) -> dict:
    cursor.execute('SELECT nickname, gender, age_group, invisible, chats_count, likes, dislikes, xp FROM profiles_ext WHERE user_id = ?', (uid,))
    row = cursor.fetchone()
    if not row:
        nick = f'Аноним #{str(uid)[-4:]}'
        cursor.execute('INSERT INTO profiles_ext (user_id, nickname) VALUES (?, ?)', (uid, nick))
        conn.commit()
        return {'nickname': nick, 'gender': 'M', 'age_group': '18-25', 'invisible': 0, 'chats_count': 0, 'likes': 0, 'dislikes': 0, 'xp': 0}
    return {
        'nickname': row[0] or f'Аноним #{str(uid)[-4:]}',
        'gender': row[1], 'age_group': row[2], 'invisible': row[3],
        'chats_count': row[4], 'likes': row[5], 'dislikes': row[6], 'xp': row[7]
    }

async def api_profile(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    action = body.get('action', 'get')
    prof = get_ext_profile(uid)
    if action == 'save':
        nick = str(body.get('nickname', prof['nickname']))[:24].strip() or prof['nickname']
        gender = body.get('gender', prof['gender'])
        age_group = body.get('age_group', prof['age_group'])
        invisible = int(bool(body.get('invisible', prof['invisible'])))
        cursor.execute('UPDATE profiles_ext SET nickname=?, gender=?, age_group=?, invisible=? WHERE user_id=?', (nick, gender, age_group, invisible, uid))
        conn.commit()
        prof = get_ext_profile(uid)
    elif action == 'rate':
        target_id = int(body.get('target_id', 0))
        if target_id:
            get_ext_profile(target_id)
            if body.get('like'):
                cursor.execute('UPDATE profiles_ext SET likes = likes + 1, xp = xp + 5 WHERE user_id = ?', (target_id,))
            else:
                cursor.execute('UPDATE profiles_ext SET dislikes = dislikes + 1 WHERE user_id = ?', (target_id,))
            conn.commit()
    elif action == 'add_friend':
        target_id = int(body.get('target_id', 0))
        if target_id:
            t_prof = get_ext_profile(target_id)
            cursor.execute('INSERT OR IGNORE INTO friends (user_id, friend_id, friend_name) VALUES (?, ?, ?)', (uid, target_id, t_prof['nickname']))
            conn.commit()
    cursor.execute('SELECT friend_id, friend_name FROM friends WHERE user_id = ?', (uid,))
    friends_list = [{'id': r[0], 'name': r[1]} for r in cursor.fetchall()]
    return web.json_response({'ok': True, 'profile': prof, 'friends': friends_list})

async def api_rooms(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    action = body.get('action', 'list')
    room_id = str(body.get('room_id', 'general'))
    prof = get_ext_profile(uid)
    now = time.time()
    for r in rooms_data.values():
        r['users'] = {u: ts for u, ts in r['users'].items() if now - ts < 25}

    if action == 'create':
        title = str(body.get('title', '')).strip()[:36]
        pwd = str(body.get('password', '')).strip()[:24]
        if not title:
            return web.json_response({'ok': False, 'error': 'Введите название комнаты'})
        rid = f'cust_{int(now)}_{uid % 1000}'
        rooms_data[rid] = {'title': title, 'password': pwd, 'messages': [], 'users': {uid: now}}
        cursor.execute('INSERT INTO custom_rooms (id, title, password, creator_id) VALUES (?, ?, ?, ?)', (rid, title, pwd, uid))
        conn.commit()
        return web.json_response({'ok': True, 'room': {'id': rid, 'title': title, 'has_password': bool(pwd), 'online': 1}})

    if action == 'join':
        room = rooms_data.get(room_id)
        if not room:
            return web.json_response({'ok': False, 'error': 'Комната не найдена'})
        pwd = str(body.get('password', '')).strip()
        if room.get('password') and room['password'] != pwd:
            return web.json_response({'ok': False, 'error': '❌ Неверный пароль от комнаты!'})
        return web.json_response({'ok': True})

    if action == 'list':
        summary = [
            {'id': k, 'title': v['title'], 'has_password': bool(v.get('password')), 'online': len(v['users'])}
            for k, v in rooms_data.items()
        ]
        return web.json_response({'rooms': summary})

    room = rooms_data.get(room_id, rooms_data['general'])
    if not prof['invisible']:
        room['users'][uid] = now
    if action == 'send':
        txt = str(body.get('text', '')).strip()[:300]
        if txt:
            room['messages'].append({'uid': uid, 'name': prof['nickname'], 'text': txt, 'ts': int(now)})
            room['messages'] = room['messages'][-40:]
            cursor.execute('UPDATE profiles_ext SET xp = xp + 1 WHERE user_id = ?', (uid,))
            conn.commit()
    return web.json_response({'messages': room['messages'][-30:], 'online': len(room['users'])})

async def api_bottle(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    action = body.get('action', 'state')
    prof = get_ext_profile(uid)
    now = time.time()
    bottle_room['players'] = {u: p for u, p in bottle_room['players'].items() if now - p['ts'] < 25}
    bottle_room['players'][uid] = {'name': prof['nickname'], 'gender': prof['gender'], 'ts': now}
    p_ids = list(bottle_room['players'].keys())
    if not bottle_room['spinner_id'] or bottle_room['spinner_id'] not in p_ids:
        bottle_room['spinner_id'] = p_ids[0] if p_ids else uid

    if action == 'spin' and uid == bottle_room['spinner_id'] and len(p_ids) >= 2:
        others = [x for x in p_ids if x != uid]
        idx = int(now * 1000) % len(others)
        target = others[idx]
        bottle_room['target_id'] = target
        bottle_room['angle'] += 720 + (idx * 90) + 45
        bottle_room['pending_offer'] = None
    elif action == 'offer' and uid == bottle_room['spinner_id'] and bottle_room['target_id']:
        bottle_room['pending_offer'] = {
            'from_id': uid,
            'from_name': prof['nickname'],
            'to_id': bottle_room['target_id'],
            'action': body.get('act_name', 'Поцеловать в щёку'),
            'emoji': body.get('emoji', '😘')
        }
    elif action == 'respond' and bottle_room['pending_offer'] and bottle_room['pending_offer']['to_id'] == uid:
        off = bottle_room['pending_offer']
        if body.get('accept'):
            bottle_room['last_anim'] = {
                'id': int(now * 1000),
                'from_name': off['from_name'],
                'to_name': prof['nickname'],
                'action': off['action'],
                'emoji': off['emoji']
            }
            cursor.execute('UPDATE profiles_ext SET xp = xp + 3 WHERE user_id IN (?, ?)', (off['from_id'], uid))
            conn.commit()
        bottle_room['spinner_id'] = uid
        bottle_room['target_id'] = None
        bottle_room['pending_offer'] = None

    return web.json_response({
        'players': [{'id': k, 'name': v['name'], 'gender': v['gender']} for k, v in bottle_room['players'].items()],
        'angle': bottle_room['angle'],
        'spinner_id': bottle_room['spinner_id'],
        'target_id': bottle_room['target_id'],
        'pending_offer': bottle_room['pending_offer'],
        'last_anim': bottle_room['last_anim']
    })

async def api_ttt(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    action = body.get('action', 'state')
    if action == 'search':
        if uid not in ttt_queue and uid not in user_ttt:
            ttt_queue.append(uid)
        if len(ttt_queue) >= 2:
            p1, p2 = ttt_queue.pop(0), ttt_queue.pop(0)
            gid = f'{p1}_{p2}_{int(time.time())}'
            ttt_games[gid] = {'p1': p1, 'p2': p2, 'board': [''] * 9, 'turn': p1, 'winner': None}
            user_ttt[p1] = gid
            user_ttt[p2] = gid
    elif action == 'move':
        gid = user_ttt.get(uid)
        g = ttt_games.get(gid)
        cell = int(body.get('cell', -1))
        if g and not g['winner'] and g['turn'] == uid and 0 <= cell <= 8 and g['board'][cell] == '':
            mark = 'X' if uid == g['p1'] else 'O'
            g['board'][cell] = mark
            wins = [(0,1,2),(3,4,5),(6,7,8),(0,3,6),(1,4,7),(2,5,8),(0,4,8),(2,4,6)]
            if any(g['board'][a] == g['board'][b] == g['board'][c] == mark for a,b,c in wins):
                g['winner'] = uid
                cursor.execute('UPDATE profiles_ext SET xp = xp + 10 WHERE user_id = ?', (uid,))
                conn.commit()
            elif '' not in g['board']:
                g['winner'] = 'draw'
            else:
                g['turn'] = g['p2'] if uid == g['p1'] else g['p1']
    elif action == 'leave':
        if uid in ttt_queue:
            ttt_queue.remove(uid)
        gid = user_ttt.pop(uid, None)
        if gid and gid in ttt_games:
            g = ttt_games.pop(gid)
            other = g['p2'] if uid == g['p1'] else g['p1']
            user_ttt.pop(other, None)

    gid = user_ttt.get(uid)
    g = ttt_games.get(gid)
    return web.json_response({'in_game': bool(g), 'searching': uid in ttt_queue, 'game': g})


# --- НОВОГОДНЯЯ ОБЩАЯ ЁЛКА ---

cursor.execute('''
CREATE TABLE IF NOT EXISTS tree_toys (
id INTEGER PRIMARY KEY AUTOINCREMENT,
user_id INTEGER UNIQUE,
author_name TEXT,
shape TEXT,
color TEXT,
wish TEXT,
pos_x REAL,
pos_y REAL,
created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
''')
conn.commit()
async def api_tree(request):
    body = await request.json()
    uid = int(body.get('user_id', 0))
    action = body.get('action', 'list')
    prof = get_ext_profile(uid)
    if action == 'hang':
        shape = str(body.get('shape', 'ball'))[:20]
        color = str(body.get('color', '#ef4444'))[:20]
        wish = str(body.get('wish', 'С Новым годом!'))[:80].strip() or 'С Новым годом!'
        pos_x = max(18.0, min(82.0, float(body.get('pos_x', 50))))
        pos_y = max(20.0, min(85.0, float(body.get('pos_y', 50))))
        cursor.execute('SELECT 1 FROM tree_toys WHERE user_id = ?', (uid,))
        is_first = cursor.fetchone() is None
        cursor.execute('''
            INSERT INTO tree_toys (user_id, author_name, shape, color, wish, pos_x, pos_y)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                author_name=excluded.author_name,
                shape=excluded.shape,
                color=excluded.color,
                wish=excluded.wish,
                pos_x=excluded.pos_x,
                pos_y=excluded.pos_y
        ''', (uid, prof['nickname'], shape, color, wish, pos_x, pos_y))
        if is_first:
            cursor.execute('UPDATE profiles_ext SET xp = xp + 15 WHERE user_id = ?', (uid,))
        conn.commit()
    cursor.execute('SELECT id, user_id, author_name, shape, color, wish, pos_x, pos_y FROM tree_toys ORDER BY id DESC LIMIT 120')
    toys = [
        {'id': r[0], 'user_id': r[1], 'author': r[2], 'shape': r[3], 'color': r[4], 'wish': r[5], 'x': r[6], 'y': r[7]}
        for r in cursor.fetchall()
    ]
    return web.json_response({'ok': True, 'toys': toys, 'total': len(toys)})

web_app = web.Application()
web_app.router.add_get('/', handle_index)
web_app.router.add_post('/api/init', api_init)
web_app.router.add_post('/api/trial', api_trial)
web_app.router.add_post('/api/search', api_search)
web_app.router.add_post('/api/send', api_send)
web_app.router.add_post('/api/poll', api_poll)
web_app.router.add_post('/api/stop', api_stop)
web_app.router.add_post('/api/invoice', api_invoice)
web_app.router.add_post('/api/profile', api_profile)
web_app.router.add_post('/api/rooms', api_rooms)
web_app.router.add_post('/api/bottle', api_bottle)
web_app.router.add_post('/api/ttt', api_ttt)
os.makedirs('music', exist_ok=True)
async def api_music_list(request):
    files = sorted([f for f in os.listdir('music') if f.lower().endswith('.mp3')])
    return web.json_response({'ok': True, 'tracks': files})
web_app.router.add_get('/api/music', api_music_list)
web_app.router.add_static('/music', 'music')
web_app.router.add_post('/api/tree', api_tree)

# --- КОМАНДЫ И ОБРАБОТЧИКИ БОТА ---
@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    is_new = register_user(message.from_user.id)
    if is_new:
        asyncio.create_task(delayed_welcome_message(message.from_user.id))
    parts = message.text.split(maxsplit=1)
    args = parts[1].strip() if len(parts) > 1 else ''
    if args and args.isdigit():
        target_id = int(args)
        if target_id == message.from_user.id:
            await message.answer('😅 Нельзя отправить анонимное сообщение самому себе!\n\nВот твоя ссылка для друзей:')
            await send_personal_link(message, message.from_user.id)
        else:
            user_states[message.from_user.id] = {'mode': 'anon_msg', 'target_id': target_id}
            await message.answer(
                '✍️ <b>Напиши своё анонимное сообщение:</b>\n\nОтправь текст, фото, видео, голосовое или стикер — получатель не узнает, кто ты!',
                parse_mode='HTML'
            )
    else:
        await send_personal_link(message, message.from_user.id)

@dp.message(Command('chat'))
async def cmd_chat(message: types.Message):
    register_user(message.from_user.id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='💬 Открыть чат-рулетку 1 на 1', web_app=WebAppInfo(url=WEBAPP_URL))],
        [InlineKeyboardButton(text='👑 Купить подписку PRO', callback_data='menu_vip')]
    ])
    await message.answer('💬 <b>Анонимный чат 1 на 1</b>\n\nНажми кнопку ниже, чтобы запустить мини-приложение и найти случайного собеседника:', parse_mode='HTML', reply_markup=kb)

@dp.message(Command('vip'))
async def cmd_vip(message: types.Message):
    register_user(message.from_user.id)
    await send_vip_menu(message)

async def send_vip_menu(target_msg: types.Message):
    user_id = target_msg.chat.id
    pro_until, trial_used, _, _ = get_sub_status(user_id)
    now = int(time.time())
    if pro_until > now:
        dt = time.strftime('%d.%m.%Y %H:%M', time.localtime(pro_until))
        await target_msg.answer(f'👑 <b>У тебя уже активна подписка PRO!</b>\n\nБезлимитный доступ в чат-рулетке действует до: <b>{dt}</b>', parse_mode='HTML')
        return
    rows = []
    if trial_used == 0:
        rows.append([InlineKeyboardButton(text='🎁 Попробовать 3 дня бесплатно', callback_data='activate_trial')])
    rows.extend([
        [InlineKeyboardButton(text='⭐️ 1 месяц — 199 ₽', callback_data='buypro_1m')],
        [InlineKeyboardButton(text='🔥 6 месяцев — 499 ₽ (выгода 58%)', callback_data='buypro_6m')],
        [InlineKeyboardButton(text='👑 1 год — 799 ₽ (выгода 67%)', callback_data='buypro_1y')]
    ])
    await target_msg.answer(
        '👑 <b>PRO-подписка на Анонимный Чат 1 на 1</b>\n\nБесплатно доступно <b>20 собеседников</b> каждые 24 часа.\nС подпиской <b>PRO</b> ты получаешь:\n• ♾ Полный безлимит на общение 24/7\n• ⚡️ Моментальный поиск без ожидания сброса таймера\n\nВыбери удобный тариф:',
        parse_mode='HTML',
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
    )

@dp.callback_query(F.data == 'menu_vip')
async def cb_menu_vip(callback: types.CallbackQuery):
    await send_vip_menu(callback.message)
    await callback.answer()

@dp.callback_query(F.data == 'activate_trial')
async def cb_activate_trial(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    _, trial_used, _, _ = get_sub_status(user_id)
    if trial_used == 1:
        await callback.answer('Пробный период уже был использован ранее!', show_alert=True)
        return
    pro_until = int(time.time()) + 3 * 86400
    cursor.execute('UPDATE users SET pro_until = ?, trial_used = 1 WHERE user_id = ?', (pro_until, user_id))
    conn.commit()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='💬 Перейти в чат-рулетку 1 на 1', web_app=WebAppInfo(url=WEBAPP_URL))]
    ])
    await callback.message.edit_text('🎉 <b>Пробный период PRO на 3 дня активирован!</b>\n\nТеперь у тебя полный безлимит на общение с собеседниками без ограничений в 20 чатов.', parse_mode='HTML', reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data.startswith('buypro_'))
async def cb_buy_pro(callback: types.CallbackQuery):
    plan = callback.data.split('_')[1]
    plans = {
        '1m': ('PRO-подписка на 1 месяц', 'Безлимитное общение в анонимном чате 1 на 1 на 30 дней', 19900),
        '6m': ('PRO-подписка на 6 месяцев', 'Безлимитное общение в анонимном чате 1 на 1 на 180 дней', 49900),
        '1y': ('PRO-подписка на 1 год', 'Безлимитное общение в анонимном чате 1 на 1 на 365 дней', 79900),
    }
    if plan not in plans:
        return
    title, desc, amount = plans[plan]
    await bot.send_invoice(
        chat_id=callback.from_user.id,
        title=title,
        description=desc,
        payload=f'paypro_{plan}_{callback.from_user.id}',
        provider_token=PROVIDER_TOKEN,
        currency='RUB',
        prices=[LabeledPrice(label=title, amount=amount)]
    )
    await callback.answer()

@dp.message(Command('link'))
async def cmd_link(message: types.Message):
    register_user(message.from_user.id)
    await send_personal_link(message, message.from_user.id)

@dp.message(Command('terms'))
async def cmd_terms(message: types.Message):
    register_user(message.from_user.id)
    await message.answer(
        '📜 <b>Правила и условия использования сервиса</b>\n\n1. <b>Анонимность и конфиденциальность:</b> Отправка сообщений и общение в чате 1 на 1 полностью анонимны. Раскрытие данных отправителя возможно только через встроенные платные функции.\n2. <b>Запрещённый контент:</b> Запрещены угрозы, травля, спам и распространение запрещённых материалов.\n3. <b>Цифровые услуги:</b> Оплата подсказок, раскрытия, защиты и PRO-подписок является оплатой цифровых функций сервиса.',
        parse_mode='HTML'
    )

@dp.callback_query(F.data == 'menu_terms')
async def cb_terms(callback: types.CallbackQuery):
    await cmd_terms(callback.message)
    await callback.answer()

@dp.message(Command('crush'))
async def cmd_crush_cmd(message: types.Message):
    register_user(message.from_user.id)
    user_states[message.from_user.id] = {'mode': 'crush'}
    await message.answer('💘 <b>Тест на взаимную симпатию (Crush-тест)</b>\n\nВведи <code>@username</code> человека, который тебе нравится.\nЕсли он тоже введёт твой <code>@username</code> — бот сообщит о совпадении!\n\n<i>Никто не узнает, кого ты вводил, пока симпатия не станет взаимной.</i>', parse_mode='HTML')

@dp.callback_query(F.data == 'menu_crush')
async def cb_crush(callback: types.CallbackQuery):
    register_user(callback.from_user.id)
    if not callback.from_user.username:
        await callback.answer('Для Crush-теста установи @username в настройках Telegram!', show_alert=True)
        return
    user_states[callback.from_user.id] = {'mode': 'crush'}
    await callback.message.answer('💘 <b>Тест на взаимную симпатию (Crush-тест)</b>\n\nВведи <code>@username</code> человека, который тебе нравится.\nЕсли он тоже введёт твой <code>@username</code> — бот сообщит о совпадении!\n\n<i>Никто не узнает, кого ты вводил, пока симпатия не станет взаимной.</i>', parse_mode='HTML')
    await callback.answer()

# --- АДМИН-ПАНЕЛЬ, РАССЫЛКА И БЭКАП БАЗЫ ---
@dp.message(Command('admin'))
async def cmd_admin(message: types.Message):
    if message.from_user.id != ADMIN_ID:
        return
    register_user(message.from_user.id)
    cursor.execute('SELECT COUNT(*) FROM users')
    total_users = cursor.fetchone()[0]
    cursor.execute('SELECT COUNT(*) FROM users WHERE is_active = 1')
    active_users = cursor.fetchone()[0]
    cursor.execute('SELECT COUNT(*) FROM messages')
    total_msgs = cursor.fetchone()[0]
    cursor.execute('SELECT COUNT(*) FROM users WHERE pro_until > ?', (int(time.time()),))
    active_pro = cursor.fetchone()[0]
    cursor.execute('SELECT COUNT(*) FROM users WHERE trial_used = 1')
    trials_used = cursor.fetchone()[0]
    cursor.execute('SELECT COALESCE(SUM(amount), 0) FROM payments')
    total_rev = cursor.fetchone()[0]
    cursor.execute('SELECT pay_type, COUNT(*), COALESCE(SUM(amount), 0) FROM payments GROUP BY pay_type')
    breakdown = cursor.fetchall()
    lines = [
        '📊 <b>Панель администратора</b>\n',
        f'👥 Всего регистраций: <b>{total_users}</b> (активных: <b>{active_users}</b>)',
        f'💌 Всего анонимных сообщений: <b>{total_msgs}</b>',
        f'🟢 Онлайн в Mini App сейчас: <b>{get_online_count()}</b>',
        f'👑 Активных PRO-подписок: <b>{active_pro}</b> (триалов выдано: {trials_used})',
        f'💰 Общая выручка: <b>{total_rev} ₽</b>\n',
        '<b>Детализация оплат:</b>'
    ]
    for p_type, cnt, s in breakdown:
        lines.append(f'• {p_type}: {cnt} шт. ({s} ₽)')
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='📢 Сделать рассылку', callback_data='admin_broadcast')],
        [
            InlineKeyboardButton(text='💾 Скачать базу (бэкап)', callback_data='admin_backup'),
InlineKeyboardButton(text='📥 Восстановить базу', callback_data='admin_restore')
]
])
    await message.answer('\n'.join(lines), parse_mode='HTML', reply_markup=kb)
@dp.callback_query(F.data == 'admin_backup')
async def cb_admin_backup(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    conn.commit()
    backup_name = f'backup_bot_data_{int(time.time())}.db'
    shutil.copy2(DB_PATH, backup_name)
    try:
        await callback.message.answer_document(
            types.FSInputFile(backup_name, filename='bot_data.db'),
            caption='💾 <b>Резервная копия базы данных готова!</b>\n\nСохрани этот файл. После любого обновления кода на Bothost нажми «📥 Восстановить базу» и отправь этот файл боту — все пользователи вернутся.',
            parse_mode='HTML'
        )
    finally:
        if os.path.exists(backup_name):
            os.remove(backup_name)
    await callback.answer()

@dp.callback_query(F.data == 'admin_restore')
async def cb_admin_restore(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    user_states[ADMIN_ID] = {'mode': 'restore_db'}
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='❌ Отмена', callback_data='cancel_admin_action')]])
    await callback.message.answer('📥 <b>Восстановление базы данных</b>\n\nОтправь сюда ранее скачанный файл <code>bot_data.db</code>:', parse_mode='HTML', reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data == 'admin_broadcast')
async def cb_admin_broadcast(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    user_states[ADMIN_ID] = {'mode': 'broadcast_input'}
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='❌ Отмена', callback_data='cancel_admin_action')]])
    await callback.message.answer('📢 <b>Создание массовой рассылки</b>\n\nОтправь сюда пост для рассылки (текст, фото с подписью, видео или голосовое):', parse_mode='HTML', reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data == 'cancel_admin_action')
async def cb_cancel_admin_action(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    user_states.pop(ADMIN_ID, None)
    broadcast_drafts.pop(ADMIN_ID, None)
    await callback.message.edit_text('❌ Действие отменено.')
    await callback.answer()

@dp.callback_query(F.data == 'confirm_broadcast')
async def cb_confirm_broadcast(callback: types.CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        return
    draft_msg = broadcast_drafts.pop(ADMIN_ID, None)
    if not draft_msg:
        await callback.answer('Пост для рассылки не найден.', show_alert=True)
        return
    cursor.execute('SELECT user_id FROM users WHERE is_active = 1')
    users = [r[0] for r in cursor.fetchall()]
    await callback.message.edit_text(f'⏳ Запущена рассылка по <b>{len(users)}</b> активным пользователям...', parse_mode='HTML')
    sent_ok = 0
    sent_fail = 0
    for uid in users:
        try:
            await draft_msg.copy_to(uid)
            sent_ok += 1
        except Exception:
            sent_fail += 1
            cursor.execute('UPDATE users SET is_active = 0 WHERE user_id = ?', (uid,))
        await asyncio.sleep(0.05)
    conn.commit()
    await callback.message.answer(
        f'✅ <b>Массовая рассылка завершена!</b>\n\n• Успешно доставлено: <b>{sent_ok}</b>\n• Не доставлено (заблокировали бота): <b>{sent_fail}</b>',
        parse_mode='HTML'
    )
    await callback.answer()

@dp.message(F.text & ~F.text.startswith('/'))
@dp.message(F.photo | F.video | F.voice | F.sticker | F.animation | F.document | F.video_note)
async def handle_messages(message: types.Message):
    user_id = message.from_user.id
    register_user(user_id)
    state = user_states.get(user_id)
    if user_id == ADMIN_ID and state and state.get('mode') == 'restore_db':
        if not message.document:
            await message.answer('Пожалуйста, отправь именно файл базы данных <code>bot_data.db</code>.', parse_mode='HTML')
            return
        global conn, cursor
        temp_file = f'uploaded_db_{int(time.time())}.db'
        await bot.download(message.document, destination=temp_file)
        try:
            test_conn = sqlite3.connect(temp_file)
            test_cur = test_conn.cursor()
            test_cur.execute('SELECT COUNT(*) FROM users')
            restored_count = test_cur.fetchone()[0]
            test_conn.close()
            conn.close()
            shutil.move(temp_file, DB_PATH)
            conn = sqlite3.connect(DB_PATH, check_same_thread=False)
            cursor = conn.cursor()
            init_db()
            user_states.pop(ADMIN_ID, None)
            await message.answer(f'✅ <b>База данных успешно восстановлена!</b>\n\nЗагружено пользователей: <b>{restored_count}</b>.', parse_mode='HTML')
        except Exception as e:
            if os.path.exists(temp_file):
                os.remove(temp_file)
            await message.answer(f'❌ Ошибка при проверке файла базы: {e}')
        return
    if user_id == ADMIN_ID and state and state.get('mode') == 'broadcast_input':
        user_states.pop(ADMIN_ID, None)
        broadcast_drafts[ADMIN_ID] = message
        cursor.execute('SELECT COUNT(*) FROM users WHERE is_active = 1')
        cnt = cursor.fetchone()[0]
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f'🚀 Отправить всем ({cnt} чел.)', callback_data='confirm_broadcast')],
            [InlineKeyboardButton(text='❌ Отмена', callback_data='cancel_admin_action')]
        ])
        await message.answer('👀 <b>Предпросмотр поста для рассылки:</b>', parse_mode='HTML')
        await message.copy_to(ADMIN_ID, reply_markup=kb)
        return
    if not state:
        await message.answer('Чтобы получать анонимные сообщения, поделись своей личной ссылкой (команда /link) или открой чат-рулетку 1 на 1 (/chat)!')
        return
    if state.get('mode') == 'crush':
        if not message.text:
            await message.answer('Пожалуйста, отправь текстом @username человека (например: @durov).')
            return
        target_username = message.text.strip().lower().lstrip('@')
        my_username = (message.from_user.username or '').lower()
        if not my_username:
            await message.answer('У тебя не установлен @username в Telegram.')
            user_states.pop(user_id, None)
            return
        if target_username == my_username or len(target_username) < 3:
            await message.answer('Введи корректный @username другого человека.')
            return
        cursor.execute('INSERT INTO crushes (user_id, my_username, target_username) VALUES (?, ?, ?)', (user_id, my_username, target_username))
        conn.commit()
        cursor.execute('SELECT user_id FROM crushes WHERE my_username = ? AND target_username = ?', (target_username, my_username))
        match = cursor.fetchone()
        user_states.pop(user_id, None)
        if match:
            match_user_id = match[0]
            kb_me = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='🔓 Узнать кто это (89 ₽)', callback_data=f'crushpay_{match_user_id}')]])
            kb_them = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='🔓 Узнать кто это (89 ₽)', callback_data=f'crushpay_{user_id}')]])
            await message.answer('🔥 <b>У ТЕБЯ ВЗАИМНАЯ СИМПАТИЯ!</b>\n\nОдин из людей из твоего списка тоже отметил тебя!\nХочешь узнать, кто именно это был?', parse_mode='HTML', reply_markup=kb_me)
            try:
                await bot.send_message(match_user_id, '🔥 <b>У ТЕБЯ ВЗАИМНАЯ СИМПАТИЯ!</b>\n\nЧеловек, которого ты указал в Crush-тесте, тоже отметил тебя!\nХочешь узнать, кто именно?', parse_mode='HTML', reply_markup=kb_them)
            except Exception:
                pass
        else:
            await message.answer(f'✅ Сохранено! Мы тайно записали симпатию к <b>@{html.escape(target_username)}</b>.\nКак только этот человек тоже введёт твой ник — вы оба получите уведомление!', parse_mode='HTML')
        return
    target_id = state.get('target_id')
    if not target_id:
        user_states.pop(user_id, None)
        return
    pending_messages[user_id] = {'message': message, 'target_id': target_id}
    user_states.pop(user_id, None)
    if is_pair_protected(user_id, target_id):
        msg_db_id = save_message_to_db(message.from_user, target_id, is_protected=1)
        await deliver_to_target(message, target_id, msg_db_id)
        pending_messages.pop(user_id, None)
        await message.answer('✅ <b>Сообщение отправлено анонимно!</b>\n🛡 <i>Действует твоя активная защита диалога — собеседник не сможет тебя раскрыть.</i>', parse_mode='HTML')
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='🚀 Отправить бесплатно', callback_data='send_free')],
        [InlineKeyboardButton(text='🛡 Защитить от узнавания (119 ₽)', callback_data='send_protect')]
    ])
    await message.answer('💌 <b>Сообщение готово к отправке!</b>\n\nВыбери способ отправки:\n• <b>Бесплатно</b> — получатель сможет купить подсказку или полное раскрытие.\n• <b>С защитой (119 ₽)</b> — полная конфиденциальность на весь диалог (никто не сможет узнать, кто ты).', parse_mode='HTML', reply_markup=kb)

@dp.message(F.text & ~F.text.startswith('/'))
@dp.message(F.photo | F.video | F.voice | F.sticker | F.animation | F.document | F.video_note)
async def handle_messages(message: types.Message):
    user_id = message.from_user.id
    register_user(user_id)
    state = user_states.get(user_id)
    if user_id == ADMIN_ID and state and state.get('mode') == 'restore_db':
        if not message.document:
            await message.answer('Пожалуйста, отправь именно файл базы данных <code>bot_data.db</code>.', parse_mode='HTML')
            return
        global conn, cursor
        temp_file = f'uploaded_db_{int(time.time())}.db'
        await bot.download(message.document, destination=temp_file)
        try:
            test_conn = sqlite3.connect(temp_file)
            test_cur = test_conn.cursor()
            test_cur.execute('SELECT COUNT(*) FROM users')
            restored_count = test_cur.fetchone()[0]
            test_conn.close()
            conn.close()
            shutil.move(temp_file, DB_PATH)
            conn = sqlite3.connect(DB_PATH, check_same_thread=False)
            cursor = conn.cursor()
            init_db()
            user_states.pop(ADMIN_ID, None)
            await message.answer(f'✅ <b>База данных успешно восстановлена!</b>\n\nЗагружено пользователей: <b>{restored_count}</b>.', parse_mode='HTML')
        except Exception as e:
            if os.path.exists(temp_file):
                os.remove(temp_file)
            await message.answer(f'❌ Ошибка при проверке файла базы: {e}')
        return
    if user_id == ADMIN_ID and state and state.get('mode') == 'broadcast_input':
        user_states.pop(ADMIN_ID, None)
        broadcast_drafts[ADMIN_ID] = message
        cursor.execute('SELECT COUNT(*) FROM users WHERE is_active = 1')
        cnt = cursor.fetchone()[0]
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f'🚀 Отправить всем ({cnt} чел.)', callback_data='confirm_broadcast')],
            [InlineKeyboardButton(text='❌ Отмена', callback_data='cancel_admin_action')]
        ])
        await message.answer('👀 <b>Предпросмотр поста для рассылки:</b>', parse_mode='HTML')
        await message.copy_to(ADMIN_ID, reply_markup=kb)
        return
    if not state:
        await message.answer('Чтобы получать анонимные сообщения, поделись своей личной ссылкой (команда /link) или открой чат-рулетку 1 на 1 (/chat)!')
        return
    if state.get('mode') == 'crush':
        if not message.text:
            await message.answer('Пожалуйста, отправь текстом @username человека (например: @durov).')
            return
        target_username = message.text.strip().lower().lstrip('@')
        my_username = (message.from_user.username or '').lower()
        if not my_username:
            await message.answer('У тебя не установлен @username в Telegram.')
            user_states.pop(user_id, None)
            return
        if target_username == my_username or len(target_username) < 3:
            await message.answer('Введи корректный @username другого человека.')
            return
        cursor.execute('INSERT INTO crushes (user_id, my_username, target_username) VALUES (?, ?, ?)', (user_id, my_username, target_username))
        conn.commit()
        cursor.execute('SELECT user_id FROM crushes WHERE my_username = ? AND target_username = ?', (target_username, my_username))
        match = cursor.fetchone()
        user_states.pop(user_id, None)
        if match:
            match_user_id = match[0]
            kb_me = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='🔓 Узнать кто это (89 ₽)', callback_data=f'crushpay_{match_user_id}')]])
            kb_them = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='🔓 Узнать кто это (89 ₽)', callback_data=f'crushpay_{user_id}')]])
            await message.answer('🔥 <b>У ТЕБЯ ВЗАИМНАЯ СИМПАТИЯ!</b>\n\nОдин из людей из твоего списка тоже отметил тебя!\nХочешь узнать, кто именно это был?', parse_mode='HTML', reply_markup=kb_me)
            try:
                await bot.send_message(match_user_id, '🔥 <b>У ТЕБЯ ВЗАИМНАЯ СИМПАТИЯ!</b>\n\nЧеловек, которого ты указал в Crush-тесте, тоже отметил тебя!\nХочешь узнать, кто именно?', parse_mode='HTML', reply_markup=kb_them)
            except Exception:
                pass
        else:
            await message.answer(f'✅ Сохранено! Мы тайно записали симпатию к <b>@{html.escape(target_username)}</b>.\nКак только этот человек тоже введёт твой ник — вы оба получите уведомление!', parse_mode='HTML')
        return
    target_id = state.get('target_id')
    if not target_id:
        user_states.pop(user_id, None)
        return
    pending_messages[user_id] = {'message': message, 'target_id': target_id}
    user_states.pop(user_id, None)
    if is_pair_protected(user_id, target_id):
        msg_db_id = save_message_to_db(message.from_user, target_id, is_protected=1)
        await deliver_to_target(message, target_id, msg_db_id)
        pending_messages.pop(user_id, None)
        await message.answer('✅ <b>Сообщение отправлено анонимно!</b>\n🛡 <i>Действует твоя активная защита диалога — собеседник не сможет тебя раскрыть.</i>', parse_mode='HTML')
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='🚀 Отправить бесплатно', callback_data='send_free')],
        [InlineKeyboardButton(text='🛡 Защитить от узнавания (119 ₽)', callback_data='send_protect')]
    ])
    await message.answer('💌 <b>Сообщение готово к отправке!</b>\n\nВыбери способ отправки:\n• <b>Бесплатно</b> — получатель сможет купить подсказку или полное раскрытие.\n• <b>С защитой (119 ₽)</b> — полная конфиденциальность на весь диалог (никто не сможет узнать, кто ты).', parse_mode='HTML', reply_markup=kb)

@dp.pre_checkout_query()
async def process_pre_checkout(pre_checkout_query: PreCheckoutQuery):
    payload = pre_checkout_query.invoice_payload
    user_id = pre_checkout_query.from_user.id
    if payload.startswith('payhint_') or payload.startswith('payreveal_'):
        kind = 'hint' if payload.startswith('payhint_') else 'reveal'
        msg_db_id = int(payload.split('_')[1])
        cursor.execute('SELECT sender_id, target_id, is_protected FROM messages WHERE id = ?', (msg_db_id,))
        row = cursor.fetchone()
        if not row or row[2] == 1 or is_pair_protected(row[0], row[1]):
            await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=False, error_message='Отправитель только что активировал защиту конфиденциальности! Оплата отменена, средства не списаны.')
            return
        if is_msg_unlocked(user_id, msg_db_id, kind):
            await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=False, error_message='Вы уже оплатили доступ к этому сообщению! Повторное списание отменено.')
            return
    await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=True)

@dp.message(F.successful_payment)
async def process_successful_payment(message: types.Message):
    payload = message.successful_payment.invoice_payload
    user_id = message.from_user.id
    try:
        if payload.startswith('paypro_'):
            plan = payload.split('_')[1]
            days_map = {'1m': (30, 199), '6m': (180, 499), '1y': (365, 799)}
            days, price = days_map.get(plan, (30, 199))
            pro_until, _, _, _ = get_sub_status(user_id)
            base_time = max(pro_until, int(time.time()))
            new_until = base_time + days * 86400
            cursor.execute('UPDATE users SET pro_until = ?, trial_used = 1 WHERE user_id = ?', (new_until, user_id))
            cursor.execute('INSERT INTO payments (user_id, pay_type, amount) VALUES (?, ?, ?)', (user_id, f'pro_{plan}', price))
            conn.commit()
            dt = time.strftime('%d.%m.%Y %H:%M', time.localtime(new_until))
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='💬 Открыть чат-рулетку 1 на 1', web_app=WebAppInfo(url=WEBAPP_URL))]])
            await message.answer(f'👑 <b>Подписка PRO успешно активирована!</b>\n\nБезлимит в мини-приложении действует до: <b>{dt}</b>', parse_mode='HTML', reply_markup=kb)
        elif payload.startswith('payprotect_'):
            sender_id = int(payload.split('_')[1])
            data = pending_messages.pop(sender_id, None)
            cursor.execute('INSERT INTO payments (user_id, pay_type, amount) VALUES (?, ?, ?)', (user_id, 'protect', 119))
            conn.commit()
            if data:
                msg = data['message']
                target_id = data['target_id']
                set_pair_protected(sender_id, target_id)
                msg_db_id = save_message_to_db(msg.from_user, target_id, is_protected=1)
                await deliver_to_target(msg, target_id, msg_db_id)
                await message.answer('🛡 <b>Оплата прошла! Сообщение отправлено с полной защитой диалога.</b>\nТеперь получатель не сможет раскрыть тебя ни в этом, ни в следующих сообщениях.', parse_mode='HTML')
            else:
                await message.answer('🛡 Оплата прошла, но текст сообщения не найден в кэше. Напиши сообщение заново — оно отправится с защитой.')
        elif payload.startswith('payurgent_'):
            msg_db_id = int(payload.split('_')[1])
            cursor.execute('SELECT sender_id, target_id FROM messages WHERE id = ?', (msg_db_id,))
            row = cursor.fetchone()
            if row:
                set_pair_protected(row[0], row[1])
            cursor.execute('UPDATE messages SET is_protected = 1 WHERE id = ?', (msg_db_id,))
            cursor.execute('INSERT INTO payments (user_id, pay_type, amount) VALUES (?, ?, ?)', (user_id, 'urgent_protect', 119))
            conn.commit()
            await message.answer('🛡 <b>Экстренная защита активирована!</b>\nВесь ваш диалог с получателем теперь полностью конфиденциален.', parse_mode='HTML')
        elif payload.startswith('payhint_'):
            msg_db_id = int(payload.split('_')[1])
            cursor.execute('SELECT sender_id, sender_username, sender_name, sender_lang, is_protected, created_at FROM messages WHERE id = ?', (msg_db_id,))
            row = cursor.fetchone()
            if not row:
                return
            sender_id, s_user, s_name, s_lang, is_prot, created_at = row
            if is_prot == 1 or is_pair_protected(sender_id, user_id):
                await message.answer('😶‍🌫️ Извините, сообщение оплачено и считается конфиденциальным 😶‍🌫️')
                return
            mark_msg_unlocked(user_id, msg_db_id, 'hint')
            cursor.execute('INSERT INTO payments (user_id, pay_type, amount) VALUES (?, ?, ?)', (user_id, 'hint', 89))
            conn.commit()
            first_letter = html.escape(s_name[0].upper()) if s_name else '?'
            has_user = 'Есть (@username установлен)' if s_user != 'скрыт' else 'Скрыт (нет @username)'
            await message.answer(
                f'🔍 <b>Подсказка об отправителе:</b>\n\n• Первая буква имени: <b>{first_letter}</b>\n• Статус ника: <b>{has_user}</b>\n• Язык Telegram: <b>{html.escape(s_lang)}</b>\n• Отправлено: <b>{html.escape(str(created_at))} UTC</b>',
                parse_mode='HTML'
            )
        elif payload.startswith('payreveal_'):
            msg_db_id = int(payload.split('_')[1])
            cursor.execute('SELECT sender_id, sender_username, sender_name, is_protected FROM messages WHERE id = ?', (msg_db_id,))
            row = cursor.fetchone()
            if not row:
                return
            sender_id, s_user, s_name, is_prot = row
            if is_prot == 1 or is_pair_protected(sender_id, user_id):
                await message.answer('😶‍🌫️ Извините, сообщение оплачено и считается конфиденциальным 😶‍🌫️')
                return
            mark_msg_unlocked(user_id, msg_db_id, 'reveal')
            cursor.execute('INSERT INTO payments (user_id, pay_type, amount) VALUES (?, ?, ?)', (user_id, 'reveal', 99))
            conn.commit()
            safe_name = html.escape(s_name)
            await message.answer(
                f'🕵️‍♂️ <b>Отправитель раскрыт!</b>\n\n• Имя: <a href="tg://user?id={sender_id}">{safe_name}</a>\n• Username: <b>{html.escape(s_user)}</b>\n• ID: <code>{sender_id}</code>',
                parse_mode='HTML'
            )
        elif payload.startswith('paycrush_'):
            match_user_id = int(payload.split('_')[1])
            cursor.execute('INSERT INTO payments (user_id, pay_type, amount) VALUES (?, ?, ?)', (user_id, 'crush', 89))
            conn.commit()
            await message.answer(
                f'💘 <b>Твоя взаимная симпатия раскрыта!</b>\n\n👉 <a href="tg://user?id={match_user_id}">Открыть профиль взаимной симпатии</a>',
                parse_mode='HTML'
            )
    except Exception as e:
        logging.error(f'Payment error: {e}')

async def main():
    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, '0.0.0.0', PORT)
    await site.start()
    logging.info(f'WebApp server started on port {PORT}')
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)

if __name__ == '__main__':
    asyncio.run(main())
