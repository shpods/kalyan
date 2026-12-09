"""Telegram-бот-ассистент каталога opt/. Партнёры пишут ему обычным текстом
(«убери Хулиган Чо», «добавь Black Burn Cola 200 и 25 г») или присылают прайс файлом —
Claude разбирается и правит opt/data/<город>.json. Запускается GitHub Actions каждые 5 минут.

Секреты репозитория (Settings → Secrets and variables → Actions):
  TG_BOT_TOKEN       — токен бота от @BotFather
  ANTHROPIC_API_KEY  — необязательно. Без него бот понимает простые фразы
                       («убери …», «добавь …», «верни как было», файл); с ним — любой текст (Claude)
  TG_PASSWORDS       — пароли входа: almaty=пароль1,astana=пароль2,all=пароль3
Партнёр один раз пишет боту пароль своего города — и дальше просто переписывается.
"""
import hashlib, json, os, re, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import stock

TOKEN = os.environ.get('TG_BOT_TOKEN', '').strip()
AKEY = os.environ.get('ANTHROPIC_API_KEY', '').strip()
MODEL = os.environ.get('CLAUDE_MODEL', 'claude-sonnet-5-5')
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
DATA = os.path.join(ROOT, 'opt', 'data')
STATE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'state.json')
CITIES = {'almaty': 'Алматы', 'astana': 'Астана'}
TYPES = {'t': 'табак', 'c': 'уголь', 'h': 'кальяны', 'b': 'чаши', 'a': 'аксессуары'}
SITE = 'https://shpods.github.io/kalyan/opt/'


# ---------- Telegram ----------
def tg(method, **params):
    data = urllib.parse.urlencode(params).encode()
    with urllib.request.urlopen(f'https://api.telegram.org/bot{TOKEN}/{method}', data=data, timeout=60) as r:
        res = json.load(r)
    if not res.get('ok'):
        raise RuntimeError(res)
    return res['result']


def send(chat, text, reply_to=None):
    for part in [text[i:i + 3900] for i in range(0, len(text), 3900)] or ['…']:
        try:
            extra = {'reply_to_message_id': reply_to, 'allow_sending_without_reply': 'true'} if reply_to else {}
            tg('sendMessage', chat_id=chat, text=part, disable_web_page_preview='true', **extra)
        except Exception as e:
            print('send failed', e)


# ---------- доступ и память ----------
def uid_hash(uid):  # в публичном репозитории храним не Telegram ID, а его хэш
    return hashlib.sha256((TOKEN[-12:] + str(uid)).encode()).hexdigest()[:20]


def load_state():
    try:
        s = json.load(open(STATE, encoding='utf-8'))
        s.setdefault('users', {}); s.setdefault('history', {})
        return s
    except Exception:
        return {'users': {}, 'history': {}}


def passwords():
    out = {}
    for part in os.environ.get('TG_PASSWORDS', '').split(','):
        if '=' in part:
            city, pw = part.split('=', 1)
            city, pw = city.strip().lower(), pw.strip().lower()
            if pw:
                out[pw] = list(CITIES) if city == 'all' else [city] if city in CITIES else []
    return out


def legacy_users():  # запасной способ доступа: TG_USERS = id:город,...
    out = {}
    for part in os.environ.get('TG_USERS', '').replace(' ', '').split(','):
        if ':' in part:
            uid, city = part.split(':', 1)
            out[uid_hash(uid)] = list(CITIES) if city == 'all' else [city]
    return out


# ---------- каталог ----------
class Catalog:
    def __init__(self):
        self.rows = {c: stock.load(os.path.join(DATA, f'{c}.json')) for c in CITIES}
        self.orig = {c: json.dumps(self.rows[c], ensure_ascii=False) for c in CITIES}
        self.file_items = {}
        self.log = []

    def save(self):
        for c in CITIES:
            if json.dumps(self.rows[c], ensure_ascii=False) != self.orig[c]:
                stock.save(os.path.join(DATA, f'{c}.prev.json'), json.loads(self.orig[c]))
                stock.save(os.path.join(DATA, f'{c}.json'), self._sorted(self.rows[c]))

    @staticmethod
    def _sorted(rows):
        g = {}
        for r in rows:
            g.setdefault((r[0], r[1]), len(g))
        return sorted(rows, key=lambda r: (stock.TYPE_ORDER[r[0]], g[(r[0], r[1])]))

    @staticmethod
    def norm(s):
        return re.sub(r'[^0-9a-zа-я]', '', (s or '').lower().replace('ё', 'е'))

    def view(self, city, i):
        r = self.rows[city][i]
        return {'id': i, 'раздел': TYPES[r[0]], 'бренд': r[1], 'название': r[2], 'описание': r[3], 'фасовки': r[5], 'метка': r[7]}

    def counts(self, city):
        n = {}
        for r in self.rows[city]:
            n[r[0]] = n.get(r[0], 0) + 1
        return ', '.join(f'{TYPES[k]} {n.get(k, 0)}' for k in TYPES)


def tools_spec():
    city = {'type': 'string', 'enum': list(CITIES)}
    item = {'type': 'object', 'properties': {
        'type': {'type': 'string', 'enum': list(TYPES), 'description': 't табак, c уголь, h кальяны, b чаши, a аксессуары'},
        'brand': {'type': 'string', 'description': 'бренд/линейка, как в каталоге («Black Burn», «Хулиган ПОП»; для угля — «Уголь»)'},
        'name': {'type': 'string', 'description': 'название вкуса или товара'},
        'desc': {'type': 'string', 'description': 'описание по-русски, если есть'},
        'weights': {'type': 'array', 'items': {'type': 'string'}, 'description': 'фасовки: «200 г», «25 г»; штучное — «шт», уголь на вес — «кг»'},
        'tag': {'type': 'string', 'description': 'NEW, ХИТ или пусто'}}, 'required': ['type', 'brand', 'name', 'weights']}
    obj = lambda props, req: {'type': 'object', 'properties': props, 'required': req}
    return [
        {'name': 'search', 'description': 'Найти товары в каталоге города по словам (бренд, вкус, описание). Возвращает id для правок.',
         'input_schema': obj({'city': city, 'query': {'type': 'string'}}, ['city', 'query'])},
        {'name': 'brands', 'description': 'Список брендов города с количеством позиций, по разделам.',
         'input_schema': obj({'city': city}, ['city'])},
        {'name': 'brand_items', 'description': 'Все позиции одного бренда в городе.',
         'input_schema': obj({'city': city, 'brand': {'type': 'string'}}, ['city', 'brand'])},
        {'name': 'remove', 'description': 'Убрать позиции по id (id из последнего search/brand_items; после remove id меняются).',
         'input_schema': obj({'city': city, 'ids': {'type': 'array', 'items': {'type': 'integer'}}}, ['city', 'ids'])},
        {'name': 'add', 'description': 'Добавить позиции. Если такая уже есть — допишет недостающие фасовки.',
         'input_schema': obj({'city': city, 'items': {'type': 'array', 'items': item}}, ['city', 'items'])},
        {'name': 'update', 'description': 'Изменить позицию: название, описание, фасовки (полный новый список), метку.',
         'input_schema': obj({'city': city, 'id': {'type': 'integer'}, 'name': {'type': 'string'}, 'desc': {'type': 'string'},
                              'weights': {'type': 'array', 'items': {'type': 'string'}}, 'tag': {'type': 'string'}}, ['city', 'id'])},
        {'name': 'replace_brand', 'description': 'Полностью заменить ассортимент бренда новым списком (прислали актуальный список по бренду).',
         'input_schema': obj({'city': city, 'brand': {'type': 'string'}, 'items': {'type': 'array', 'items': item}}, ['city', 'brand', 'items'])},
        {'name': 'file_replace_all', 'description': 'Присланный файл — полная ведомость остатков: заменить ВЕСЬ табак и уголь города тем, что в файле. Кальяны, чаши, аксессуары не трогает.',
         'input_schema': obj({'city': city}, ['city'])},
        {'name': 'file_add_all', 'description': 'Добавить всё распознанное из присланного файла, ничего не убирая.',
         'input_schema': obj({'city': city}, ['city'])},
        {'name': 'undo', 'description': 'Вернуть каталог города к версии до последнего изменения.',
         'input_schema': obj({'city': city}, ['city'])},
    ]


def wkey(x):
    m = re.match(r'\d+', x)
    return -int(m.group()) if m else 0


def run_tool(cat, allowed, name, inp):
    city = inp.get('city')
    if city not in allowed:
        return {'ошибка': f'нет доступа к городу {city}'}
    rows = cat.rows[city]
    text_of = lambda r: cat.norm(' '.join([r[1], r[2], r[3]]))
    if name == 'search':
        words = [cat.norm(w) for w in inp['query'].split() if cat.norm(w)]
        hits = [i for i, r in enumerate(rows) if words and all(w in text_of(r) for w in words)]
        if not hits and words:
            hits = [i for i, r in enumerate(rows) if any(w in text_of(r) for w in words)]
        return {'найдено': len(hits), 'позиции': [cat.view(city, i) for i in hits[:40]]}
    if name == 'brands':
        out = {}
        for r in rows:
            d = out.setdefault(TYPES[r[0]], {})
            d[r[1]] = d.get(r[1], 0) + 1
        return out
    if name == 'brand_items':
        b = cat.norm(inp['brand'])
        return [cat.view(city, i) for i, r in enumerate(rows) if cat.norm(r[1]) == b][:300]
    if name == 'remove':
        ids = {i for i in inp['ids'] if 0 <= i < len(rows)}
        gone = [f'{rows[i][1]} {rows[i][2]}' for i in sorted(ids)]
        cat.rows[city] = [r for i, r in enumerate(rows) if i not in ids]
        cat.log.append(f'{CITIES[city]}: убрано {len(gone)}')
        return {'убрано': gone, 'внимание': 'id изменились; для новых правок снова search'}
    if name in ('add', 'replace_brand'):
        before = 0
        if name == 'replace_brand':
            b = cat.norm(inp['brand'])
            before = sum(1 for r in rows if cat.norm(r[1]) == b)
            cat.rows[city] = rows = [r for r in rows if cat.norm(r[1]) != b]
        added, extended = [], []
        index = {(r[0], cat.norm(r[1]), cat.norm(r[2])): r for r in rows}
        for it in inp['items']:
            w = [x.strip() for x in (it.get('weights') or ['шт']) if x.strip()]
            key = (it['type'], cat.norm(it['brand']), cat.norm(it['name']))
            if key in index:
                r = index[key]
                new_w = [x for x in w if x not in r[5]]
                if new_w:
                    r[5] = sorted(r[5] + new_w, key=wkey)
                    extended.append(f'{r[1]} {r[2]} +{", ".join(new_w)}')
                continue
            desc = it.get('desc') or ''
            r = [it['type'], it['brand'].strip(), it['name'].strip(), desc,
                 stock.cats(it['name'] + ' ' + desc) if it['type'] == 't' else [], sorted(w, key=wkey), None, it.get('tag') or '']
            rows.append(r); index[key] = r; added.append(f'{r[1]} {r[2]}')
        cat.log.append(f'{CITIES[city]}: ' + (f'бренд {inp["brand"]} обновлён' if name == 'replace_brand' else f'добавлено {len(added)}'))
        res = {'добавлено': added, 'добавлены фасовки': extended}
        if name == 'replace_brand':
            res['было позиций у бренда'] = before
        return res
    if name == 'update':
        i = inp['id']
        if not 0 <= i < len(rows):
            return {'ошибка': 'нет такого id'}
        r = rows[i]
        if inp.get('name'): r[2] = inp['name']
        if 'desc' in inp: r[3] = inp['desc']
        if inp.get('weights'): r[5] = sorted(inp['weights'], key=wkey)
        if 'tag' in inp: r[7] = inp['tag']
        cat.log.append(f'{CITIES[city]}: изменено {r[1]} {r[2]}')
        return {'теперь': cat.view(city, i)}
    if name in ('file_replace_all', 'file_add_all'):
        tob, coal = cat.file_items.get('parsed', ([], []))
        if not tob and not coal:
            return {'ошибка': 'в файле не распознаны товары автоматически — добавляй через add по тексту файла'}
        if name == 'file_replace_all':
            new, replaced, a, r = stock.apply(rows, [list(x) for x in tob], [list(x) for x in coal])
            if not replaced:
                return {'ошибка': 'в файле слишком мало позиций для полной замены — используй add'}
            cat.rows[city] = new
            cat.log.append(f'{CITIES[city]}: ведомость')
            return {'заменено': [TYPES[x] for x in replaced], 'новых': a, 'убрано': r, 'сейчас': cat.counts(city)}
        res = run_tool(cat, allowed, 'add', {'city': city, 'items': [
            {'type': x[0], 'brand': x[1], 'name': x[2], 'desc': x[3], 'weights': x[5]} for x in tob + coal]})
        return {'добавлено': len(res['добавлено']), 'добавлены фасовки': len(res['добавлены фасовки'])}
    if name == 'undo':
        p = os.path.join(DATA, f'{city}.prev.json')
        if not os.path.exists(p):
            return {'ошибка': 'предыдущей версии нет'}
        cat.rows[city] = stock.load(p)
        cat.log.append(f'{CITIES[city]}: откат')
        return {'вернул': cat.counts(city)}
    return {'ошибка': 'неизвестный инструмент'}


def claude(system, messages, tools):
    body = json.dumps({'model': MODEL, 'max_tokens': 4000, 'system': system, 'messages': messages, 'tools': tools}).encode()
    req = urllib.request.Request('https://api.anthropic.com/v1/messages', data=body, headers={
        'x-api-key': AKEY, 'anthropic-version': '2023-06-01', 'content-type': 'application/json'})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            print('claude http', e.code, e.read()[:300])
            if e.code in (429, 500, 529) and attempt < 2:
                time.sleep(10 * (attempt + 1)); continue
            raise


def assistant(cat, allowed, text, history, file_note=''):
    system = (
        'Ты помощник оптовой компании shpods (табак и уголь для кальяна, Казахстан). '
        f'Ты ведёшь онлайн-каталог {SITE} для городов: {", ".join(CITIES[c] for c in allowed)} '
        f'(коды для инструментов: {", ".join(allowed)}). Пишет партнёр-менеджер. Его просьбы — правки ассортимента: '
        'убрать, добавить, изменить, обновить по прайсу. Цены в каталог НЕ пишутся никогда.\n'
        'Правила: перед удалением или изменением найди позиции через search/brand_items и бери их id. '
        'Если запрос однозначный — делай сразу, не переспрашивай. Если под описание подходят разные товары и неясно какой — '
        'коротко спроси. Если у партнёра один город — работай с ним без вопросов о городе. '
        'Новые позиции оформляй как соседние позиции того же бренда (посмотри brand_items). Бренды пиши как в каталоге. '
        'Удаляй больше 30 позиций разом, только если партнёр явно просит.\n'
        'Ответ партнёру — по-русски, коротко, как в мессенджере, без markdown и звёздочек: что сделал (перечисли) и что не нашёл. '
        'Изменения появятся на сайте через несколько минут. Если удалил много — напомни, что можно написать «верни как было».\n'
        'Сейчас в каталоге: ' + '; '.join(f'{CITIES[c]} — {cat.counts(c)}' for c in allowed))
    content = (text + '\n\n' if text else '') + file_note if file_note else (text or '(пустое сообщение)')
    messages = history + [{'role': 'user', 'content': content}]
    tools = tools_spec()
    for _ in range(25):
        res = claude(system, messages, tools)
        messages.append({'role': 'assistant', 'content': res['content']})
        uses = [b for b in res['content'] if b.get('type') == 'tool_use']
        if res.get('stop_reason') != 'tool_use' or not uses:
            return ''.join(b.get('text', '') for b in res['content'] if b.get('type') == 'text').strip() or 'Готово.'
        results = []
        for b in uses:
            try:
                out = run_tool(cat, allowed, b['name'], b['input'])
            except Exception as e:
                out = {'ошибка': repr(e)}
            results.append({'type': 'tool_result', 'tool_use_id': b['id'], 'content': json.dumps(out, ensure_ascii=False)[:60000]})
        messages.append({'role': 'user', 'content': results})
    return 'Запрос получился слишком длинным, разбейте его на части.'


# ---------- режим без Claude: простые фразы ----------
RM_RE = re.compile(r'^\s*(убери|убрать|удали|удалить|нет|закончил\w*|кончил\w*|нету)\b[\s:,-]*', re.I)
ADD_RE = re.compile(r'^\s*(добавь|добавить|появил\w*|пришл\w*|пришёл|пришел|есть)\b[\s:,-]*', re.I)
UNDO_RE = re.compile(r'\b(верни|вернуть|отмени|отмена|откат)\b', re.I)
W_RE = re.compile(r'(\d{2,3})\s*(?:г|гр|g|gr|грамм)?\b', re.I)


def city_of(allowed, text):
    if len(allowed) == 1:
        return allowed[0]
    t = text.lower()
    hits = [c for c, words in {'almaty': ('алм', 'almaty'), 'astana': ('аст', 'astana', 'нур')}.items() if c in allowed and any(w in t for w in words)]
    return hits[0] if len(hits) == 1 else None


def strip_city(s):
    return re.sub(r'\b(в\s+)?(алмат\w*|астан\w*|almaty|astana)\b', '', s, flags=re.I).strip(' ,.')


def phrases(s):
    return [p.strip(' ,.;') for p in re.split(r'[,;\n]|\s+и\s+(?=[A-Za-zА-Яа-яЁё])', s) if p.strip(' ,.;')]


def simple(cat, allowed, text, file_parsed):
    city = city_of(allowed, text)
    if not city and file_parsed is None and len(allowed) > 1:
        # город не указан, а доступ к обоим — делаем в каждом городе
        return '\n'.join(simple(cat, [c], text, None) for c in allowed)
    if not city:
        return 'Для какого города этот файл? Пришлите его ещё раз с подписью «Алматы» или «Астана».'
    name = CITIES[city]
    if file_parsed is not None:
        tob, coal = file_parsed
        if not tob and not coal:
            return 'Не нашёл в файле товаров. Нужна ведомость, где названия вида «Бренд 200 g Вкус, шт».'
        if re.search(r'добав', text, re.I):
            r = run_tool(cat, allowed, 'file_add_all', {'city': city})
            return f'{name}: добавил из файла {r.get("добавлено", 0)} позиций, ничего не убирал.'
        r = run_tool(cat, allowed, 'file_replace_all', {'city': city})
        if 'ошибка' in r:
            return f'{name}: в файле мало позиций, полностью заменять не стал. Если нужно только добавить — пришлите файл с подписью «добавь».'
        return (f'{name}: обновил по файлу. Новых позиций {r["новых"]}, убрано {r["убрано"]}.\n'
                f'Сейчас: {r["сейчас"]}.\nЕсли что-то не так — напишите «верни как было».')
    if UNDO_RE.search(text):
        r = run_tool(cat, allowed, 'undo', {'city': city})
        return f'{name}: вернул как было ({r["вернул"]}).' if 'вернул' in r else 'Возвращать нечего.'
    body = strip_city(text)
    if RM_RE.match(body):
        done, missing, unclear = [], [], []
        for p in phrases(RM_RE.sub('', body, count=1)):
            hits = run_tool(cat, allowed, 'search', {'city': city, 'query': p})
            words = [cat.norm(w) for w in p.split() if cat.norm(w)]
            exact = [x for x in hits['позиции'] if all(w in cat.norm(' '.join([x['бренд'], x['название'], x['описание']])) for w in words)]
            toks = lambda x: {cat.norm(w) for w in re.split(r'[\s,()/-]+', ' '.join([x['бренд'], x['название'], x['описание']])) if cat.norm(w)}
            whole = [x for x in exact if all(any(tk == w or tk.startswith(w) for tk in toks(x)) for w in words)]
            if len(exact) > 1 and len(whole) >= 1:
                exact = whole
            if len(exact) == 1:
                x = exact[0]
                run_tool(cat, allowed, 'remove', {'city': city, 'ids': [x['id']]})
                done.append(f'{x["бренд"]} {x["название"]}')
            elif not exact:
                missing.append(p)
            else:
                unclear.append(p + ': ' + '; '.join(f'{x["бренд"]} {x["название"]}' for x in exact[:6]) + ('…' if len(exact) > 6 else ''))
        out = [f'{name}: убрал — {", ".join(done)}.'] if done else []
        if missing: out.append('Не нашёл: ' + ', '.join(missing) + '.')
        if unclear: out.append('Подходит несколько, напишите точнее:\n' + '\n'.join(unclear))
        return '\n'.join(out) or 'Не понял, что убрать.'
    if ADD_RE.match(body):
        rows = cat.rows[city]
        brands = sorted({(r[1], r[0]) for r in rows}, key=lambda b: -len(b[0]))
        done, bad = [], []
        for p in phrases(ADD_RE.sub('', body, count=1)):
            ws = [m + ' г' for m in W_RE.findall(p)]
            rest = W_RE.sub('', p).replace(' г ', ' ').strip(' ,.-')
            rest = re.sub(r'\s+(г|гр|и)$', '', rest).strip()
            if ':' in rest:
                b, n = [x.strip() for x in rest.split(':', 1)]; ty = next((t for bb, t in brands if bb.lower() == b.lower()), 't')
                b = next((bb for bb, t in brands if bb.lower() == b.lower()), b)
            else:
                hit = next(((bb, t) for bb, t in brands if rest.lower().startswith(bb.lower() + ' ') or rest.lower() == bb.lower()), None)
                if hit:
                    b, ty = hit; n = rest[len(b):].strip()
                else:  # новый бренд: первое слово — бренд, остальное — вкус
                    parts = rest.split(None, 1)
                    if not parts:
                        bad.append(p); continue
                    b, ty, n = parts[0], 't', (parts[1] if len(parts) > 1 else parts[0])
            if not n:
                bad.append(p); continue
            if not ws:
                same = [r[5] for r in rows if r[1] == b]
                ws = same[0][:1] if same else ['шт']
            r = run_tool(cat, allowed, 'add', {'city': city, 'items': [{'type': ty, 'brand': b, 'name': n, 'weights': ws}]})
            got = r['добавлено'] + r['добавлены фасовки']
            done += got if got else [f'{b} {n} (уже есть)']
        out = [f'{name}: добавил — {", ".join(done)}.'] if done else []
        if bad:
            out.append('Не понял бренд: ' + ', '.join(bad) + '. Напишите так: «добавь Бренд: Вкус 200 г».')
        return '\n'.join(out) or 'Не понял, что добавить.'
    return ('Я понимаю такие сообщения:\n'
            '• убери Хулиган Чо, Deus Cola\n'
            '• добавь Black Burn Cola 200 и 25 г\n'
            '• добавь Новый бренд: Вкус 200 г\n'
            '• верни как было\n'
            '• или пришлите ведомость файлом (с подписью «добавь», если ничего не убирать)')


def read_file(msg):
    doc = msg['document']
    name = doc.get('file_name') or 'file'
    if doc.get('file_size', 0) > 20_000_000:
        return None, 'Файл больше 20 МБ, Telegram не даёт боту его скачать.'
    info = tg('getFile', file_id=doc['file_id'])
    tmp = os.path.join(tempfile.mkdtemp(), os.path.basename(name))
    urllib.request.urlretrieve(f'https://api.telegram.org/file/bot{TOKEN}/{info["file_path"]}', tmp)
    return tmp, name


def git(*args):
    return subprocess.run(['git', '-C', ROOT, *args], check=True, capture_output=True, text=True).stdout


MENTION_RE = re.compile(r'@\w+bot\b', re.I)


def relevant_in_group(m):
    """В беседе реагируем только на команды каталога, файлы, упоминание бота и ответы боту."""
    text = (m.get('text') or m.get('caption') or '')
    if MENTION_RE.search(text) or (m.get('reply_to_message') or {}).get('from', {}).get('is_bot'):
        return True
    if m.get('document') and re.search(r'\.(xlsx|xlsm|xls|csv)$', m['document'].get('file_name') or '', re.I):
        return True
    t = text.strip()
    return bool(RM_RE.match(t) or ADD_RE.match(t) or re.match(r'^\s*(верни|отмени|откат)\b', t, re.I))


def handle_chat(cat, state, users, pw, chat, msgs):
    h = uid_hash(msgs[0]['from']['id'])
    for m in msgs:
        for k in ('text', 'caption'):
            if m.get(k):
                m[k] = MENTION_RE.sub('', m[k]).strip()
    allowed = users.get(h)
    texts = [(m.get('text') or m.get('caption') or '').strip() for m in msgs]
    if not allowed:  # без пароля: спрашиваем город один раз и запоминаем
        t = ' '.join(texts).lower()
        got = list(CITIES) if re.search(r'\b(оба|обе|все|both|all)\b', t) else \
            [c for c, ws in {'almaty': ('алм', 'almaty'), 'astana': ('аст', 'astana', 'нур')}.items() if any(w in t for w in ws)]
        has_cmd = any(m.get('document') for m in msgs) or any(
            RM_RE.match(strip_city(x)) or ADD_RE.match(strip_city(x)) for x in texts)
        if got and has_cmd:  # «убери Хулиган Чо в Алматы» — запоминаем город и сразу выполняем
            state['users'][h] = got; users[h] = got; allowed = got
        elif got:
            state['users'][h] = got; users[h] = got
            return (f'Готово, ваш город: {", ".join(CITIES[c] for c in got)}. Теперь просто пишите, что убрать или добавить, '
                    'например «убери Хулиган Чо» или «добавь Black Burn Cola 200 и 25 г». Можно прислать ведомость файлом.')
        else:
            return 'Здравствуйте! Это бот каталога shpods. Какой у вас город: Алматы, Астана или оба? (Ответьте на это сообщение.)'
    text = '\n'.join(t for t in texts if t and not t.startswith(('/start', '/help')))
    note = ''
    files = [m for m in msgs if m.get('document')]
    if files:
        try:
            path, name = read_file(files[-1])
            if path is None:
                return name
            cat.file_items['parsed'] = ([], [])
            tob, coal, _ = stock.parse(path, {r[1] for c in allowed for r in cat.rows[c]})
            cat.file_items['parsed'] = (tob, coal)
            brands = sorted({r[1] for r in tob})
            raw = '\n'.join(' | '.join(r) for r in stock.read_cells(path)[:400])
            note = (f'[Партнёр прислал файл «{name}». Автоматически распознано: табак {len(tob)} позиций '
                    f'(бренды: {", ".join(brands[:40])}{"…" if len(brands) > 40 else ""}), уголь {len(coal)}. '
                    'Если это полная ведомость остатков и партнёр не просил иного — file_replace_all. '
                    'Если просит только добавить — file_add_all. Если распознано мало — разбери текст файла сам и добавь через add.]\n'
                    f'Начало файла:\n{raw[:12000]}')
        except Exception as e:
            print('file error', repr(e))
            note = '[Партнёр прислал файл, но его не удалось прочитать: нужен Excel (.xlsx, .xls) или .csv. Скажи ему об этом.]'
    if not AKEY:  # режим без Claude
        return simple(cat, allowed, text, cat.file_items.get('parsed') if files else None)
    if not text and not note:
        return ('Пишите, что поменять в каталоге, например: «убери Хулиган Чо», «добавь Black Burn Cola 200 и 25 г», '
                '«у Deus закончились Cola и Yuzu». Можно прислать прайс или ведомость файлом.')
    hist = [x for x in state['history'].get(h, []) if time.time() - x[0] < 3 * 3600][-6:]
    history = [{'role': r, 'content': c} for _, r, c in hist]
    try:
        answer = assistant(cat, allowed, text, history, note)
    except Exception as e:
        print('claude error', repr(e))
        answer = 'Не получилось обработать сообщение, попробуйте ещё раз через пару минут.'
    hist += [(time.time(), 'user', (text or '[файл]')[:1500]), (time.time(), 'assistant', answer[:1500])]
    state['history'][h] = hist[-6:]
    return answer


def main():
    if not TOKEN:
        print('нет TG_BOT_TOKEN — пропускаю'); return
    updates = tg('getUpdates', timeout=0, allowed_updates='["message"]')
    if not updates:
        print('нет сообщений'); return
    state = load_state()
    users = {**legacy_users(), **state['users']}
    pw = passwords()
    cat = Catalog()
    chats = {}
    for u in updates:
        m = u.get('message') or {}
        if not (m.get('chat', {}).get('id') and m.get('from')) or m['from'].get('is_bot'):
            continue
        group = m['chat'].get('type') in ('group', 'supergroup')
        if group and not relevant_in_group(m):
            continue  # обычная переписка в беседе — молчим
        chats.setdefault((m['chat']['id'], m['from']['id']), []).append(m)
    replies = []
    for (chat, _), msgs in chats.items():
        group = msgs[0]['chat'].get('type') in ('group', 'supergroup')
        replies.append((chat, handle_chat(cat, state, users, pw, chat, msgs), msgs[-1]['message_id'] if group else None))
    cat.save()
    with open(STATE, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=0)
    git('add', 'opt/data', 'opt/bot/state.json')
    if git('status', '--porcelain', 'opt/data', 'opt/bot/state.json').strip():
        git('-c', 'user.name=shpods-bot', '-c', 'user.email=bot@users.noreply.github.com',
            'commit', '-m', 'Каталог (бот): ' + ('; '.join(cat.log) or 'доступы и память'))
        for _ in range(3):
            try:
                git('pull', '--rebase', '-q', 'origin', 'main'); git('push', '-q', 'origin', 'HEAD:main'); break
            except subprocess.CalledProcessError as e:
                print('push retry', e.stderr); time.sleep(5)
        else:
            replies = [(c, 'Не смог сохранить изменения на сайт, попробуйте через 10 минут.', r) for c, _, r in replies]
    for chat, text, reply_to in replies:
        send(chat, text, reply_to)
    tg('getUpdates', offset=updates[-1]['update_id'] + 1, timeout=0)


if __name__ == '__main__':
    main()
