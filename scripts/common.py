"""Общие функции мастера установки: секреты из файлов, журнал, HTTP, kubectl.

Секреты лежат в каталоге GINA_POC_SECRETS_DIR (по умолчанию ~/.gina-poc, права 0700), каждый файл 0600,
формат KEY=VALUE. Значения секретов никогда не печатаются и не передаются в аргументах командной строки.
"""
import json, os, stat, subprocess, sys, urllib.error, urllib.parse, urllib.request

PACK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRETS = os.environ.get('GINA_POC_SECRETS_DIR', os.path.expanduser('~/.gina-poc'))
STATE = os.path.join(PACK, 'state')

# имя файла -> (обязательность, ключи, для чего)
SECRET_FILES = {
    'gitlab.env': ('required', ['GITLAB_URL', 'GITLAB_TOKEN'],
                   'репозиторий методологии: создание ветки, коммиты, merge request-ы'),
    'gina.env': ('required', ['GINA_URL', 'GINA_API_TOKEN'],
                 'API инстанса Gina. Персональный токен API оператор выпускает сам в интерфейсе: им мастер и сторож читают настройки и каталог, '
                 'следят за его состоянием. Проверять ветку и переключать инстанс этим токеном нельзя — для этого нужен вход (gina-ui.env)'),
    'gina-ui.env': ('optional', ['GINA_UI_USER', 'GINA_UI_PASSWORD'],
                    'вход в интерфейс Gina под учётной записью оператора: только так ядро разрешает предпросмотр ветки и переключение инстанса. '
                    'Без него эти действия оператор выполняет сам в интерфейсе'),
    'k8s.env': ('required', ['KUBECONFIG_PATH', 'K8S_NAMESPACE'],
                'поды и логи инстанса: сторож и проверки'),
    'db.env': ('optional', ['PG_DSN'], 'PostgreSQL инстанса на чтение: очередь, дела (можно заменить доступом через k8s)'),
    'notify.env': ('optional', ['NOTIFY_KIND', 'TELEGRAM_BOT_TOKEN', 'TELEGRAM_CHAT_ID', 'MATTERMOST_WEBHOOK_URL'],
                   'куда сторож шлёт тревоги: telegram | mattermost | none'),
    'jira.env': ('optional', ['JIRA_URL', 'JIRA_TOKEN'], 'чтение задач Jira напрямую из сессии агента (агентам Gina не нужно: они ходят через прокси)'),
    'ui.env': ('optional', ['UI_USER', 'UI_PASSWORD'], 'тестовые учётные записи продукта: обход интерфейса на шаге 3 и вход автотестов (другие роли — E2E_<РОЛЬ>_LOGIN и E2E_<РОЛЬ>_PASSWORD)'),
}


def load_env(name, must=False):
    """Читает KEY=VALUE из файла секретов. Возвращает {} если файла нет (или падает при must=True)."""
    path = os.path.join(SECRETS, name)
    if not os.path.exists(path):
        if must:
            sys.exit('нет файла секретов %s — вернись к шагу 1 мастера' % path)
        return {}
    mode = stat.S_IMODE(os.stat(path).st_mode)
    if mode & 0o077:
        sys.exit('файл %s доступен другим пользователям (права %o) — выполни chmod 600' % (path, mode))
    env = {}
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def http(method, url, headers=None, body=None, timeout=60, as_text=False):
    """Возвращает (status, данные): JSON, если разобрался, иначе текст (as_text=True — всегда текст).
    Сетевую ошибку отдаёт как (0, текст)."""
    data = None
    headers = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        headers.setdefault('Content-Type', 'application/json')
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw, status = r.read(), r.status
    except urllib.error.HTTPError as e:
        raw, status = e.read(), e.code
    except Exception as e:  # сеть, DNS, TLS
        return 0, '%s: %s' % (type(e).__name__, e)
    text = raw.decode('utf-8', 'replace')
    if as_text:
        return status, text
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


class GitLab:
    """Репозиторий методологии. Адрес и токен — из gitlab.env; проект и ветки — из настроек журнала мастера."""
    def __init__(self, need_project=True):
        e = load_env('gitlab.env', must=True)
        if not e.get('GITLAB_URL') or not e.get('GITLAB_TOKEN'):
            sys.exit('в gitlab.env не заполнены GITLAB_URL и GITLAB_TOKEN — вернись к шагу 1 мастера')
        self.url = e['GITLAB_URL'].rstrip('/')
        self.base = self.url + '/api/v4'
        self._token = e['GITLAB_TOKEN']
        self.h = {'PRIVATE-TOKEN': self._token}
        s = settings()
        self.project = (s.get('methodology_project') or '').strip('/')
        if need_project and not self.project:
            sys.exit('не задан репозиторий методологии: python3 scripts/wizard_state.py set methodology_project <группа/проект>')
        self.default_branch = s.get('default_branch') or ''
        self.branch = s.get('poc_branch') or ''          # ветка POC: в неё идут все merge request-ы мастера
        self.pid = urllib.parse.quote(self.project, safe='')

    def call(self, method, path, body=None):
        st, d = http(method, self.base + path, self.h, body)
        if not st and method != 'GET':          # связь оборвалась на записи: неизвестно, выполнена ли она, — «сделано» говорить нельзя
            sys.exit('GitLab не ответил (%s): выполнено ли действие, не известно. Повтори команду — она сверится с тем, что в GitLab на самом деле.' % d)
        return st, d

    def p(self, method, path, body=None):
        return self.call(method, '/projects/%s%s' % (self.pid, path), body)

    def raw(self, file_path, ref=None):
        """Содержимое файла как текст; None, если файла нет. Любой другой сбой — исключение, а не «файла нет»."""
        st, d = http('GET', self.base + '/projects/%s/repository/files/%s/raw?ref=%s' % (
            self.pid, urllib.parse.quote(file_path, safe=''), urllib.parse.quote(ref or self.branch, safe='')), self.h, as_text=True)
        if st == 200:
            return d
        if st == 404:
            return None
        raise RuntimeError('GitLab не отдал %s@%s: HTTP %s' % (file_path, ref or self.branch, st or d))

    def git_env(self):
        """Окружение для git: токен передаётся заголовком через переменные окружения, не через аргументы."""
        import base64
        env = dict(os.environ)
        env.update({'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'http.extraHeader',
                    'GIT_CONFIG_VALUE_0': 'Authorization: Basic ' + base64.b64encode(('oauth2:' + self._token).encode()).decode(),
                    'GIT_TERMINAL_PROMPT': '0'})
        return env


def api_token(env=None):
    """Персональный токен API из gina.env. Прежнее имя ключа (GINA_OWNER_TOKEN) тоже читается."""
    e = env if env is not None else load_env('gina.env')
    return (e.get('GINA_API_TOKEN') or e.get('GINA_OWNER_TOKEN') or '').strip()


def session_allowed():
    """Разрешил ли оператор мастеру входить в Gina под его учётной записью (gina_session.py allow)."""
    return bool((load_state('session.json', {}) or {}).get('allowed'))


def needs_person(status, body):
    """True, если ядро отказало потому, что вызов разрешён только человеку, вошедшему в интерфейс:
    персональному токену он закрыт (403 personal_token_scope_required) либо ключа нет или он не принят (401)."""
    text = (json.dumps(body, ensure_ascii=False) if isinstance(body, (dict, list)) else str(body)).lower()
    return status == 401 or (status == 403 and ('personal_token' in text or 'personal token' in text or 'scope' in text))


class Gina:
    """API инстанса. Обычные вызовы идут с персональным токеном API. Вызов, который ядро разрешает только вошедшему человеку
    (предпросмотр ветки, переключение источника), повторяется из сессии оператора — если он это разрешил и заполнил gina-ui.env.
    session=False — никогда не входить (сторож по расписанию)."""
    def __init__(self, session=True):
        e = load_env('gina.env', must=True)
        self.base = e['GINA_URL'].rstrip('/')
        tok = api_token(e)
        self.h = {'Authorization': 'Bearer ' + tok} if tok else {}
        self.session = session
        self.session_error = ''     # почему войти не удалось (для показа оператору)
        self.via_session = False    # последний вызов выполнен из сессии оператора

    def call(self, method, path, body=None, auth=True, timeout=120):
        self.via_session = False
        st, d = http(method, self.base + path, self.h if auth else None, body, timeout)
        if not (auth and self.session and needs_person(st, d)):
            return st, d
        if not session_allowed():
            self.session_error = 'вход под учётной записью оператора не разрешён'
            return st, d
        import gina_session
        try:
            b = gina_session.bearer(self.base)
        except gina_session.SessionError as e:
            self.session_error = str(e)
            return st, d
        self.via_session = True
        return http(method, self.base + path, {'Authorization': 'Bearer ' + b} if b else None, body, timeout)


def kubectl(args, timeout=60, stdin=None):
    """Запускает kubectl с kubeconfig и namespace из k8s.env. Возвращает (код, stdout, stderr)."""
    e = load_env('k8s.env', must=True)
    cmd = ['kubectl', '--kubeconfig', os.path.expanduser(e['KUBECONFIG_PATH']), '-n', e['K8S_NAMESPACE']] + list(args)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=stdin)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired:
        return 124, '', 'timeout %ss' % timeout
    except FileNotFoundError:
        return 127, '', 'kubectl не установлен'


WIZARD = 'wizard.json'
STEPS = {'1': 'доступы', '2': 'подключения', '3': 'проект', '4': 'методология', '5': 'сторож инстанса', '6': 'итоговая проверка', '7': 'итог и FAQ', '8': 'запуск сторожа'}


def now():
    import time
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())


def pack_version():
    """Версия пакета из файла VERSION ('' — пакет старше отметок версий)."""
    p = os.path.join(PACK, 'VERSION')
    return open(p, encoding='utf-8').read().strip() if os.path.exists(p) else ''


def wizard():
    v = pack_version()
    return load_state(WIZARD, {'version': 1, 'started': now(), 'completed': False, 'position': '', 'steps': {}, 'settings': {},
                               'decisions': [], 'confirmations': [], 'pack_version': v, 'pack_version_started': v})


def settings():
    return wizard().get('settings') or {}


def old_rollout(items):
    """Элементы наката, сделанного версией пакета до 2026.12.22: они назывались номерами 01…17."""
    return sorted(k for k in items if k[:2].isdigit())


def rollout():
    """Состав наката: ROLLOUT.json из поставки и элементы самого проекта — methodology/project/rollout.json (его обновление пакета не трогает)."""
    m = json.load(open(os.path.join(PACK, 'methodology', 'ROLLOUT.json'), encoding='utf-8'))
    own = os.path.join(PACK, 'methodology', 'project', 'rollout.json')
    if os.path.exists(own):
        m['items'] += json.load(open(own, encoding='utf-8'))['items']
    return m


def feature(name):
    """Включён ли признак (gitlab, jira, code_conventions, product_ui, autotest_repo). Не задан — выключен."""
    return bool(((settings().get('features') or {}).get(name) or {}).get('on'))


def proxy_fetch(paths, timeout=120):
    """Читает адреса изнутри пространства инстанса, через прокси Gina — так же, как ходят агенты.
    paths — пути вида '/gitlab/api/v4/...', '/jira/rest/...', '/api/...'. Возвращает {путь: (статус, данные)}.
    Нужно право exec в под gina-evd. Только GET."""
    script = (r'const L="http://localhost:8080";let s="";process.stdin.on("data",d=>s+=d).on("end",async()=>{const out={};'
              r'for(const p of JSON.parse(s)){try{const r=await fetch(L+p);const t=await r.text();let b;try{b=JSON.parse(t)}catch{b=t.slice(0,200000)};'
              r'out[p]={s:r.status,b:b,h:{total:r.headers.get("x-total"),next:r.headers.get("x-next-page")}}}catch(e){out[p]={s:0,b:String(e.message)}}}'
              r'process.stdout.write(JSON.stringify(out))})')
    rc, out, err = kubectl(['exec', '-i', 'deploy/gina-evd', '--', 'node', '-e', script], timeout=timeout, stdin=json.dumps(list(paths)))
    if rc != 0:
        raise RuntimeError('чтение через прокси Gina не удалось: %s' % kubectl_error(err or out))
    data = json.loads(out)
    return {p: (v.get('s'), v.get('b'), v.get('h') or {}) for p, v in data.items()}


def core_call(requests, timeout=120):
    """Запросы к ядру Gina изнутри его пода (kubectl exec), по внутреннему адресу — так же, как к ядру обращаются
    агенты анклава. requests — список {'method', 'path', 'body'?}; возвращает список (статус, данные) в том же порядке.
    Весь список, включая тела с секретами, уходит в под через стандартный ввод: в аргументах командной строки и
    в журналах kubectl секретов нет. Нужно право exec в под gina-evd."""
    script = (r'const L="http://localhost:8080";let s="";process.stdin.on("data",d=>s+=d).on("end",async()=>{const out=[];'
              r'for(const q of JSON.parse(s)){try{const h=Object.assign({},q.headers||{});if(q.body!==undefined)h["content-type"]="application/json";'
              r'const r=await fetch(L+q.path,{method:q.method||"GET",headers:h,body:q.body!==undefined?JSON.stringify(q.body):undefined});'
              r'const t=await r.text();let b;try{b=JSON.parse(t)}catch{b=t.slice(0,200000)};out.push({s:r.status,b:b})}'
              r'catch(e){out.push({s:0,b:String(e.message)})}}process.stdout.write(JSON.stringify(out))})')
    rc, out, err = kubectl(['exec', '-i', 'deploy/gina-evd', '--', 'node', '-e', script], timeout=timeout, stdin=json.dumps(list(requests)))
    if rc != 0:
        raise RuntimeError('обращение к ядру Gina через kubectl не удалось: %s' % kubectl_error(err or out))
    return [(v.get('s'), v.get('b')) for v in json.loads(out)]


def kubectl_error(text):
    """Причина отказа kubectl одной короткой фразой, без обрыва посреди слова."""
    text = ' '.join(str(text).split())
    if 'orbidden' in text and 'exec' in text:
        return 'у доступа к Kubernetes нет права exec в под ядра'
    if 'orbidden' in text:
        return 'доступ к Kubernetes запрещён для этого действия'
    return (text[:200].rsplit(' ', 1)[0] + '…') if len(text) > 200 else (text or 'kubectl не ответил')


def core_get(path, timeout=120):
    """Чтение у ядра Gina: изнутри его пода (kubectl exec), а если так нельзя — через внешний API токеном из gina.env.
    Возвращает (статус, данные, каким путём прочитано)."""
    try:
        st, d = core_call([{'path': path}], timeout=timeout)[0]
        return st, d, 'изнутри пространства инстанса'
    except Exception as e:
        why = str(e).split(': ', 1)[-1]
    try:
        st, d = Gina().call('GET', path, timeout=timeout)
    except SystemExit:
        return 0, 'нет ни права exec в под ядра, ни файла gina.env', 'не прочитано'
    return st, d, 'через внешний API, токеном из gina.env (изнутри пода прочитать нельзя: %s)' % why


UI_ENGINES = '/ui/engines'      # Настройки → «Движки»: блок источника промптов с кнопками «Проверить без применения» и «Сохранить»

OWNER_ONLY_HELP = (
    'ЭТО ДЕЙСТВИЕ ЯДРО РАЗРЕШАЕТ ТОЛЬКО ЧЕЛОВЕКУ, ВОШЕДШЕМУ В ИНТЕРФЕЙС GINA (предпросмотр ветки, переключение источника промптов).\n'
    'Персональному токену API оно закрыто при любых отмеченных правах. Отдельного «токена владельца» у Gina нет: выпустить его нельзя, '
    'просить у администратора нечего. Это не ошибка в текстах методологии — файлы править не нужно.\n'
    'Два пути, выбирает оператор:\n'
    '  (1) мастер входит под его учётной записью: оператор сам вписывает логин и пароль в ~/.gina-poc/gina-ui.env (права 600), '
    'ты спрашиваешь согласие и выполняешь  python3 scripts/gina_session.py allow --confirmed-by "<ответ>"  — дальше скрипты входят сами;\n'
    '  (2) оператор делает это сам в интерфейсе: Настройки → «Движки» (%s). Что вписать и что нажать, подскажет команда, '
    'на которой остановились.' % UI_ENGINES)


def owner_refusal(gi, status, body):
    """Текст для оператора, если вызов отклонён как «только для вошедшего человека»; '' — отказ был не об этом."""
    if not needs_person(status, body):
        return ''
    why = (' Вход из gina-ui.env не удался: %s.' % gi.session_error) if gi.session_error and session_allowed() else ''
    return OWNER_ONLY_HELP + why


def personal_token_refusal(status, body):
    """Прежнее имя проверки; оставлено для совместимости."""
    return needs_person(status, body)


def kubectl_prefix():
    """Начало команды kubectl с путём kubeconfig и пространством инстанса — для команд, которые агент набирает сам."""
    e = load_env('k8s.env', must=True)
    return 'kubectl --kubeconfig %s -n %s' % (os.path.expanduser(e['KUBECONFIG_PATH']), e['K8S_NAMESPACE'])


def confirm(action, text):
    """Записать в журнал дословное согласие оператора на конкретное действие."""
    w = wizard(); w['confirmations'].append({'ts': now(), 'action': action, 'text': text}); save_state(WIZARD, w)


def note_decision(step, text):
    """Записать в журнал решение или обстоятельство, которое оператор должен увидеть в итоге."""
    w = wizard(); w['decisions'].append({'ts': now(), 'step': str(step), 'text': text}); save_state(WIZARD, w)


def save_state(name, data):
    os.makedirs(STATE, exist_ok=True)
    path = os.path.join(STATE, name)
    json.dump(data, open(path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return path


def load_state(name, default=None):
    path = os.path.join(STATE, name)
    return json.load(open(path, encoding='utf-8')) if os.path.exists(path) else default
