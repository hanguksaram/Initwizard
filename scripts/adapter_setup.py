#!/usr/bin/env python3
"""Шаг 2 мастера: подключения инстанса Gina к внешним системам (хостинг кода, трекер задач и другие).

Подключение («адаптер») — это запись на инстансе: адрес внешней системы и ссылка на секрет с учётными данными.
После него агенты ходят во внешнюю систему через Gina по внутреннему адресу, а учётные данные подставляет ядро.

Скрипт обращается к ядру Gina изнутри его пода (kubectl exec) — вход владельца для этого не нужен.
Секрет внешней системы читается из файла в каталоге секретов и уходит в под через стандартный ввод:
в аргументах командной строки, в выводе и в журнале мастера его нет.

  python3 scripts/adapter_setup.py list                      — что уже подключено к инстансу (только чтение)
  python3 scripts/adapter_setup.py readiness                 — есть ли агентам чем работать: код, задачи, канал общения (только чтение)
  python3 scripts/adapter_setup.py note <тип> --base-url https://…   — памятка администратору: что завести в интерфейсе Gina вручную
  python3 scripts/adapter_setup.py types [--all]             — какие системы умеет подключать этот инстанс (только чтение)
  python3 scripts/adapter_setup.py describe <тип>            — поля настройки и вид секрета для типа (только чтение)
  python3 scripts/adapter_setup.py secret-file <тип> <имя>   — создать пустой файл секрета <каталог секретов>/adapters/<имя>.env
  python3 scripts/adapter_setup.py secret-put <тип> <имя> [<слот>] --from-file <путь>   — записать в файл секрета ключ, который оператор
                                   прислал в чат: ключ сначала кладётся инструментом записи файлов во временный файл (не в команду),
                                   команда переносит его, удаляет временный файл и ничего не печатает
  python3 scripts/adapter_setup.py connect <тип> --name "…" --base-url https://… --secret-file <имя> [--alias a]
                                   [--set поле=значение]… [--description "…"] [--dry-run] --confirmed-by "<ответ оператора>"
  python3 scripts/adapter_setup.py check [--id <id> | --name "…"]   — проверить подключения запросом во внешнюю систему
  python3 scripts/adapter_setup.py remove (--id <id> | --name "…") [--foreign] --confirmed-by "<ответ оператора>"

Что скрипт умеет создавать: типы, которым не нужна настройка привязки (исходящие API: GitLab, Jira, GitHub и т. п.).
Типы с настройкой привязки (входящие очереди задач, каналы чата) он показывает, но не создаёт — см. wizard/2-connections.md.
"""
import argparse, getpass, json, os, re, stat, sys
import common as c

STATE_FILE = 'adapters.json'
ADAPTER_SECRETS = os.path.join(c.SECRETS, 'adapters')
ACTOR = 'installation-wizard/' + (re.sub(r'[^A-Za-z0-9._-]', '', getpass.getuser()) or 'operator')   # заголовок принимает только ASCII

# Подсказки для разговора с оператором. Список типов и их поля всегда берутся с инстанса; здесь только назначение.
PURPOSE = {
    'gitlab-outbound': 'хостинг кода', 'github-outbound': 'хостинг кода', 'gitea-outbound': 'хостинг кода',
    'bitbucket-outbound': 'хостинг кода', 'gitverse-outbound': 'хостинг кода', 'azure-devops-outbound': 'хостинг кода и задачи',
    'jira-outbound': 'трекер задач', 'yandex-tracker-outbound': 'трекер задач',
    'confluence-outbound': 'документация', 'jenkins-outbound': 'сервер сборок', 'teamcity-outbound': 'сервер сборок',
    'sonarqube-outbound': 'качество кода', 'figma-outbound': 'макеты',
}
# Для каких типов в пакете есть готовый навык агентов.
BASE_SKILL = {'gitlab-outbound': 'gitlab', 'jira-outbound': 'jira'}
# Запрос «кто я» для проверки учётной записи. Первые два проверены на живом инстансе; остальные — стандартные пути API систем.
WHOAMI = {
    'gitlab-outbound': ('/api/v4/user', 'username', True), 'jira-outbound': ('/rest/api/2/myself', 'name', True),
    'github-outbound': ('/user', 'login', False), 'gitea-outbound': ('/api/v1/user', 'login', False),
}


def core(requests, timeout=120):
    try:
        return c.core_call(requests, timeout=timeout)
    except RuntimeError as e:
        sys.exit(str(e))


SOURCE = {'how': 'ядро Gina, изнутри пространства инстанса'}


def get(path):
    """Чтение: изнутри пода, а без права exec — через внешний API токеном из gina.env."""
    st, d, how = c.core_get(path)
    SOURCE['how'] = 'ядро Gina, ' + how
    if st == 0:
        sys.exit('ядро Gina не читается: %s. Подключения можно только посмотреть и завести в интерфейсе Gina (wizard/2-connections.md, раздел 2.6).' % d)
    return st, d


def write(method, path, body):
    return core([{'method': method, 'path': path, 'body': body, 'headers': {'x-gina-on-behalf-of': ACTOR}}])[0]


def err_text(body):
    if isinstance(body, dict):
        return '%s%s' % (body.get('error') or body.get('message') or json.dumps(body, ensure_ascii=False)[:300],
                         ' (код %s)' % body['code'] if body.get('code') else '')
    return str(body)[:300]


def load_types():
    st, d = get('/api/adapters/types')
    if st == 404:
        sys.exit('ядро этого инстанса не отдаёт список типов подключений (/api/adapters/types → 404): версия ядра не поддерживается этим шагом')
    if st != 200 or not isinstance(d, list):
        sys.exit('список типов подключений не читается: HTTP %s %s' % (st, err_text(d)))
    return {t['key']: t for t in d}


def type_or_exit(types, key):
    t = types.get(key)
    if not t:
        sys.exit('типа «%s» на этом инстансе нет. Список: python3 scripts/adapter_setup.py types --all' % key)
    if not t.get('enabled'):
        sys.exit('тип «%s» на этом инстансе выключен' % key)
    return t


def fields(t):
    return {k: v for k, v in (t.get('config_schema') or {}).items() if k != 'secret_refs' and isinstance(v, dict)}


def slots(t):
    return dict((t.get('config_schema') or {}).get('secret_refs') or {})


SECRET_RU = (('an access token', 'токен доступа'), ('a token or username and password', 'токен либо логин и пароль'), ('username and token', 'логин и токен'),
             ('username and password', 'логин и пароль'), ('a GitVerse access token', 'токен доступа GitVerse'), ('an Azure DevOps Server personal access token', 'персональный токен Azure DevOps Server'),
             ('token, auth type and organization coordinates', 'токен, вид авторизации и идентификатор организации'), ('kubeconfig, or token/token_file and optional CA data', 'kubeconfig либо токен и, если нужно, сертификат'))


def secret_hint(text):
    """Описание секрета из ядра без служебной приставки о форме ссылки."""
    s = re.sub(r'^secret:<uuid>(?:,[^ ]+ or [^ ]+)?\s*(?:containing|with)?\s*', '', str(text)) or str(text)
    for en, ru in SECRET_RU:
        if s == en:
            return '%s (в описании ядра: %s)' % (ru, en)
    return s


def one_call(t):
    """Тип создаётся одним запросом, если его привязке не нужны настройки."""
    return not (t.get('binding_schema') or {})


def live_instances(type_key=None):
    st, d = get('/api/adapters/instances?exclude_archived=true&limit=200' + ('&type=' + type_key if type_key else ''))
    if st != 200 or not isinstance(d, dict):
        sys.exit('список подключений не читается: HTTP %s %s' % (st, err_text(d)))
    return [i for i in d.get('items', []) if i.get('state') != 'archived']


def usage():
    st, d = get('/api/adapters/binding-usage')
    return d.get('items', []) if st == 200 and isinstance(d, dict) else []


def upstreams():
    """{id подключения: адрес внешней системы} — чтобы оператор мог сверить, та ли это система."""
    st, d = get('/api/adapters/resources')
    out = {}
    for i in (d.get('items', []) if st == 200 and isinstance(d, dict) else []):
        r = i.get('resources') or {}
        url = (r.get('config') or {}).get('base_url') or (r.get('config') or {}).get('server_url') or r.get('url')
        if url: out[i.get('id')] = str(url).rstrip('/')
    return out


def mine():
    return c.load_state(STATE_FILE, {'items': []})


def find_instance(a):
    items = live_instances()
    if a.id:
        hit = [i for i in items if i['id'] == a.id]
    elif a.name:
        hit = [i for i in items if i['name'] == a.name]
    else:
        return None
    if len(hit) != 1:
        sys.exit('подключение не найдено среди действующих (или найдено несколько). Список: python3 scripts/adapter_setup.py list')
    return hit[0]


# ---------- чтение ----------

def cmd_list(_):
    items = live_instances(); use = usage(); st = mine(); own = {x['instance_id'] for x in st['items']}; up = upstreams()
    print('Подключения инстанса (действующие). Источник: %s.' % SOURCE['how'])
    for i in items:
        addrs = [u.get('alias_url') or u.get('url') for u in use if u.get('instance_id') == i['id']]
        print('  %-24s %-42s %-9s %s%s' % (i['type'], i['name'][:42], i['state'], ', '.join(a for a in addrs if a) or 'адреса для агентов нет',
                                           '   [создано мастером]' if i['id'] in own else ''))
        print('  %-24s внешняя система: %s; id %s; привязка %s' % ('', up.get(i['id'], 'адрес не показан ядром'), i['id'],
                                                                 ', '.join(u['binding_id'] for u in use if u.get('instance_id') == i['id'] and u.get('binding_id')) or 'нет'))
    kinds = {i['type'] for i in items}
    print('Хостинг кода: %s. Трекер задач: %s. Каналы общения: %s.' % (
        ', '.join(sorted(k for k in kinds if PURPOSE.get(k, '').startswith('хостинг'))) or 'не подключён',
        ', '.join(sorted(k for k in kinds if PURPOSE.get(k) == 'трекер задач')) or 'не подключён',
        ', '.join(str(u.get('display_name')) for u in use if u.get('direction') == 'conversation') or 'НЕТ'))
    if st.get('orphan_secrets'):
        print('Ключи, оставшиеся в хранилище секретов инстанса после убранных подключений (удаляет только владелец инстанса):')
        for o in st['orphan_secrets']:
            print('  %s — от подключения «%s», убрано %s' % (o['ref'], o['name'], o['ts'][:10]))


def cmd_readiness(_):
    """Есть ли у агентов путь к коду, к задачам и канал, по которому люди дают им работу."""
    items = live_instances(); use = usage(); up = upstreams()
    bound = {u.get('instance_id') for u in use if u.get('state') == 'active'}
    code = [i for i in items if PURPOSE.get(i['type'], '').startswith('хостинг') and i['id'] in bound]
    trk = [i for i in items if PURPOSE.get(i['type']) in ('трекер задач', 'хостинг кода и задачи') and i['id'] in bound]
    chans = [str(u.get('display_name')) for u in use if u.get('direction') == 'conversation' and u.get('state') == 'active']
    def line(found):
        return ', '.join('«%s» (%s, %s; навык агентов: %s)' % (i['name'], i['type'], up.get(i['id'], 'адрес не показан'), BASE_SKILL.get(i['type'], 'НЕТ')) for i in found)
    reasons, soft = [], []
    print('Готовность инстанса к работе агентов. Источник: %s.' % SOURCE['how'])
    print('  код:            %s' % (line(code) or 'НЕ ПОДКЛЮЧЁН'))
    print('  задачи:         %s' % (line(trk) or 'не подключены'))
    print('  канал общения:  %s' % (', '.join(chans) or 'НЕТ'))
    if not code:
        reasons.append('нет подключения к хостингу кода: читать репозиторий и открывать запросы на слияние агентам нечем')
    elif not any(i['type'] in BASE_SKILL for i in code):
        soft.append('к коду подключён %s, но готового навыка для него в пакете нет: агенты увидят только адрес' % ', '.join(sorted({i['type'] for i in code})))
    if not chans:
        reasons.append('нет канала общения: людям негде дать агентам задачу и получить ответ, а набора задач из трекера в этой установке нет')
    if not trk:
        soft.append('трекер задач не подключён: агенты берут задачу только из текста просьбы и не пишут в трекер')
    elif not any(i['type'] in BASE_SKILL for i in trk):
        soft.append('к задачам подключён %s, но готового навыка для него в пакете нет' % ', '.join(sorted({i['type'] for i in trk})))
    verdict = 'blocked' if reasons else ('limited' if soft else 'ready')
    print({'ready': 'ИТОГ: агентам есть чем работать.',
           'limited': 'ИТОГ: работать можно, с ограничениями:',
           'blocked': 'ИТОГ: АГЕНТАМ НЕЧЕМ РАБОТАТЬ. Методологию поставить можно, но пользы от неё не будет, пока не устранено:'}[verdict])
    for r in (reasons if verdict == 'blocked' else soft):
        print('  - ' + r)
    if verdict == 'blocked' and soft:
        print('Кроме того (работе не мешает, но ограничивает):')
        for r in soft:
            print('  - ' + r)
    if verdict == 'blocked':
        print('Скажи это оператору прямо и предложи выбор: остановиться до подключения либо ставить «на вырост» (wizard/2-connections.md, «Завершение шага»).')
    c.save_state('readiness.json', {'ts': c.now(), 'verdict': verdict, 'blocking': reasons, 'limits': soft, 'channels': chans,
                                   'code': [{'name': i['name'], 'type': i['type'], 'url': up.get(i['id'])} for i in code],
                                   'tracker': [{'name': i['name'], 'type': i['type'], 'url': up.get(i['id'])} for i in trk]})


def cmd_note(a):
    """Памятка тому, кто заведёт подключение руками в интерфейсе Gina."""
    t = type_or_exit(load_types(), a.type); same = live_instances(t['key'])
    print('ПАМЯТКА АДМИНИСТРАТОРУ ИНСТАНСА GINA (передай оператору текстом; секретов в ней нет)')
    outbound = 'http.proxy' in (t.get('capabilities') or []) or t['key'].endswith('-outbound')
    chat = any(str(x).startswith('chat.') for x in t.get('capabilities') or [])
    print('Нужно завести подключение к внешней системе, чтобы агенты ходили в неё через Gina и не видели ключей.' if outbound else
          ('Нужно подключить к инстансу канал общения: через него люди пишут агентам просьбы и получают ответы. Без канала дать агентам работу нечем.' if chat else
           'Нужно подключить к инстансу входящий источник событий. Какие события и по какому правилу принимать, решает оператор.'))
    print('  Тип подключения:   %s («%s»)' % (t['key'], t.get('display_name')))
    print('  Адрес системы:     %s' % (a.base_url or '<адрес назовёт оператор>'))
    print('  Имя подключения:   любое понятное, например «%s»' % (t.get('display_name') or t['key']).replace(' Outbound', ' API'))
    print('  Ключ:              %s. Техническая учётная запись, не личная: под ней агенты читают и пишут.' % ('; '.join('%s — %s' % (k, secret_hint(v)) for k, v in slots(t).items()) or 'не нужен'))
    if 'alias' in fields(t):
        print('  Короткий адрес:    %s' % ('НЕ задавать — тогда агенты найдут систему по общему адресу типа, на который рассчитаны навыки пакета' if not same else
                                          'ЗАДАТЬ свой (строчные латинские буквы, цифры, дефис): подключение этого типа уже есть (%s), второе без своего адреса сделает общий адрес неоднозначным'
                                          % ', '.join('«%s»' % i['name'] for i in same)))
    if not one_call(t):
        print('  Настройки привязки: %s — их значения решает оператор.' % ', '.join(t['binding_schema']))
    print('  Состояние:         включено (active), с привязкой для агентов.')
    print('Когда готово — скажите агенту мастера: он выполнит adapter_setup.py list и check и увидит подключение.')
    if outbound:
        print('Готовый навык агентов в пакете для этого типа: %s.' % BASE_SKILL.get(t['key'], 'нет — агенты получат только адрес и общее описание'))
    elif chat:
        print('После подключения скажите агенту мастера название канала: он проверит готовность (adapter_setup.py readiness) и обновит сведения о проекте.')


NO_CONNECT = ('Ядро этого инстанса создание подключений не поддерживает (маршрута нет): ключ не нужен, файл ключа не создаю, согласие не спрашивай. '
              'Подключения здесь заводятся в интерфейсе Gina. Памятка для ручной настройки: python3 scripts/adapter_setup.py note <тип>')


def connect_supported():
    """Умеет ли ядро создавать подключения одним запросом: пустой запрос ничего не создаёт и отклоняется проверкой (400), а 404 значит «маршрута нет».
    (True | False | None — проверить не удалось)"""
    try:
        st, d = c.core_call([{'method': 'POST', 'path': '/api/adapters/connect', 'body': {}}])[0]
    except RuntimeError:
        return None
    return False if st == 404 else (None if st in (401, 403) or st == 0 else True)


def support_line():
    s = connect_supported()
    return {True: 'Создание подключений мастером на этом инстансе: поддерживается.',
            False: 'Создание подключений мастером на этом инстансе НЕ ПОДДЕРЖИВАЕТСЯ ядром (маршрута нет). Скажи это оператору до того, как просить ключ: '
                   'подключения заводятся в интерфейсе Gina, мастер даёт памятку (note).',
            None: 'Создание подключений мастером: НЕ ВОЗМОЖНО или не проверено — нет права exec в под ядра либо ядро не принимает вызов. '
                  'Не проси у оператора ключ: подключения заводятся в интерфейсе Gina, мастер даёт памятку (note).'}[s], s


def cmd_types(a):
    types = load_types()
    print(support_line()[0])
    print('Типы подключений этого инстанса. «одним запросом» — мастер может создать; «в интерфейсе» — нужна настройка привязки, мастер не создаёт.')
    for key in sorted(types, key=lambda k: (PURPOSE.get(k, 'я'), k)):
        t = types[key]
        if not t.get('enabled') or (not one_call(t) and not a.all):
            continue
        if not a.all and not (key in PURPOSE or key.endswith('-outbound')):
            continue        # встроенные и служебные типы — только по --all
        print('  %-26s %-22s %-14s секрет: %s%s' % (key, PURPOSE.get(key, 'прочее'), 'одним запросом' if one_call(t) else 'в интерфейсе',
                                                    ', '.join(slots(t)) or 'не нужен',
                                                    '   [в пакете есть навык %s]' % BASE_SKILL[key] if key in BASE_SKILL else ''))
    print('Подробно о типе: python3 scripts/adapter_setup.py describe <тип>')


def cmd_describe(a):
    types = load_types()
    if a.type not in types and a.type + '-outbound' in types:
        sys.exit('типа «%s» нет. Есть «%s-outbound» — подключение, через которое агенты ходят в систему. Повтори: describe %s-outbound' % (a.type, a.type, a.type))
    t = type_or_exit(types, a.type)
    if a.type + '-outbound' in types:
        print('ВНИМАНИЕ: «%s» — это ВХОДЯЩИЙ источник (события и очереди), мастер его не создаёт. Чтобы агенты ходили в систему, нужен тип «%s-outbound».\n' % (a.type, a.type))
    print('%s — %s' % (t['key'], t.get('display_name')))
    print('Описание из ядра: %s' % t.get('description'))
    print('Назначение: %s. Готовый навык агентов в пакете: %s.' % (PURPOSE.get(t['key'], 'прочее'), BASE_SKILL.get(t['key'], 'нет')))
    line, ok_ = support_line()
    print(line)
    print('Тип допускает создание одним запросом: %s' % ('да' if one_call(t) else 'НЕТ — привязке нужны настройки (%s); настраивается в интерфейсе Gina' % ', '.join(t['binding_schema'])))
    print('Поля настройки (--base-url для base_url, остальные через --set поле=значение):')
    for k, v in fields(t).items():
        extra = '; '.join(x for x in ('по умолчанию %s' % json.dumps(v['default'], ensure_ascii=False) if 'default' in v else '',
                                      'пример %s' % v['example'] if 'example' in v else '') if x)
        print('  %-18s %-8s %s%s' % (k, v.get('type', ''), v.get('description', ''), ' (%s)' % extra if extra else ''))
    print('Секрет (кладётся в файл, не в команду):')
    for k, v in slots(t).items():
        print('  %-18s %s' % (k, secret_hint(v)))
    if not slots(t):
        print('  не нужен')
    live = live_instances(t['key'])
    if live:
        print('Уже подключено этого типа: %s. Второму подключению обязательно задай свой короткий адрес (--alias).' % ', '.join('«%s»' % i['name'] for i in live))


def cmd_secret_file(a):
    t = type_or_exit(load_types(), a.type)
    if connect_supported() is False:
        sys.exit(NO_CONNECT)
    if not re.match(r'^[a-z0-9][a-z0-9._-]{0,63}$', a.name):
        sys.exit('имя файла: строчные латинские буквы, цифры, точка, дефис, подчёркивание')
    if a.name + '.env' in c.SECRET_FILES:
        sys.exit('имя «%s» занято другим файлом каталога секретов (%s.env — доступ самого мастера). Возьми другое, например %s-agents.' % (a.name, a.name, a.name))
    os.makedirs(ADAPTER_SECRETS, mode=0o700, exist_ok=True)
    path = os.path.join(ADAPTER_SECRETS, a.name + '.env')
    if os.path.exists(path):
        sys.exit('файл уже есть: %s' % path)
    lines = ['# Учётные данные для подключения типа %s. Значения вписывает оператор. Файл не покидает эту машину,' % t['key'],
             '# кроме одной передачи в хранилище секретов инстанса при создании подключения.']
    for k, v in slots(t).items():
        lines += ['# %s: %s' % (k, secret_hint(v)), '# Одно значение — строкой: %s=<значение>. Несколько полей — по строке на поле: %s.username=…, %s.password=…' % (k, k, k), '%s=' % k]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    print('создан %s (права 600). Оператор вписывает значение сам; в чат его присылать не нужно.' % path)


def cmd_secret_put(a):
    """Ключ, присланный оператором в чат: значение приходит через стандартный ввод и сразу уходит в файл."""
    t = type_or_exit(load_types(), a.type); known = slots(t)
    slot = a.slot or (next(iter(known)) if len(known) == 1 else None)
    if slot not in known:
        sys.exit('укажи, какой это ключ: один из %s' % ', '.join(known))
    if a.from_file:
        src = os.path.expanduser(a.from_file); value = open(src, encoding='utf-8').read().strip(); os.remove(src)
    else:
        value = sys.stdin.read().strip()
    if not value or '\n' in value:
        sys.exit('ключ — одна строка: запиши его своим инструментом записи файлов во временный файл и передай --from-file <путь> (файл будет удалён)')
    os.makedirs(ADAPTER_SECRETS, mode=0o700, exist_ok=True)
    path = os.path.join(ADAPTER_SECRETS, a.name + '.env')
    keep = [l for l in (open(path, encoding='utf-8').read().split('\n') if os.path.exists(path) else []) if l.strip() and not l.startswith(slot + '=') and not l.startswith(slot + '.')]
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as f:
        f.write('\n'.join(keep + ['%s=%s' % (slot, value)]) + '\n')
    os.chmod(path, 0o600)
    print('ключ «%s» записан в %s (права 600); значение не показано.' % (slot, path))
    print('Скажи оператору: ключ остался в истории переписки — его стоит перевыпустить. После перевыпуска подключение придётся создать заново с новым ключом: '
          'поменять ключ у существующего подключения мастер не умеет.')


# ---------- запись ----------

def read_secret_file(name, t):
    path = name if os.path.sep in name else os.path.join(ADAPTER_SECRETS, name if name.endswith('.env') else name + '.env')
    path = os.path.expanduser(path)
    if not os.path.exists(path):
        sys.exit('нет файла секрета %s — создай его: python3 scripts/adapter_setup.py secret-file %s <имя>' % (path, t['key']))
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & 0o077:
        sys.exit('файл %s доступен другим пользователям (права %o) — выполни chmod 600' % (path, mode))
    known = slots(t); out = {}; empty = []
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1); k = k.strip(); v = v.strip()
        slot, _, sub = k.partition('.')
        if slot not in known:
            sys.exit('в файле секрета ключ «%s», а тип %s ждёт: %s' % (k, t['key'], ', '.join(known) or 'ничего'))
        if not v:
            empty.append(k); continue
        if sub:
            if not isinstance(out.setdefault(slot, {}), dict):
                sys.exit('в файле секрета «%s» задан и строкой, и по полям — оставь одно' % slot)
            out[slot][sub] = v
        else:
            if slot in out:
                sys.exit('в файле секрета «%s» задан дважды' % slot)
            out[slot] = v
    if empty and not out:
        sys.exit('файл секрета %s не заполнен: пусто у %s' % (path, ', '.join(empty)))
    if known and not out:
        sys.exit('в файле секрета %s нет значений' % path)
    for slot, v in list(out.items()):
        if isinstance(v, str) and v.startswith('{'):
            try:
                out[slot] = json.loads(v)
            except ValueError:
                sys.exit('значение «%s» начинается с «{», но это не JSON' % slot)
    return out, path


def typed(field, schema, raw):
    kind = schema.get('type')
    if kind == 'boolean':
        if raw.lower() not in ('true', 'false'):
            sys.exit('поле %s: нужно true или false' % field)
        return raw.lower() == 'true'
    if kind == 'integer':
        if not re.match(r'^-?\d+$', raw):
            sys.exit('поле %s: нужно целое число' % field)
        return int(raw)
    if kind == 'array':
        return [x.strip() for x in raw.split(',') if x.strip()]
    return raw


def build_config(a, t):
    known = fields(t); cfg = {}
    pairs = list(a.set or [])
    if a.base_url:
        pairs.append('base_url=' + a.base_url)
    if a.alias:
        pairs.append('alias=' + a.alias)
    for p in pairs:
        if '=' not in p:
            sys.exit('--set ждёт поле=значение, получено: %s' % p)
        k, v = p.split('=', 1); k = k.strip()
        if k not in known:
            sys.exit('у типа %s нет поля «%s». Поля: %s' % (t['key'], k, ', '.join(known)))
        if re.search(r'(?:^|_)(token|password|secret|private_key|api_key|apikey|credentials?)$', k, re.I):
            sys.exit('поле «%s» похоже на секрет: секреты кладутся только в файл секрета' % k)
        cfg[k] = typed(k, known[k], v.strip())
    if 'base_url' in known and 'base_url' not in cfg:
        sys.exit('не задан адрес внешней системы: --base-url https://…')
    return cfg


def after_create(inst_id, binding_id, t):
    """Проверка ядром и запросом «кто я». Возвращает (код выхода, сведения для журнала)."""
    reqs = [{'method': 'POST', 'path': '/api/adapters/instances/%s/healthcheck' % inst_id}, {'path': '/api/adapters/binding-usage'}]
    who = WHOAMI.get(t['key'])
    if who and binding_id:
        reqs.append({'path': '/proxy/%s%s' % (binding_id, who[0])})
    res = core(reqs)
    (hs, hc), (us, ub) = res[0], res[1]
    addr = None
    for u in (ub.get('items', []) if us == 200 and isinstance(ub, dict) else []):
        if u.get('instance_id') == inst_id:
            addr = u.get('alias_url') or u.get('url')
    print('Адрес для агентов: %s' % (addr or 'не опубликован (привязки нет)'))
    print('Внешняя система: %s' % (upstreams().get(inst_id) or 'адрес ядром не показан'))
    info = {'address': addr}
    rc = 0
    if hs == 200 and isinstance(hc, dict):
        info['health'] = hc.get('status')
        print('Проверка ядром: %s — %s%s' % (hc.get('status'), hc.get('message'), ' (ответ внешней системы: HTTP %s)' % hc['provider_status_code'] if hc.get('provider_status_code') else ''))
        if hc.get('status') == 'unhealthy':
            rc = 3
        elif hc.get('status') != 'healthy':
            print('  для этого типа ядро не умеет проверять связь само — НЕ проверено')
    else:
        print('Проверка ядром не выполнена: HTTP %s %s' % (hs, err_text(hc))); rc = 3
    if who and binding_id:
        ws, wb = res[2]
        ident = wb.get(who[1]) if isinstance(wb, dict) else None
        info['account'] = ident
        print('Проверка запросом: GET %s → HTTP %s%s%s' % (who[0], ws, ', учётная запись во внешней системе: %s' % ident if ident else '',
                                                           '' if who[2] else ' (путь стандартный для этой системы; через Gina на живом инстансе пакетом не проверялся)'))
        if ws != 200:
            rc = 3
    else:
        print('Проверка запросом: для типа %s запрос «кто я» в пакете не задан — учётная запись не названа' % t['key'])
    return rc, info


def cmd_connect(a):
    types = load_types(); t = type_or_exit(types, a.type)
    if connect_supported() is False:
        sys.exit(NO_CONNECT)
    if not one_call(t):
        sys.exit('тип %s мастер не создаёт: его привязке нужны настройки (%s). Настройте подключение в интерфейсе Gina; после этого '
                 'python3 scripts/adapter_setup.py list покажет его.' % (t['key'], ', '.join(t['binding_schema'])))
    cfg = build_config(a, t)
    same = live_instances(t['key'])
    if any(i['name'] == a.name for i in same):
        sys.exit('подключение типа %s с именем «%s» уже есть. Возьми другое имя или проверь существующее: python3 scripts/adapter_setup.py check --name "%s"' % (t['key'], a.name, a.name))
    if same and 'alias' in fields(t) and 'alias' not in cfg:
        sys.exit('уже есть подключение этого типа (%s). У типа один общий короткий адрес; второе подключение без собственного адреса сделает его '
                 'неоднозначным, и агенты перестанут по нему ходить. Задай свой короткий адрес: --alias <строчные латинские буквы, цифры, дефис; 2–32 знака>'
                 % ', '.join('«%s»' % i['name'] for i in same))
    if slots(t) and not a.secret_file:
        sys.exit('типу %s нужен секрет (%s): укажи --secret-file <имя>. Создать пустой файл: python3 scripts/adapter_setup.py secret-file %s <имя>'
                 % (t['key'], ', '.join(slots(t)), t['key']))
    secrets, spath = read_secret_file(a.secret_file, t) if slots(t) else ({}, None)
    up = upstreams(); twin = [i['name'] for i in same if up.get(i['id']) and cfg.get('base_url') and up[i['id']] == str(cfg['base_url']).rstrip('/')]
    if twin:
        print('ВНИМАНИЕ: к этому же адресу (%s) уже есть подключение %s. Второе нужно, только если у него другая учётная запись с другими правами — уточни у оператора, зачем оно.' % (cfg['base_url'], ', '.join('«%s»' % n for n in twin)))
    body = {'type_key': t['key'], 'name': a.name, 'description': a.description or '', 'config': cfg, 'secrets': secrets}
    print('Будет создано подключение:')
    print('  тип:      %s (%s)' % (t['key'], t.get('display_name')))
    print('  имя:      %s' % a.name)
    print('  настройки: %s' % json.dumps(cfg, ensure_ascii=False))
    print('  секрет:   %s' % ('из файла %s: %s (значения не показываются)' % (spath, ', '.join(
        '%s — %s' % (k, 'строка' if isinstance(v, str) else 'поля ' + ', '.join(v)) for k, v in secrets.items())) if secrets else 'не нужен'))
    print('  что произойдёт: секрет уйдёт в хранилище секретов инстанса; появится подключение и адрес, по которому агенты ходят во внешнюю систему.')
    print('  предупреди оператора: ключ проверяется уже после создания. Окажется неверным — подключение придётся убрать, а ключ останется в хранилище (удаляет только владелец инстанса). Пусть сверит ключ до «да».')
    if a.dry_run:
        print('Пробный прогон: ничего не создано.'); return
    if not a.confirmed_by:
        sys.exit('нужно согласие оператора на создание этого подключения: --confirmed-by "<его ответ>"')
    st, d = write('POST', '/api/adapters/connect', {})
    if st == 404:
        sys.exit('ядро этого инстанса не поддерживает создание подключения одним запросом (/api/adapters/connect → 404). Ничего не создано.\n'
                 'Обходных путей нет: в базу инстанса и в под мимо этого вызова мастер не пишет никогда, даже по просьбе оператора.\n'
                 'Подключение заводится в интерфейсе Gina. Памятка для того, кто это сделает: python3 scripts/adapter_setup.py note %s --base-url %s\n'
                 'Файл ключа %s на этой машине остался: он пригодится оператору при ручной настройке; не нужен — пусть оператор его удалит.'
                 % (t['key'], cfg.get('base_url', '<адрес>'), spath or '(не создавался)'))
    if st in (401, 403):
        sys.exit('ядро не принимает вызов изнутри пода без входа владельца (HTTP %s). Ничего не создано. Подключение нужно настроить в интерфейсе Gina.' % st)
    st, d = write('POST', '/api/adapters/connect', body)
    if st != 201 or not isinstance(d, dict) or not d.get('instance_id'):
        sys.exit('Ядро отклонило: HTTP %s %s\nНичего не создано: при отказе ядро само отзывает секрет, который успело сохранить.' % (st, err_text(d)))
    c.confirm('создание подключения «%s» (%s) к %s' % (a.name, t['key'], cfg.get('base_url', '—')), a.confirmed_by)
    print('Подключение создано: id %s, привязка %s' % (d['instance_id'], d.get('binding_id') or 'нет'))
    rc, info = after_create(d['instance_id'], d.get('binding_id'), t)
    s = mine(); s['items'].append({'instance_id': d['instance_id'], 'binding_id': d.get('binding_id'), 'type': t['key'], 'name': a.name,
                                  'alias': cfg.get('alias'), 'base_url': cfg.get('base_url'), 'created': c.now(), **info})
    c.save_state(STATE_FILE, s)
    if rc:
        print('ИТОГ: подключение создано, но проверка НЕ прошла. Агенты уже видят его в списке подключений и получат отказ. Варианты: '
              'исправить причину и повторить проверку (check), либо убрать подключение (remove) и создать заново с верным секретом.')
    else:
        print('ИТОГ: подключение работает.')
    sys.exit(rc)


def cmd_check(a):
    types = load_types(); one = find_instance(a)
    items = [one] if one else [i for i in live_instances() if slots(types.get(i['type'], {})) and one_call(types.get(i['type'], {}))]
    if not items:
        print('подключений к внешним системам нет'); return
    use = usage(); bad = 0
    for i in items:
        print('%s — «%s»' % (i['type'], i['name']))
        b = [u['binding_id'] for u in use if u.get('instance_id') == i['id'] and u.get('state') == 'active']
        rc, _ = after_create(i['id'], b[0] if b else None, types[i['type']])
        bad += 1 if rc else 0
    sys.exit(3 if bad else 0)


def cmd_remove(a):
    if not a.confirmed_by:
        sys.exit('нужно согласие оператора: --confirmed-by "<его ответ>"')
    i = find_instance(a)
    if not i:
        sys.exit('укажи подключение: --id <id> или --name "…"')
    own = [x for x in mine()['items'] if x['instance_id'] == i['id']]
    if not own and not a.foreign:
        sys.exit('подключение «%s» создано не этим мастером. Убирать чужое можно только по прямому слову оператора: добавь --foreign' % i['name'])
    st, d = get('/api/adapters/instances/%s' % i['id'])
    if st != 200 or not isinstance(d, dict):
        sys.exit('подключение не читается: HTTP %s %s' % (st, err_text(d)))
    for b in d.get('bindings', []):
        if b.get('state') == 'archived':
            continue
        st2, d2 = write('DELETE', '/api/adapters/bindings/%s' % b['id'], {'expected_version': b['version']})
        if st2 != 200:
            sys.exit('привязка %s не архивирована: HTTP %s %s. Подключение не тронуто.' % (b['id'], st2, err_text(d2)))
    st3, d3 = write('DELETE', '/api/adapters/instances/%s' % i['id'], {'expected_version': d['version']})
    if st3 != 200:
        sys.exit('подключение не архивировано: HTTP %s %s' % (st3, err_text(d3)))
    c.confirm('архивация подключения «%s» (%s)' % (i['name'], i['type']), a.confirmed_by)
    s = mine(); s['items'] = [x for x in s['items'] if x['instance_id'] != i['id']]
    if own:
        for ref in (d.get('secret_refs') or {}).values():
            s.setdefault('orphan_secrets', []).append({'ref': ref, 'name': i['name'], 'ts': c.now()})
    c.save_state(STATE_FILE, s)
    print('Подключение «%s» переведено в архив: адрес для агентов снят, из списка действующих оно исчезло.' % i['name'])
    refs = ', '.join((d.get('secret_refs') or {}).values())
    if refs:
        print('Ключ остался в хранилище секретов инстанса (%s). Удалить его может только владелец инстанса; мастер этого не делает. '
              'Он записан в журнал и будет назван в итоге установки.' % refs)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('list'); sub.add_parser('readiness')
    p = sub.add_parser('note'); p.add_argument('type'); p.add_argument('--base-url')
    p = sub.add_parser('secret-put'); p.add_argument('type'); p.add_argument('name'); p.add_argument('slot', nargs='?'); p.add_argument('--from-file')
    p = sub.add_parser('types'); p.add_argument('--all', action='store_true')
    sub.add_parser('describe').add_argument('type')
    p = sub.add_parser('secret-file'); p.add_argument('type'); p.add_argument('name')
    p = sub.add_parser('connect'); p.add_argument('type'); p.add_argument('--name', required=True); p.add_argument('--description')
    p.add_argument('--base-url'); p.add_argument('--alias'); p.add_argument('--set', action='append'); p.add_argument('--secret-file')
    p.add_argument('--dry-run', action='store_true'); p.add_argument('--confirmed-by')
    p = sub.add_parser('check'); p.add_argument('--id'); p.add_argument('--name')
    p = sub.add_parser('remove'); p.add_argument('--id'); p.add_argument('--name'); p.add_argument('--foreign', action='store_true'); p.add_argument('--confirmed-by')
    a = ap.parse_args()
    {'list': cmd_list, 'readiness': cmd_readiness, 'note': cmd_note, 'secret-put': cmd_secret_put, 'types': cmd_types, 'describe': cmd_describe, 'secret-file': cmd_secret_file,
     'connect': cmd_connect, 'check': cmd_check, 'remove': cmd_remove}[a.cmd](a)
