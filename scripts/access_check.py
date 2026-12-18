#!/usr/bin/env python3
"""Шаг 1 мастера: проверка доступов. Ничего не меняет, секреты не печатает.

Запуск: python3 scripts/access_check.py [--only gina|gitlab|k8s|optional] [--json]
Код возврата 0 — все обязательные проверки прошли; 1 — есть провал обязательной.
Статусы: OK, FAIL (обязательное не работает), MISS (необязательное не задано), WARN (работает, но есть замечание).
"""
import json, os, stat, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

R = []  # (группа, проверка, статус, пояснение)


def add(group, name, status, note=''):
    R.append({'group': group, 'check': name, 'status': status, 'note': note})


def check_secret_files():
    if not os.path.isdir(c.SECRETS):
        add('секреты', 'каталог ' + c.SECRETS, 'FAIL', 'каталога нет: mkdir -m 700 ' + c.SECRETS)
        return
    mode = stat.S_IMODE(os.stat(c.SECRETS).st_mode)
    add('секреты', 'каталог ' + c.SECRETS, 'OK' if not mode & 0o077 else 'FAIL', 'права %o' % mode)
    for name, (need, keys, what) in c.SECRET_FILES.items():
        path = os.path.join(c.SECRETS, name)
        if not os.path.exists(path):
            add('секреты', name, 'FAIL' if need == 'required' else 'MISS', 'нет файла; нужен для: ' + what)
            continue
        env = c.load_env(name)
        filled = [k for k in keys if env.get(k) and not (k == 'NOTIFY_KIND' and env[k].lower() == 'none')]
        if need == 'required':
            missing = [k for k in keys if not env.get(k)]
            if name == 'gina.env':      # токен API может лежать под прежним именем; без него мастер обходится входом из gina-ui.env
                missing = [k for k in missing if k != 'GINA_API_TOKEN']
            add('секреты', name, 'FAIL' if missing else 'OK', ('не заполнено: ' + ', '.join(missing)) if missing else 'заполнен')
        else:
            if filled:      # незаполненные необязательные доступы названы ниже, в своих группах, — не дублируем
                add('секреты', name, 'OK', 'заполнен')


def check_gitlab():
    e = c.load_env('gitlab.env')
    if not e.get('GITLAB_URL') or not e.get('GITLAB_TOKEN'):
        return
    g = c.GitLab(need_project=False)
    st, u = g.call('GET', '/user')
    if st != 200 or not isinstance(u, dict):
        add('GitLab', 'токен', 'FAIL', 'GET /user → %s; проверь GITLAB_URL и токен (нужна область api)' % st)
        return
    add('GitLab', 'токен', 'OK', 'пользователь ' + str(u.get('username')))
    if not g.project:
        add('GitLab', 'репозиторий методологии', 'FAIL', 'не задан: python3 scripts/wizard_state.py set methodology_project <группа/проект> '
            '(подсказка — строка «источник промптов» выше: какой репозиторий читает инстанс)')
        return
    st, p = g.p('GET', '')
    if st != 200 or not isinstance(p, dict):
        add('GitLab', 'репозиторий методологии ' + g.project, 'FAIL', 'GET проекта → %s; проверь путь репозитория и права токена' % st)
        return
    perm = p.get('permissions') or {}
    level = max((perm.get('project_access') or {}).get('access_level') or 0, (perm.get('group_access') or {}).get('access_level') or 0)
    add('GitLab', 'репозиторий методологии ' + g.project, 'OK' if level >= 30 else 'FAIL',
        'уровень доступа %s (нужно не ниже 30 — Developer: создавать ветки и merge request-ы)' % level)
    add('GitLab', 'рабочая ветка репозитория', 'OK', '%s — мастер её не читает и не меняет' % p.get('default_branch'))
    if g.branch:
        st, b = g.p('GET', '/repository/branches/' + c.urllib.parse.quote(g.branch, safe=''))
        add('GitLab', 'ветка POC ' + g.branch, 'OK' if st == 200 else 'WARN', ('голова ' + b['commit']['short_id']) if st == 200 else 'в журнале записана, но в репозитории её нет')
    else:
        add('GitLab', 'ветка POC', 'MISS', 'будет создана в начале шага 4')


def check_gina():
    env = c.load_env('gina.env')
    if not env.get('GINA_URL'):
        return
    g = c.Gina()
    st, h = g.call('GET', '/api/health', auth=False)
    ok = st == 200 and isinstance(h, dict) and h.get('ok')
    add('Gina', 'API ' + g.base, 'OK' if ok else 'FAIL', 'отвечает, база данных: %s' % h.get('database') if ok else 'health → %s' % (st or h))
    if not ok:
        return
    import gina_session
    try:
        mode = gina_session.auth_config(g.base).get('mode')
    except gina_session.SessionError:
        mode = 'oidc'
    g0 = c.Gina(session=False)          # только токен API, без входа
    has_token, has_ui = bool(c.api_token(env)), gina_session.available()
    if not has_token and not has_ui and mode == 'oidc':
        add('Gina', 'токен API', 'FAIL', 'в gina.env не вписан персональный токен API (GINA_API_TOKEN) и не заполнен gina-ui.env — читать настройки инстанса нечем')
        return
    st, ps = g0.call('GET', '/api/prompt-source')
    if has_token or mode != 'oidc':
        ok0 = st == 200 and isinstance(ps, dict)
        add('Gina', 'токен API', 'OK' if ok0 else 'FAIL',
            ('инстанс вход не проверяет — ключ не нужен' if mode != 'oidc' else 'действует, настройки читает') if ok0 else
            'GET /api/prompt-source → %s%s; токен не действует, истёк либо при выпуске не отмечено чтение «Промпты, исполнители и навыки»'
            % (st, (' (%s)' % ps.get('code')) if isinstance(ps, dict) and ps.get('code') else ''))
    else:
        add('Gina', 'токен API', 'WARN', 'не вписан: мастер обойдётся входом из gina-ui.env, но сторож по расписанию без токена читает только здоровье инстанса')
    # Предпросмотр и переключение ядро разрешает только вошедшему человеку. Проверяем тем же вызовом, что и накат: предпросмотр ветки,
    # которую инстанс читает сейчас (ничего не применяет).
    kind, note = 'none', ''
    if mode != 'oidc':
        kind, note = 'owner', 'инстанс вход не проверяет: предпросмотр и переключение доступны без входа'
    elif has_ui and c.session_allowed():
        try:
            who, res = gina_session.probe(g.base); kind, note = 'owner', 'вход%s работает: %s' % ((' как ' + str(who)) if who else '', res)
        except gina_session.SessionError as e:
            kind, note = 'bad', 'вход из gina-ui.env НЕ годится: %s' % e
    elif has_ui:
        kind, note = 'pending', ('gina-ui.env заполнен, согласие оператора на вход не записано: спроси и выполни gina_session.py allow --confirmed-by "<ответ>" '
                                 '(вход при этом будет проверен)')
    else:
        if any((x.get('preview') or {}).get('ok') for x in (c.load_state('rollout.json', {'items': {}}) or {}).get('items', {}).values()):
            kind, note = 'operator', 'предпросмотры выполняет оператор в интерфейсе (%s) — так идёт накат' % c.UI_ENGINES
        else:
            note = ('gina-ui.env не заполнен: проверять ветки и переключать инстанс мастер не сможет. Скажи оператору сейчас, на шаге 1: либо он вписывает '
                    'логин и пароль и разрешает вход, либо делает предпросмотры и переключение сам в интерфейсе (%s). «Токена владельца» у Gina нет' % c.UI_ENGINES)
    add('Gina', 'вход для предпросмотра и переключения', {'owner': 'OK', 'operator': 'OK', 'pending': 'WARN', 'none': 'WARN', 'bad': 'FAIL'}[kind], note)
    if st != 200 or not isinstance(ps, dict):
        st, ps = g.call('GET', '/api/prompt-source')
        if st != 200 or not isinstance(ps, dict):
            return
    cfg, status = ps.get('config') or {}, ps.get('status') or {}
    add('Gina', 'источник промптов', 'OK', 'инстанс читает репозиторий %s, ветку %s (состояние %s)' % (cfg.get('project'), cfg.get('branch'), status.get('state')))
    s = c.settings()
    if s.get('methodology_project') and (cfg.get('project') or '').strip('/') != s['methodology_project'].strip('/'):
        add('Gina', 'репозиторий инстанса и репозиторий мастера', 'WARN', 'инстанс читает %s, а мастеру задан %s — при переключении инстанс сменит и репозиторий; '
            'убедись у оператора, что это намеренно' % (cfg.get('project'), s['methodology_project']))
    c.save_state('prompt_source.json', {'config': cfg, 'status': {k: status.get(k) for k in ('state', 'sha', 'synced_at', 'error')}, 'owner_access': kind})


def check_k8s():
    if not c.load_env('k8s.env'):
        return
    rc, out, err = c.kubectl(['get', 'pods', '-o', 'json'])
    if rc != 0:
        msg = (err or out).strip()[:200]
        add('k8s', 'чтение подов', 'FAIL', msg + (' — либо у доступа нет прав на это пространство, либо имя пространства неверное: сверь K8S_NAMESPACE с оператором' if 'orbidden' in msg or 'not found' in msg.lower() else ''))
        return
    pods = json.loads(out)['items']
    names = [p['metadata']['name'] for p in pods]
    add('k8s', 'чтение подов', 'OK', 'подов: %d (%s)' % (len(names), ', '.join(names)[:120]))
    for what, args, need in (('чтение логов', ['auth', 'can-i', 'get', 'pods/log'], 'FAIL'),
                             ('exec в поды', ['auth', 'can-i', 'create', 'pods/exec'], 'WARN'),
                             ('события', ['auth', 'can-i', 'list', 'events'], 'MISS')):
        rc, out, _ = c.kubectl(args)
        ok = out.strip() == 'yes'
        add('k8s', what, 'OK' if ok else need, ('есть' if ok else 'НЕТ') + {'exec в поды': '' if ok else ': создавать подключения мастер не может, прокси и счётчик операций не проверяются'}.get(what, ''))
    rc_t, out_t, _ = c.kubectl(['top', 'pods', '--no-headers'])
    add('k8s', 'метрики подов', 'OK' if rc_t == 0 else 'MISS', 'есть' if rc_t == 0 else 'нет: потребление памяти сторож показывать не будет')
    core_pod = any(n.startswith('gina-evd') for n in names)
    add('k8s', 'под ядра Gina (gina-evd)', 'OK' if core_pod else 'FAIL', 'есть' if core_pod else 'в пространстве нет пода gina-evd — это не пространство инстанса Gina; проверь K8S_NAMESPACE')
    env = c.load_env('k8s.env')
    w = c.wizard(); w['settings']['k8s_namespace'] = env.get('K8S_NAMESPACE'); c.save_state(c.WIZARD, w)   # несекретное: чтобы имя было в журнале


def check_optional():
    db = c.load_env('db.env')
    if db.get('PG_DSN'):
        try:
            import psycopg2  # noqa
            conn = psycopg2.connect(db['PG_DSN'], connect_timeout=10)
            cur = conn.cursor(); cur.execute('select current_database(), current_setting(\'transaction_read_only\')')
            d, ro = cur.fetchone(); conn.close()
            add('PostgreSQL', 'подключение', 'OK', 'база %s, только чтение: %s' % (d, ro))
        except ImportError:
            add('PostgreSQL', 'подключение', 'WARN', 'нет модуля psycopg2: pip install psycopg2-binary (в отдельное окружение)')
        except Exception as e:   # текст ошибки не печатаем: в нём может оказаться строка подключения
            add('PostgreSQL', 'подключение', 'WARN', 'не подключается (%s) — проверь PG_DSN в db.env' % type(e).__name__)
    else:
        add('PostgreSQL', 'подключение', 'MISS', 'не задано: сторож возьмёт очередь и дела из логов и API')
    ch = c.load_env('clickhouse.env')
    if ch.get('CH_URL'):
        import base64
        auth = base64.b64encode(('%s:%s' % (ch.get('CH_USER', ''), ch.get('CH_PASSWORD', ''))).encode()).decode()
        st, d = c.http('GET', ch['CH_URL'].rstrip('/') + '/?query=SELECT%201', {'Authorization': 'Basic ' + auth}, timeout=15)
        add('ClickHouse', 'подключение', 'OK' if st == 200 else 'WARN', 'HTTP %s' % st)
    else:
        add('ClickHouse', 'подключение', 'MISS', 'не задано: раздел «токены по делам» сторож пропустит')
    n = c.load_env('notify.env')
    kind = (n.get('NOTIFY_KIND') or 'none').lower()
    if kind == 'telegram':
        st, d = c.http('GET', 'https://api.telegram.org/bot%s/getMe' % n.get('TELEGRAM_BOT_TOKEN', ''), timeout=15)
        ok = st == 200 and isinstance(d, dict) and d.get('ok')
        add('уведомления', 'Telegram', 'OK' if ok and n.get('TELEGRAM_CHAT_ID') else 'WARN',
            ('бот @%s' % d['result'].get('username')) if ok else 'getMe → %s' % st)
    elif kind == 'mattermost':
        t_ = (c.load_state('watcher.json', {}) or {}).get('notify_test')
        add('уведомления', 'Mattermost webhook', 'WARN' if not n.get('MATTERMOST_WEBHOOK_URL') or (t_ and not t_.get('ok')) else 'OK', notify_note())
    else:
        add('уведомления', 'канал', 'MISS', 'не задан: тревоги будут только в файлах и в сессии агента')
    j = c.load_env('jira.env'); key = c.settings().get('tracker_project')
    if j.get('JIRA_URL') and j.get('JIRA_TOKEN'):
        path = '/rest/api/2/project/' + key if key else '/rest/api/2/myself'
        st, d = c.http('GET', j['JIRA_URL'].rstrip('/') + path, {'Authorization': 'Bearer ' + j.get('JIRA_TOKEN', '')}, timeout=20)
        add('Jira', 'прямой доступ' + (' к проекту ' + key if key else ''), 'OK' if st == 200 else 'WARN', 'HTTP %s' % st)
    else:
        add('Jira', 'прямой доступ', 'MISS', 'не задано: агентам Gina не нужно (они ходят через прокси), мастеру — только для удобства')
    u = c.load_env('ui.env')
    add('интерфейс', 'тестовая учётная запись', 'OK' if u.get('UI_USER') and u.get('UI_PASSWORD') else 'MISS',
        'задана' if u.get('UI_USER') and u.get('UI_PASSWORD') else 'не задана: обход интерфейса продукта на шаге 3 дойдёт только до страницы входа')


def notify_note():
    t = (c.load_state('watcher.json', {}) or {}).get('notify_test')
    if not t:
        return 'адрес задан; доставка не проверялась — проверяется тестовым сообщением на шаге 5'
    return 'тестовое сообщение %s: %s' % (str(t.get('ts'))[:16], 'доставлено' if t.get('ok') else 'НЕ доставлено (%s)' % t.get('detail'))


def main():
    groups = {'secrets': check_secret_files, 'gina': check_gina, 'gitlab': check_gitlab, 'k8s': check_k8s, 'optional': check_optional}
    only = sys.argv[sys.argv.index('--only') + 1] if '--only' in sys.argv else None
    if only and only not in groups:
        sys.exit('--only: одно из %s' % ', '.join(groups))
    for name, f in groups.items():
        if only and name != only:
            continue
        try:
            f()
        except SystemExit as e:
            add('секреты', name, 'FAIL', str(e))
        except Exception as e:
            add('сбой проверки', name, 'FAIL', type(e).__name__)
    if not only:
        c.save_state('access_check.json', R)
    if '--json' in sys.argv:
        print(json.dumps(R, ensure_ascii=False, indent=1))
    else:
        for r in R:
            print('%-5s %-12s %-46s %s' % (r['status'], r['group'], r['check'][:60], r['note']))
    sys.exit(1 if any(r['status'] == 'FAIL' for r in R) else 0)


if __name__ == '__main__':
    main()
