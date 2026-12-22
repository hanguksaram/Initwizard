#!/usr/bin/env python3
"""Шаг 3а мастера, ветка «автотестов у проекта нет»: новый репозиторий автотестов из заготовки boilerplate/autotests.

  python3 scripts/autotest_repo.py render --stand <адрес интерфейса> --landing <регулярное выражение адреса после входа> [--image …] [--tags …]
                                              — рабочая копия заготовки в state/autotests-repo/; роли и поля входа впиши в её e2e.toml
  python3 scripts/autotest_repo.py init <группа/имя> --confirmed-by "<ответ оператора>"
                                              — создать проект в GitLab, завести переменные с учётными записями, положить первый коммит.
                                                Обрыв не страшен: повтор продолжит с того места, где остановились
  python3 scripts/autotest_repo.py check      — запустить быстрый набор так же, как это будут делать агенты, и сказать, чем кончилось и что чинить
  python3 scripts/autotest_repo.py push "<что исправлено>"   — отправить правки рабочей копии, пока репозиторий не передан агентам
  python3 scripts/autotest_repo.py status     — что уже сделано

Всё делается через прокси Gina, под учётной записью агентов: так сразу видно, хватит ли прав им самим. Нет права exec в под ядра —
токеном мастера из gitlab.env; тогда роль Maintainer учётной записи агентов выдаёт человек.
Логины и пароли берутся из ~/.gina-poc/ui.env и становятся переменными CI: UI_USER и UI_PASSWORD — роль user,
остальные роли — строки E2E_<РОЛЬ>_LOGIN и E2E_<РОЛЬ>_PASSWORD. Значения не печатаются.
"""
import argparse, os, re, sys, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

SOURCE, COPY = os.path.join(c.PACK, 'boilerplate', 'autotests'), os.path.join(c.STATE, 'autotests-repo')
STATE = 'autotests.json'
BRANCH, FIRST = 'main', 'Каркас автотестов'
SKIP = re.compile(r'(^|/)(\.venv|__pycache__|\.pytest_cache|\.ruff_cache|\.auth|test-results|allure-results|allure-report)/|\.pyc$|(^|/)\.env$')
POLL = float(os.environ.get('GINA_POC_POLL_SECONDS', '10'))
q = lambda s: urllib.parse.quote(str(s), safe='')


def state():
    return c.load_state(STATE, {}) or {}


def put(**kw):
    s = state(); s.update(kw, ts=c.now()); c.save_state(STATE, s); return s


class Api:
    """GitLab под учётной записью агентов (прокси Gina), а без права exec — токеном мастера."""
    def __init__(self):
        self.direct = None
        try:
            st, u = c.core_call([{'path': '/gitlab/api/v4/user'}])[0]
        except RuntimeError as e:
            self.direct = c.GitLab(need_project=False); st, u = self.direct.call('GET', '/user'); self.why = str(e)
        if st != 200:
            sys.exit('GitLab не отвечает: HTTP %s. Подключение к GitLab — шаг 2, раздел 2.4.' % st)
        self.login = u.get('username')
        if self.direct:
            print('ВНИМАНИЕ: работаю токеном мастера (%s), а не учётной записью агентов: %s. Дай ей роль Maintainer в этом репозитории.' % (self.login, self.why))

    def __call__(self, method, path, body=None):
        if self.direct:
            return self.direct.call(method, path, body)
        q_ = {'method': method, 'path': '/gitlab/api/v4' + path}
        if body is not None: q_['body'] = body
        try:
            return c.core_call([q_], timeout=180)[0]
        except RuntimeError as e:
            sys.exit('связь с инстансом оборвалась (%s). Повтори эту же команду: она сверится с репозиторием и продолжит.' % e)

    def text(self, path):
        """Файл или журнал как текст ('' — не прочитался)."""
        if self.direct:
            st, d = c.http('GET', self.direct.base + path, self.direct.h, as_text=True)
        else:
            st, d = self('GET', path)
        return d if st == 200 and isinstance(d, str) else ''


def local_files():
    out = {}
    for d, _, fs in os.walk(COPY):
        for f in fs:
            full = os.path.join(d, f); rel = os.path.relpath(full, COPY)
            if not SKIP.search(rel):
                out[rel] = open(full, encoding='utf-8').read()
    return out


def cmd_render(a):
    if os.path.exists(COPY) and not a.force:
        sys.exit('рабочая копия уже есть: %s. Правь её файлы; начать заново — render --force (правки пропадут).' % COPY)
    ci = (c.load_state(os.path.join('project', 'facts.json')) or {}).get('ci') or {}
    tags = a.tags if a.tags is not None else ', '.join(sorted({t for r in ci.get('data') or [] for t in r.get('runner_tags') or [] if '$' not in t})[:1])
    seen = sorted({i for r in ci.get('data') or [] for i in r.get('images') or []})
    values = {'PROJECT_NAME': c.settings().get('project_name') or 'проекта', 'STAND_URL': a.stand.rstrip('/'), 'LANDING': a.landing.replace('\\', '\\\\'),
              'IMAGE': a.image, 'RUNNER_TAGS': tags}
    import shutil
    shutil.rmtree(COPY, ignore_errors=True)
    shutil.copytree(SOURCE, COPY, ignore=shutil.ignore_patterns('__pycache__', '.venv', 'test-results', 'allure-results', '.auth'))
    for rel, text in local_files().items():
        if not tags: text = text.replace('  tags: [{{RUNNER_TAGS}}]\n', '')
        for k, v in values.items(): text = text.replace('{{%s}}' % k, v)
        open(os.path.join(COPY, rel), 'w', encoding='utf-8').write(text)
    print('Рабочая копия: %s' % COPY)
    print('  образ джоб: %s%s' % (a.image, (' (в CI проекта образы берут так: %s — если у них общий адрес реестра, возьми образ оттуда же: --image)' % ', '.join(seen[:3])) if seen else ''))
    print('  теги раннера: %s' % (tags or 'без тегов'))
    print('Дальше открой %s/e2e.toml: роли, поля формы входа (раздел [login]) — по тому, что увидел на странице входа.' % COPY)


def accounts():
    """{имя переменной: значение} из ui.env."""
    e = c.load_env('ui.env')
    out = {k: v for k, v in e.items() if re.match(r'^E2E_[A-Z0-9_]+_(LOGIN|PASSWORD)$', k) and v}
    if e.get('UI_USER') and e.get('UI_PASSWORD'):
        out.setdefault('E2E_USER_LOGIN', e['UI_USER']); out.setdefault('E2E_USER_PASSWORD', e['UI_PASSWORD'])
    return out


def wanted_variables():
    """Переменные, которых ждёт e2e.toml: по две на роль. Входа в приложении нет — ни одной."""
    text = open(os.path.join(COPY, 'e2e.toml'), encoding='utf-8').read()
    section = lambda n: (re.search(r'^\[%s\][^\n]*\n(.*?)(?=^\[|\Z)' % n, text, re.M | re.S) or [None, ''])[1]
    if not re.search(r'^\[login\]', text, re.M):
        return []
    roles = re.findall(r'^([a-z][a-z0-9_]*)\s*=', section('roles'), re.M)
    return ['E2E_%s_%s' % (r.upper(), x) for r in roles for x in ('LOGIN', 'PASSWORD')]


def set_variables(api, pid):
    have, want = accounts(), wanted_variables()
    lost = [k for k in want if not have.get(k)]
    if lost:
        sys.exit('в ~/.gina-poc/ui.env нет %s — оператор вписывает их сам (роль user — это UI_USER и UI_PASSWORD), затем повтори команду; лишнюю роль убери из e2e.toml' % ', '.join(lost))
    for k in want:
        body = {'key': k, 'value': have[k], 'masked': k.endswith('_PASSWORD'), 'protected': False, 'raw': True}
        st, _ = api('PUT', '/projects/%s/variables/%s' % (pid, k), body)
        if st == 404: st, _ = api('POST', '/projects/%s/variables' % pid, body)
        if st == 400:
            sys.exit('GitLab не согласился скрыть значение %s в журналах: скрываются только значения от 8 знаков, без пробелов и редких символов. '
                     'Попроси оператора сменить пароль этой учётной записи; открытым пароль не заводи.' % k)
        if st not in (200, 201):
            sys.exit('переменная %s не записалась: HTTP %s. Нужна роль Maintainer в репозитории у учётной записи %s.' % (k, st, api.login))
    print('Переменные CI: %s' % (', '.join(want) or 'не нужны: входа в приложении нет'))


def ask_admin(path, login):
    return ('Попроси того, кто управляет группой: «Создайте пустой проект %s (без README) и дайте учётной записи %s роль Maintainer в нём». '
            'Когда готово — повтори эту же команду.' % (path, login))


def cmd_init(a):
    path = a.path.strip('/')
    if not (a.confirmed_by or '').strip():
        sys.exit('нужен дословный ответ оператора: --confirmed-by "…"')
    if not os.path.isdir(COPY):
        sys.exit('сначала: python3 scripts/autotest_repo.py render …')
    files = local_files()
    empty = sorted({f for f, t in files.items() if re.search(r'\{\{[A-Z_]+\}\}', t)})
    if empty:
        sys.exit('остались незаполненные места {{…}}: %s' % ', '.join(empty))
    api = Api(); group, _, name = path.rpartition('/')
    st, p = api('GET', '/projects/' + q(path))
    if st == 404:
        gs, g = api('GET', '/groups/' + q(group))
        st, p = api('POST', '/projects', {'name': name, 'path': name, 'namespace_id': g['id'], 'visibility': 'private', 'default_branch': BRANCH,
                                          'description': 'Автотесты приложения: проходят запущенный продукт, как человек'}) if gs == 200 else (gs, g)
        if st != 201:
            sys.exit('Создать проект %s не получилось (HTTP %s). %s' % (path, st, ask_admin(path, api.login)))
        print('Проект создан: %s' % path)
    elif st != 200:
        sys.exit('проект %s не читается: HTTP %s. %s' % (path, st, ask_admin(path, api.login)))
    pid = p['id']; ref = p.get('default_branch') or BRANCH
    there = []
    if not p.get('empty_repo', True):
        st, t = api('GET', '/projects/%s/repository/tree?per_page=100&ref=%s' % (pid, q(ref)))
        if st != 200: sys.exit('список файлов проекта %s не читается: HTTP %s' % (path, st))
        there = [x['path'] for x in t]
    ours = 'e2e.toml' in there
    if there and not ours and there != ['README.md']:     # README GitLab кладёт сам, если человек не снял галочку
        sys.exit('в проекте %s уже есть свои файлы. Это существующий репозиторий: иди по ветке «автотесты есть» (wizard/3a-autotests.md) либо назови другое имя.' % path)
    if state().get('path') != path:
        c.confirm('создать репозиторий автотестов %s, завести в нём переменные с тестовыми учётными записями и положить заготовку' % path, a.confirmed_by)
        c.save_state(STATE, {})
    put(path=path, id=pid, branch=ref)
    set_variables(api, pid)
    if ours:
        print('Заготовка в репозитории уже есть; правки рабочей копии отправляет push.')
        if not state().get('head'):       # ответ на первый коммит потерялся
            st, b = api('GET', '/projects/%s/repository/branches/%s' % (pid, q(ref)))
            if st == 200 and b['commit'].get('title') == FIRST: put(head=b['commit']['id'])
    else:
        # [skip ci]: первый запуск делает check — тем же способом, что потом агенты
        actions = [{'action': 'update' if f in there else 'create', 'file_path': f, 'content': t, 'execute_filemode': f.endswith('.sh')} for f, t in sorted(files.items())]
        st, r = api('POST', '/projects/%s/repository/commits' % pid, {'branch': ref, 'commit_message': FIRST + '\n\n[skip ci]', 'actions': actions})
        if st != 201:
            sys.exit('первый коммит не прошёл: HTTP %s %s' % (st, str(r)[:200]))
        put(head=r['id'])
        print('Первый коммит: %s, файлов %d' % (r['id'][:8], len(files)))
    w = c.wizard(); w['settings']['autotest_repos'] = path
    mine, want, old = 'тестовые учётные записи — переменные CI репозитория автотестов ', wanted_variables(), w['settings'].get('ui_access') or ''
    own = bool(want) and (not old or old.startswith(mine))       # ответ оператора не перезаписываем
    if own:
        w['settings']['ui_access'] = mine + '%s: %s; значение читай через API хостинга в момент входа, никуда не выписывай' % (path, ', '.join(want))
    c.save_state(c.WIZARD, w)
    print('Записано в журнал: autotest_repos%s. Дальше: python3 scripts/autotest_repo.py check' % (', ui_access (как агентам войти в продукт)' if own else ''))


def cmd_push(a):
    s = state(); api = Api()
    if not s.get('id'): sys.exit('репозиторий ещё не создан: init')
    st, b = api('GET', '/projects/%s/repository/branches/%s' % (s['id'], q(s['branch'])))
    if st != 200: sys.exit('ветка %s не читается: HTTP %s' % (s['branch'], st))
    raw = lambda f: '/projects/%s/repository/files/%s/raw?ref=%s' % (s['id'], q(f), q(s['branch']))
    files, there, page = local_files(), [], 1
    while True:
        st, t = api('GET', '/projects/%s/repository/tree?recursive=true&per_page=100&page=%d&ref=%s' % (s['id'], page, q(s['branch'])))
        if st != 200: sys.exit('список файлов не читается: HTTP %s' % st)
        there += [x['path'] for x in t if x['type'] == 'blob']; page += 1
        if len(t) < 100: break
    same = lambda f, t: api.text(raw(f)) == t
    actions = [{'action': 'update' if f in there else 'create', 'file_path': f, 'content': t} for f, t in sorted(files.items()) if f not in there or (f != 'uv.lock' and not same(f, t))]
    actions += [{'action': 'delete', 'file_path': f} for f in there if f not in files]
    if not actions:
        if b['commit']['id'] != s.get('head'): put(head=b['commit']['id'], run=None)       # коммит прошёл, а ответ потерялся
        print('отправлять нечего: рабочая копия совпадает с репозиторием'); return
    if s.get('head') and b['commit']['id'] != s['head']:
        sys.exit('в репозитории есть чужие коммиты: дальше его меняют агенты, через свои изменения. Правку опиши им просьбой.')
    st, r = api('POST', '/projects/%s/repository/commits' % s['id'], {'branch': s['branch'], 'commit_message': a.what + '\n\n[skip ci]', 'actions': actions})
    if st != 201: sys.exit('коммит не прошёл: HTTP %s %s' % (st, str(r)[:200]))
    put(head=r['id'], run=None)       # прежний прогон был на прежнем коммите: check начнёт новый
    print('Отправлено: %s (%s)' % (r['id'][:8], ', '.join(x['file_path'] for x in actions)))


# Что в журнале джобы → причина и к кому с ней идти. Первое совпадение.
CAUSES = [
    (r'СТЕНД НЕДОСТУПЕН[^\n]*CERTIFICATE_VERIFY_FAILED', 'раннер не знает сертификат стенда', 'поставь ignore_https_errors = true в разделе [browser] файла e2e.toml, затем push и check'),
    (r'СТЕНД НЕДОСТУПЕН', 'раннер не достаёт до стенда', 'администратор: открыть раннеру доступ к адресу стенда (сеть, DNS)'),
    (r'(?i)failed to pull image|pull access denied|manifest unknown|ImagePullBackOff|toomanyrequests', 'не скачался образ джобы', 'возьми образ из реестра, которым уже пользуется CI проекта: строка E2E_IMAGE в state/autotests-repo/.gitlab-ci.yml, затем push и check'),
    (r'(?i)(pip|uv|apt-get|playwright install)[^\n]{0,200}(timed? ?out|could not|failed|unable|connection|resolve)|Could not (find a version|connect)|Failed to (download|fetch)', 'не скачались зависимости: раннер не выходит в интернет',
     'администратор: назвать зеркала пакетов; впиши их в variables файла .gitlab-ci.yml (PIP_INDEX_URL, UV_DEFAULT_INDEX, PLAYWRIGHT_DOWNLOAD_HOST) либо возьми образ, где браузер уже есть'),
    (r'Не заданы учётные данные', 'не заданы переменные с учётными записями', 'повтори init: он допишет переменные'),
    (r'не вошла|Форма входа не заполнилась|FAILED\s+\S+::test_login\b', 'вход не прошёл', 'посмотри экран ниже. Не те поля или landing — поправь раздел [login] в e2e.toml, push и check. '
     'Неверный логин или пароль — оператор правит ui.env, затем повтори init (переменные CI обновляет только он) и check'),
    (r'FAILED\s+\S+::test_unknown_user', 'вход работает, но сообщение о неверном пароле тест не нашёл', 'поправь error в разделе [login] файла e2e.toml по экрану ниже; затем push и check'),
]


def cmd_check(a):
    s = state(); api = Api()
    if not s.get('id'): sys.exit('репозиторий ещё не создан: init')
    pid = s['id']; run = s.get('run') or {}
    if run.get('status') not in ('running', 'pending', 'created', 'waiting_for_resource', 'preparing'):
        st, r = api('POST', '/projects/%s/pipeline' % pid, {'ref': s['branch'], 'variables': [{'key': 'E2E_MARK', 'value': 'smoke'}]})
        if st != 201:
            why = ('Прогон с переменными запрещён настройкой проекта: владельцу — Settings → CI/CD → Variables, минимальная роль для переменных пайплайна — Developer. Без этого и агенты не выберут набор тестов.'
                   if 'pipeline variables' in str(r) else 'CI в проекте выключен либо учётной записи %s не хватает роли (нужна Maintainer).' % api.login)
            sys.exit('прогон не запустился: HTTP %s %s\n%s' % (st, str(r)[:200], why))
        run = {'id': r['id'], 'sha': r['sha'], 'status': r['status']}; put(run=run)
        print('Прогон %s запущен: быстрый набор' % run['id'])
    t0 = time.time(); jobs = []
    while time.time() - t0 < a.wait:
        st, r = api('GET', '/projects/%s/pipelines/%s' % (pid, run['id']))
        if st == 200: run['status'] = r['status']
        if run['status'] in ('success', 'failed', 'canceled', 'skipped'): break
        time.sleep(POLL)
    st, jobs = api('GET', '/projects/%s/pipelines/%s/jobs?per_page=50' % (pid, run['id'])); jobs = jobs if st == 200 else []
    st, t = api('GET', '/projects/%s/pipelines/%s/test_report_summary' % (pid, run['id']))
    total = (t.get('total') or {}) if st == 200 and isinstance(t, dict) else {}
    run['tests'] = {k: total.get(k) for k in ('count', 'success', 'failed', 'skipped')}; put(run=dict(run, ts=c.now()))
    if run['status'] == 'success':
        print('ПРОШЁЛ: %s. Репозиторий готов — его можно отдавать агентам.' % ('тестов %(count)s, прошло %(success)s, пропущено %(skipped)s' % run['tests'] if total.get('count') else 'числа тестов GitLab ещё считает')); return
    if run['status'] not in ('success', 'failed', 'canceled', 'skipped'):
        stuck = [j['name'] for j in jobs if j['status'] == 'pending']
        print('ЕЩЁ НЕ ЗАКОНЧИЛСЯ (%s). %s' % (run['status'], 'Джоба %s ждёт раннера: нет свободного или не подходят теги. Причина за администратором CI: какой тег у раннера этой группы; впиши его в строку tags файла state/autotests-repo/.gitlab-ci.yml, затем push и check.' % ', '.join(stuck) if stuck else 'Повтори check — он продолжит с этого же прогона.'))
        sys.exit(2)
    bad = next((j for j in jobs if j['status'] == 'failed'), None)
    if not bad:
        sys.exit('Прогон %s закончился со статусом %s, упавшей джобы в нём нет — посмотри его в GitLab.' % (run['id'], run['status']))
    log = re.sub(r'\x1b\[[0-9;]*[A-Za-z]', '', api.text('/projects/%s/jobs/%s/trace' % (pid, bad['id'])))
    cause = next(((w, fix) for rx, w, fix in CAUSES if re.search(rx, log)), ('причина не распознана: %s' % (bad.get('failure_reason') or 'смотри журнал'), 'прочитай конец журнала ниже'))
    put(run=dict(run, cause=cause[0], ts=c.now()))
    print('НЕ ПРОШЁЛ, джоба %s: %s\n  что делать — %s' % (bad['name'], cause[0], cause[1]))
    for test in list(dict.fromkeys(re.findall(r'FAILED\s+(\S+::\S+)', log)))[:2]:
        shot = re.sub(r'[^a-z0-9]+', '-', test.lower()).strip('-') + '/page-1.txt'
        text = api.text('/projects/%s/jobs/%s/artifacts/test-results/%s' % (pid, bad['id'], shot))
        if text: print('  экран (%s):\n%s' % (shot, '\n'.join('    ' + x for x in text.splitlines()[:25])))
    print('  конец журнала:'); [print('    ' + x[:200]) for x in log.strip().splitlines()[-15:]]
    sys.exit(1)


def cmd_status(_):
    s = state()
    print('Рабочая копия заготовки: %s' % ('есть, %s' % COPY if os.path.isdir(COPY) else 'нет — render'))
    print('Репозиторий: %s' % (s['path'] if s.get('id') else 'не создан — init'))
    run = s.get('run') or {}
    print('Последний прогон: %s' % ('%s, %s%s' % (run['id'], run['status'], ', ' + run['cause'] if run.get('cause') else '') if run else 'не запускался — check'))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('render'); r.add_argument('--stand', required=True); r.add_argument('--landing', required=True); r.add_argument('--image', default='python:3.12-slim-bookworm'); r.add_argument('--tags'); r.add_argument('--force', action='store_true')
    i = sub.add_parser('init'); i.add_argument('path'); i.add_argument('--confirmed-by', default='')
    p = sub.add_parser('push'); p.add_argument('what')
    k = sub.add_parser('check'); k.add_argument('--wait', type=int, default=540)
    sub.add_parser('status')
    a = ap.parse_args()
    {'render': cmd_render, 'init': cmd_init, 'push': cmd_push, 'check': cmd_check, 'status': cmd_status}[a.cmd](a)
