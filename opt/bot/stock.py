"""Разбор ведомости остатков (xlsx / xls / csv) в строки каталога opt/data/<город>.json.

Строка каталога: [тип, бренд, название, описание, категории, фасовки, цена, метка]
тип: t — табак, c — уголь, h — кальяны, b — чаши, a — аксессуары.
Цены сюда никогда не пишутся (всегда None).
"""
import csv, json, re, collections

CYR = re.compile('[А-Яа-яЁё]')
TYPE_ORDER = {'t': 0, 'c': 1, 'h': 2, 'b': 3, 'a': 4}

BRAND_FIX = [
    (r'^kz\s+black\s*burn\b', 'Black Burn'), (r'^blackburn\b', 'Black Burn'), (r'^kz\s+overdose\b', 'Overdose'),
    (r'^black burn hit\b', 'Black Burn Hit'), (r'^deus\b', 'Deus'), (r'^naшbliss\b', 'NAШ Bliss'),
    (r'^jent cigar\b', 'JENT Cigar'), (r'^kraken\b', 'Kraken'), (r'^noar\b', 'NOAR'),
]
COAL_WORDS = ('уголь', 'угли', 'coco', 'crown', 'moyo', 'koba', 'skills', 'zama', 'dark', 'hookah market', 'cocoloss', 'cocotime')

K = {
 'berry': 'малин клубни землян черни голуби ежеви сморо вишн череш клюкв бузин крыжов ягод барбар брусн ирга облепих berry berr cherry currant barberry'.split(),
 'fruit': 'яблок груш персик абрикос дын арбуз виноград слив гранат фейхоа киви банан айв курага черносл апорт изабел финик хурм кактус фрукт ревен apple pear peach melon kiwi plum banana grape fig pomegranate apricot feijoa fruit'.split(),
 'citrus': 'лимон лайм апельсин грейпфрут мандарин клементин помело юдзу цитрус каламанси танжел бергамот lemon lime orange grapefruit mandarin citrus tangerine yuzu bergamot pomelo'.split(),
 'tropic': 'манго ананас маракуй личи гуав папай кокос тропи пина мангуст марул mango pineapple passion maracuja lychee guava papaya coconut tropic'.split(),
 'sweet': 'печен конфет леденц мармелад жвачк драже скитл крем морожен ванил карамел пудинг пирог крамбл шоколад десерт халв вафл попкорн суфле йогурт синабон тирамису сгущ рафаэлло сникерс бабл мишки сорбет каша милкшейк брюле джем варень желе мед мафин маршмел меренг бисквит cookie cake candy gum chocolate vanilla caramel cream milk dessert pie donut marshmallow muffin pudding cheesecake biscuit toffee honey sweet bubble'.split(),
 'drink': 'сок лимонад газиров шипучк кола тоник чай вино ром джин текил ликёр ликер стаут медовух морс смузи содов энергетик апероль ягерь миринд байкал фреш коктейл сироп матча улун масала виски квас абсент амаретто лимончелло пепси махито мохито cola tea soda lemonade juice wine rum gin beer stout coffee energy mojito whisk tonic cocktail drink chai shake'.split(),
 'fresh': 'холод лед лёд мят свежест холс хвой можжевел ёлк елк эвкалипт винтергрин айсберг арктик ice mint frost cool menthol arctic'.split(),
 'spice': 'прян сандал имбир базилик жасмин роз лаванд ромашк фиалк парфюм ветивер тонка лотос безаромат цветоч кедров орех перец табак сигар корохо кукуруз трав берли basil rose lavender herb grass cigar tobacco pepper cardamom cinnamon spice burley'.split(),
}

def cats(text):
    t = text.lower()
    return [k for k, ws in K.items() if any(w in t for w in ws)]

def cl(v):
    return re.sub(r'\s+', ' ', str(v)).strip()

def read_cells(path):
    """Все строки файла как списки непустых текстовых ячеек."""
    low = path.lower()
    rows = []
    if low.endswith('.xlsx') or low.endswith('.xlsm'):
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        for ws in wb.worksheets:
            for r in ws.iter_rows(values_only=True):
                rows.append([cl(v) for v in r if v is not None and cl(v)])
    elif low.endswith('.xls'):
        import xlrd
        wb = xlrd.open_workbook(path)
        for sh in wb.sheets():
            for i in range(sh.nrows):
                rows.append([cl(v) for v in sh.row_values(i) if cl(v)])
    elif low.endswith('.csv') or low.endswith('.txt'):
        raw = open(path, 'rb').read()
        for enc in ('utf-8-sig', 'cp1251'):
            try:
                text = raw.decode(enc); break
            except UnicodeDecodeError:
                continue
        dialect = csv.Sniffer().sniff(text[:4000], delimiters=';,\t') if ';' in text or ',' in text else csv.excel_tab
        for r in csv.reader(text.splitlines(), dialect):
            rows.append([cl(v) for v in r if cl(v)])
    else:
        raise ValueError('Нужен файл Excel (.xlsx, .xls) или .csv')
    return [r for r in rows if r]

TOB_RE = re.compile(r'^(.*?)\s+(\d+)\s*(?:g|gr|гр|г|грамм)\.?\s+(.+)$', re.I)
TOB_RE2 = re.compile(r'^(.*?)\s+(25|30|40|50|100|125|200|250)\s+(.+)$')  # фасовка без «г»

def parse(path, known_brands=()):
    """Возвращает (табак, уголь, нераспознанные строки)."""
    canon = {b.lower(): b for b in known_brands}
    items = collections.OrderedDict(); coal = []; skipped = []
    for row in read_cells(path):
        cand = next((c for c in row if len(c) > 6 and not re.fullmatch(r'[\d\s.,]+', c)), None)
        if not cand:
            continue
        s = cl(cand)
        unit = 'кг' if re.search(r',\s*кг\.?$', s) else 'шт'
        s = re.sub(r',\s*(шт|кг|ш)\.?$', '', s).strip()
        low = s.lower()
        if unit == 'кг' or any(w in low for w in COAL_WORDS) and not TOB_RE.match(s):
            if any(w in low for w in COAL_WORDS):
                coal.append([s, unit])
            continue
        m = TOB_RE.match(s) or TOB_RE2.match(s)
        if not m:
            if len(s) > 12 and CYR.search(s) is None and ' ' in s:
                skipped.append(s)
            continue
        brand, w, rest = m.group(1).strip(), m.group(2), m.group(3).strip()
        if len(brand) > 40 or brand.lower().startswith(('наименование', 'итого', 'номенклатура')):
            continue
        for pat, rep in BRAND_FIX:
            if re.match(pat, brand, re.I):
                brand = re.sub(pat, rep, brand, flags=re.I); break
        brand = canon.get(brand.lower(), brand)
        rest = re.sub(r'\(\s*', '(', rest); rest = re.sub(r'\s*\)', ')', rest)
        parens = re.findall(r'\(([^()]*)\)?', rest)
        main = re.sub(r'\([^()]*\)?', '', rest).strip(' ,')
        desc = ', '.join(p.strip() for p in parens if p.strip())
        if not main:
            main, desc = desc, ''
        key = (brand.lower(), main.lower().replace('ё', 'е'))
        it = items.setdefault(key, {'b': brand, 'n': main, 'd': desc, 'w': []})
        if not it['d'] and desc:
            it['d'] = desc
        if w + ' г' not in it['w']:
            it['w'].append(w + ' г')
    tob = []
    for it in items.values():
        it['w'].sort(key=lambda x: -int(x.split()[0]))
        tob.append(['t', it['b'], it['n'], it['d'], cats(it['n'] + ' ' + it['d']), it['w'], None, ''])
    coal_rows = []
    seen = set()
    for name, unit in coal:
        nm = re.sub(r'^(Угли|Уголь)\s+', '', name)
        nm = re.sub(r'\s*\(HORECA\)', ' HoReCa', nm)
        if nm.lower() in seen:
            continue
        seen.add(nm.lower())
        coal_rows.append(['c', 'Уголь', nm, 'кокосовый уголь', [], [unit], None, ''])
    return tob, coal_rows, skipped

def load(path):
    return json.load(open(path, encoding='utf-8'))

def save(path, rows):
    with open(path, 'w', encoding='utf-8') as f:
        f.write('[\n' + ',\n'.join(json.dumps(r, ensure_ascii=False, separators=(',', ':')) for r in rows) + '\n]\n')

def apply(rows, tob, coal):
    """Заменяет табак и/или уголь города на присланные. Кальяны, чаши, аксессуары не трогает."""
    old = {(r[0], r[1].lower(), r[2].lower()): r for r in rows}
    replace = set()
    if len(tob) >= 20: replace.add('t')
    if coal and ('t' in replace or len(coal) >= 3): replace.add('c')
    keep = [r for r in rows if r[0] not in replace]
    fresh = (tob if 't' in replace else []) + (coal if 'c' in replace else [])
    for r in fresh:  # сохраняем метки NEW/ХИТ, если товар уже был
        o = old.get((r[0], r[1].lower(), r[2].lower()))
        if o and o[7] and not r[7]:
            r[7] = o[7]
    out = keep + fresh
    gorder = {}
    for r in out:
        gorder.setdefault((r[0], r[1]), len(gorder))
    out.sort(key=lambda r: (TYPE_ORDER[r[0]], gorder[(r[0], r[1])]))
    before = {(r[0], r[1], r[2]) for r in rows if r[0] in replace}
    after = {(r[0], r[1], r[2]) for r in fresh}
    return out, replace, len(after - before), len(before - after)
