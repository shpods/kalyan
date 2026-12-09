"""Telegram-бот обновления каталога opt/ (запускается GitHub Actions каждые 5 минут).

Партнёр присылает боту ведомость остатков (Excel или CSV) — бот обновляет
табак и уголь своего города в opt/data/<город>.json и отвечает, что изменилось.

Секреты репозитория (Settings → Secrets and variables → Actions):
  TG_BOT_TOKEN — токен бота от @BotFather
  TG_USERS     — кто может обновлять, через запятую: <telegram id>:<город>
                 город: almaty, astana или all. Пример: 123456:almaty,987654:all
"""
import json, os, re, subprocess, sys, tempfile, time, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stock

TOKEN = os.environ.get('TG_BOT_TOKEN', '').strip()
API = f'https://api.telegram.org/bot{TOKEN}/'
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
DATA = os.path.join(ROOT, 'opt', 'data')
CITIES = {'almaty': 'Алматы', 'astana': 'Астана'}
CITY_WORDS = {'almaty': ('алм', 'almaty', 'алмат'), 'astana': ('аст', 'astana', 'нур')}
SITE = 'https://shpods.github.io/kalyan/opt/'
HELP = ('Пришлите сюда ведомость остатков файлом Excel (.xlsx, .xls) или .csv — '
        'каталог вашего города на сайте обновится: табак и уголь станут такими, как в файле. '
        'Кальяны, чаши и аксессуары файл не меняет.\n\n'
        'Если у вас доступ к обоим городам, подпишите файл: «Алматы» или «Астана».\n\n'
        'Команды:\n/status — сколько позиций сейчас на сайте\n'
        '/undo алматы (или астана) — вернуть предыдущий ассортимент')


def call(method, **params):
    data = urllib.parse.urlencode(params).encode()
    with urllib.request.urlopen(API + method, data=data, timeout=60) as r:
        res = json.load(r)
    if not res.get('ok'):
        raise RuntimeError(res)
    return res['result']


def reply(chat, text):
    try:
        call('sendMessage', chat_id=chat, text=text, disable_web_page_preview='true')
    except Exception as e:
        print('send failed', e)


def users():
    out = {}
    for part in os.environ.get('TG_USERS', '').replace(' ', '').split(','):
        if ':' in part:
            uid, city = part.split(':', 1)
            out.setdefault(uid, set()).update(CITIES if city == 'all' else {city} & set(CITIES))
    return out


def pick_city(allowed, text):
    if len(allowed) == 1:
        return next(iter(allowed))
    t = (text or '').lower()
    hits = [c for c in allowed if any(w in t for w in CITY_WORDS[c])]
    return hits[0] if len(hits) == 1 else None


def path(city, prev=False):
    return os.path.join(DATA, f'{city}{".prev" if prev else ""}.json')


def counts(rows):
    n = {}
    for r in rows:
        n[r[0]] = n.get(r[0], 0) + 1
    return f"табак {n.get('t', 0)}, уголь {n.get('c', 0)}, кальяны {n.get('h', 0)}, чаши {n.get('b', 0)}, аксессуары {n.get('a', 0)}"


def handle_file(msg, city):
    doc = msg['document']
    name = doc.get('file_name') or 'file.xlsx'
    if not re.search(r'\.(xlsx|xlsm|xls|csv|txt)$', name, re.I):
        return None, 'Это не Excel. Пришлите ведомость файлом .xlsx, .xls или .csv.'
    if doc.get('file_size', 0) > 20_000_000:
        return None, 'Файл больше 20 МБ, Telegram не даёт боту его скачать.'
    info = call('getFile', file_id=doc['file_id'])
    tmp = os.path.join(tempfile.mkdtemp(), os.path.basename(name))
    urllib.request.urlretrieve(f'https://api.telegram.org/file/bot{TOKEN}/{info["file_path"]}', tmp)
    rows = stock.load(path(city))
    tob, coal, skipped = stock.parse(tmp, {r[1] for r in rows})
    new_rows, replaced, added, removed = stock.apply(rows, tob, coal)
    if not replaced:
        return None, ('Не нашёл в файле товаров. Нужна ведомость, где названия вида '
                      '«Бренд 200 g Вкус (описание), шт». Ничего не изменил.')
    stock.save(path(city, prev=True), rows)
    stock.save(path(city), new_rows)
    what = ' и '.join({'t': 'табак', 'c': 'уголь'}[x] for x in sorted(replaced, key='tc'.index))
    text = (f'Готово, {CITIES[city]}: обновил {what} по файлу «{name}».\n'
            f'Новых позиций: {added}, убрано: {removed}.\nСейчас на сайте: {counts(new_rows)}.\n'
            f'Изменения появятся через 2–5 минут: {SITE}#{city}\n'
            f'Если что-то не так — /undo {CITIES[city].lower()}')
    return f'{CITIES[city]}: ведомость от {msg["from"].get("first_name", "партнёра")}', text


def handle_undo(city):
    if not os.path.exists(path(city, prev=True)):
        return None, 'Предыдущей версии нет.'
    cur, prev = stock.load(path(city)), stock.load(path(city, prev=True))
    stock.save(path(city), prev)
    stock.save(path(city, prev=True), cur)
    return f'{CITIES[city]}: откат', f'Вернул предыдущий ассортимент {CITIES[city]}: {counts(prev)}.'


def git(*args):
    return subprocess.run(['git', '-C', ROOT, *args], check=True, capture_output=True, text=True).stdout


def main():
    if not TOKEN:
        print('TG_BOT_TOKEN не задан — пропускаю'); return
    allowed = users()
    updates = call('getUpdates', timeout=0, allowed_updates='["message"]')
    if not updates:
        print('нет сообщений'); return
    commits, replies = [], []
    for u in updates:
        msg = u.get('message') or {}
        chat = msg.get('chat', {}).get('id'); uid = str(msg.get('from', {}).get('id', ''))
        if not chat:
            continue
        text = msg.get('text') or msg.get('caption') or ''
        mine = allowed.get(uid, set())
        if not mine:
            replies.append((chat, f'Здравствуйте! Ваш Telegram ID: {uid}\n'
                                  'Перешлите его владельцу каталога, чтобы он дал вам доступ.'))
            continue
        try:
            if text.startswith('/status'):
                replies.append((chat, '\n'.join(f'{CITIES[c]}: {counts(stock.load(path(c)))}' for c in sorted(mine))))
                continue
            if text.startswith('/undo'):
                city = pick_city(mine, text[5:])
                if not city:
                    replies.append((chat, 'Напишите город: /undo алматы или /undo астана')); continue
                c, r = handle_undo(city)
            elif msg.get('document'):
                city = pick_city(mine, text)
                if not city:
                    replies.append((chat, 'Для какого города этот файл? Пришлите его ещё раз с подписью «Алматы» или «Астана».'))
                    continue
                c, r = handle_file(msg, city)
            else:
                replies.append((chat, HELP + f'\n\nВаш доступ: {", ".join(CITIES[c] for c in sorted(mine))}.'))
                continue
        except Exception as e:
            print('error', repr(e))
            c, r = None, 'Не получилось обработать файл. Проверьте, что это ведомость в Excel, и пришлите ещё раз.'
        if c:
            commits.append(c)
        replies.append((chat, r))
    if commits:
        git('add', 'opt/data')
        if git('status', '--porcelain', 'opt/data').strip():
            git('-c', 'user.name=shpods-bot', '-c', 'user.email=bot@users.noreply.github.com',
                'commit', '-m', 'Каталог: ' + '; '.join(commits))
            for i in range(3):
                try:
                    git('pull', '--rebase', '-q', 'origin', 'main'); git('push', '-q', 'origin', 'HEAD:main'); break
                except subprocess.CalledProcessError as e:
                    print('push retry', e.stderr); time.sleep(5)
            else:
                replies = [(ch, 'Не смог сохранить изменения на сайт, попробуйте через 10 минут.') for ch, _ in replies]
    for chat, text in replies:
        reply(chat, text)
    call('getUpdates', offset=updates[-1]['update_id'] + 1, timeout=0)  # отмечаем сообщения прочитанными


if __name__ == '__main__':
    main()
