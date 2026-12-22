#!/usr/bin/env python3
"""Шаг 4 мастера: накат методологии merge request-ами в ветку POC. Один элемент ROLLOUT.json = один MR.
Первый элемент — base: базовый агентский цикл, одинаковый для любого проекта. Остальные добавляют к нему особенности этого проекта
(project, gitlab, jira, code-conventions, product-ui, autotest-repo): каждый приносит один навык и дописывает его агентам, базу не переписывает.

  python3 scripts/mr_rollout.py plan                  — таблица элементов и состояние
  python3 scripts/mr_rollout.py allow-open --confirmed-by "<ответ оператора>"
                                                      — разовое согласие создавать ветки и MR в ветке POC
  python3 scripts/mr_rollout.py render <id>           — текст элемента в том виде, в каком его получат агенты (ветка POC и GitLab не нужны)
  python3 scripts/mr_rollout.py diff <id>             — что именно изменит элемент (показать оператору)
  python3 scripts/mr_rollout.py open <id> [--why "что меняем и по какому делу"]
                                                      — ветка → коммит → MR → проверка (CI, предпросмотр); --why — для правки уже стоящего элемента
  python3 scripts/mr_rollout.py verify <id>|all       — повторить проверку / сверку (безопасно запускать сколько угодно раз)
  python3 scripts/mr_rollout.py verify <id> --preview-by-operator "<слова оператора>"
                                                      — предпросмотр сделал оператор в интерфейсе; записать с его слов
  python3 scripts/mr_rollout.py merge <id> --confirmed-by "<дословный ответ оператора>"
  python3 scripts/mr_rollout.py skip <id> --dry-run   — что будет значить пропуск элемента (ничего не пропускает)
  python3 scripts/mr_rollout.py skip <id> --reason "<почему>"      — пропустить; открытый MR закрывается. Базовый цикл не пропускается.
                                                      Открыта правка уже стоящего элемента — отказ от правки: элемент остаётся как был
  python3 scripts/mr_rollout.py remove <id> --reason "<почему>"    — снять стоящий навык или агента: MR, который удаляет его из ветки POC,
                                                      затем обычный merge. В ветке его уже нет (откатили в GitLab) — просто отметит снятым
  python3 scripts/mr_rollout.py keep skill|agent <имя> --confirmed-by "<ответ оператора>"
                                                      — перенести в ветку POC навык или агента, который действует на инстансе сейчас
                                                        и нужен оператору (как есть, без правок); дальше обычный цикл по выданному номеру
  python3 scripts/mr_rollout.py branches [--delete --confirmed-by "…"]   — рабочие ветки мастера, оставшиеся в репозитории
  python3 scripts/mr_rollout.py status                — где остановились
  python3 scripts/mr_rollout.py confirmations         — журнал согласий и решений оператора (то же, что wizard_state.py consents)
  python3 scripts/mr_rollout.py preview-branch <ветка> — предпросмотр произвольной ветки (например, MR-отката)

Два режима, скрипт определяет сам:
  «подготовка» — инстанс ещё НЕ читает ветку POC. Влитие в ветку на работу агентов не влияет. Предпросмотр проверяет,
                 что ветка разбирается ядром без ошибок.
  «вживую»     — инстанс читает ветку POC. Каждое влитие сразу меняет поведение агентов. Предпросмотр обязан
                 затрагивать только сущность элемента, иначе влитие отклоняется; после влития ждём применения.

Предохранители: merge без --confirmed-by не выполняется; merge отклоняется, если предпросмотр не прошёл, сделан для
другого коммита или (вживую) затрагивает лишнее. Состояние пишется до долгих ожиданий: оборванную команду достаточно
повторить или выполнить verify. Долгие команды (open, verify, merge) запускай с лимитом времени не меньше 10 минут.
"""
import argparse, difflib, json, os, sys, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

MANIFEST = c.rollout()
EXTRA = (c.load_state('rollout_extra.json', {'items': []}) or {'items': []})['items']   # перенесённое с инстанса по просьбе оператора (keep)
ALL_ITEMS = MANIFEST['items'] + EXTRA
ITEMS = {i['id']: i for i in ALL_ITEMS}
FOOTER = '\n\n---\nЭлемент методологии «{id}». Установлено мастером установки по подтверждению оператора.'
OPEN_CONSENT = 'создание веток и merge request-ов в ветке POC'
POLL = float(os.environ.get('GINA_POC_POLL_SECONDS', '5'))   # пауза между опросами; меняется только в испытаниях
q = lambda s: urllib.parse.quote(s, safe='')


# ------------------------------------------------------------------ состояние
def state():
    return c.load_state('rollout.json', {'items': {}})


def put(item_id, **kw):
    s = state()
    s['items'].setdefault(item_id, {}).update(kw, ts=c.now())
    c.save_state('rollout.json', s)
    return s['items'][item_id]


def gitlab():
    g = c.GitLab()
    if not g.branch:
        sys.exit('ветка POC ещё не создана: python3 scripts/branch_setup.py create --name <ветка> --confirmed-by "..."')
    return g


def live():
    """Читает ли инстанс ветку POC. Не ясно или он на рабочей ветке элемента — останавливаемся с причиной."""
    import source_switch
    b = source_switch.current(c.Gina())[0].get('branch') or ''
    if b.startswith(MANIFEST['branch_prefix']):
        sys.exit('Инстанс переключён на рабочую ветку %s: вместо «Проверить без применения» нажали «Сохранить». Агенты уже работают по ней, а влитие её удалит. '
                 'Скажи оператору и верни источник: source_switch.py %s --confirmed-by "<его слова>"' % (b, 'switch' if c.load_state('switch.json') else 'rollback'))
    return source_switch.is_live()


# ------------------------------------------------------------------ содержимое элементов
PLACEHOLDERS = (('project_name', 'PROJECT_NAME', 'проект'), ('code_base', 'CODE_BASE', 'не указано'), ('code_host', 'CODE_HOST', 'не указан'),
                ('tracker', 'TRACKER', 'не указан'), ('mm_channel', 'MM_CHANNEL', 'не назначен'), ('human_reviewer', 'HUMAN_REVIEWER', 'не назначен'),
                ('project_owner', 'PROJECT_OWNER', 'не назначен'), ('tracker_project', 'TRACKER_PROJECT', 'не указан'),
                ('owner_contact', 'OWNER_CONTACT', 'не указано'), ('timezone', 'TIMEZONE', 'не указан'),
                ('agent_transitions', 'AGENT_TRANSITIONS', 'не разрешены: агент статусы задач не меняет, только комментирует'),
                ('ui_access', 'UI_ACCESS', 'не предусмотрен: сценарии за входом агент сам не проходит и пишет «не проверено: нет входа»'),
                ('instance_channel', 'INSTANCE_CHANNEL', 'не подключён'),
                ('product_summary', 'PRODUCT_SUMMARY', 'описание продукта команда не дала'),
                ('out_of_scope', 'OUT_OF_SCOPE', 'команда не назвала; сомневаешься, относится ли просьба к проекту, — считай, что относится'),
                ('branch_rule', 'BRANCH_RULE', 'своего правила команда не назвала'),
                ('reviewers_by_repo', 'REVIEWERS_BY_REPO', 'по репозиториям отдельно не названы'),
                ('work_hours', 'WORK_HOURS', 'не названы'), ('docs_location', 'DOCS_LOCATION', 'команда не назвала'),
                ('spec_place', 'SPEC_PLACE', '`specs/` в репозитории, где живёт поведение'),
                ('autotest_repos', 'AUTOTEST_REPOS', 'нет'),
                ('stand_rule', 'STAND_RULE', 'не описано: на стенд агенты сами не выкладывают, пробуют у себя'),
                ('work_ends', 'WORK_ENDS', 'человек. Агенты передают ему проверенное изменение'))
MERGE_BY = {'agents': 'агенты сами, когда reviewer и tester приняли, а автоматическая проверка проекта, если она есть, зелёная или падает ровно на том, на чём падает и без изменения', 'human': 'человек. Агенты передают ему проверенное изменение'}


def applicable(item):
    """(применим ли элемент, почему нет)"""
    f = item.get('feature')
    if f and not c.feature(f):
        reason = ((c.settings().get('features') or {}).get(f) or {}).get('reason') or 'признак «%s» не включён в журнале мастера' % f
        return False, reason
    return True, ''


def render(text, settings=None):
    """Подставляет в навык сведения о проекте из журнала мастера вместо {{…}}. Базовый цикл подстановок не содержит."""
    s = dict(c.settings() if settings is None else settings)
    if s.get('merge_by') in MERGE_BY:
        s['work_ends'] = MERGE_BY[s['merge_by']] + ('. Со слов команды: %s' % s['work_ends'] if s.get('work_ends') else '')
    for key, name, default in PLACEHOLDERS:
        text = text.replace('{{%s}}' % name, s.get(key) or default)
    return text


def repo_path(f):
    """methodology/<слой>/skills/x/SKILL.md → skills/x/SKILL.md: слои (base, modules, project) есть только в пакете."""
    return f.split('/', 2)[2]


BASE_FILES = {repo_path(f): f for f in ITEMS['base']['files']}
STUBS = {repo_path(f) for i in ALL_ITEMS if i.get('generated') for f in i['files']} & set(BASE_FILES)   # заготовки, которые заполняет элемент проекта


def base_names():
    """{'agents': […], 'skills': […]} базового цикла."""
    return {k: sorted({p.split('/')[1] for p in BASE_FILES if p.startswith(k + '/')}) for k in ('agents', 'skills')}


def base_text(path):
    """Содержимое файла базового цикла из пакета ('' — такого файла в базе нет)."""
    f = BASE_FILES.get(path)
    return open(os.path.join(c.PACK, f), encoding='utf-8').read() if f else ''


def dump(meta):
    return json.dumps(meta, ensure_ascii=False, indent=2) + '\n'


def with_skills(text, extra):
    """agent.json с дописанными навыками; порядок и остальные поля не меняются."""
    meta = json.loads(text); have = meta.get('skills') or []
    add = [s for s in extra if s not in have]
    return dump({**meta, 'skills': have + add}) if add else text


def merge_role_json(existing, ours):
    """role.json в ветке не затирается: в существующий файл вписываются только наши ключи, остальное сохраняется."""
    try:
        old, new = json.loads(existing), json.loads(ours)
    except ValueError:
        return ours
    keys = {k.get('key'): k for k in old.get('keys') or []}
    for k in new.get('keys') or []:
        keys[k.get('key')] = k
    settings = dict(old.get('settings') or {}); settings.update(new.get('settings') or {})
    if list(keys.values()) == (old.get('keys') or []) and settings == (old.get('settings') or {}):
        return existing            # по содержанию ничего не меняется — оставляем файл как есть
    return json.dumps({'role': new.get('role') or old.get('role'), 'keys': list(keys.values()), 'settings': settings}, ensure_ascii=False, indent=2) + '\n'


def files_of(item):
    """[(путь в репозитории, содержимое из пакета)]. Списки навыков агентов сюда не входят: их дописывает compare()."""
    if item.get('inline'):
        return sorted(item['inline'].items())
    out = []
    for f in item['files']:
        full = os.path.join(c.PACK, f)
        if item.get('generated') and not os.path.exists(full):
            sys.exit('элемент %s составляет мастер на шаге 3, а файла %s ещё нет — см. wizard/3-project.md' % (item['id'], f))
        text = open(full, encoding='utf-8').read()
        if item.get('generated') and 'ЗАПОЛНИ' in text:
            sys.exit('в %s остались незаполненные места шаблона (метка «ЗАПОЛНИ») — допиши навык по wizard/3-project.md' % f)
        out.append((repo_path(f), text if item['id'] == 'base' else render(text)))
    return out


def agent_paths(item):
    return ['agents/%s/agent.json' % a for a in item.get('agents') or []]


def installed(x):
    """Элемент стоит в ветке POC (в том числе когда открыта его новая правка: prev — запись о том, что стоит сейчас)."""
    return x.get('state') in ('merged', 'already') or (x.get('state') == 'opened' and bool(x.get('prev')))


def dropped_skills():
    """Навыки, которые оператор решил не ставить или снял."""
    s = state()['items']; skills = [i for i in ALL_ITEMS if i['kind'] == 'skill']
    return {i['name'] for i in skills if s.get(i['id'], {}).get('state') == 'skipped'} - {i['name'] for i in skills if installed(s.get(i['id'], {}))}


def given(agent, done):
    """Навыки, которые дописали этому агенту уже стоящие элементы."""
    return [i['name'] for i in ALL_ITEMS if agent in (i.get('agents') or []) and installed(done.get(i['id'], {}))]


def compare(g, item, ref=None):
    """[(путь, 'new'|'same'|'stub'|'differs', старое, новое)] — относительно ветки ref (по умолчанию ветка POC).
    stub — в ветке лежит заготовка из base, элемент её заполняет."""
    res = []; done = state()['items']
    for path, new in files_of(item):
        old = g.raw(path, ref)
        if old is not None and path.endswith('/role.json'):
            new = merge_role_json(old, new)
        if old is not None and item['id'] == 'base':
            if path in STUBS:
                new = old                       # заготовку уже заполнили сведениями проекта: база их не перезаписывает
            elif path.endswith('/agent.json'):
                merged = with_skills(new, json.loads(old).get('skills') or [])
                new = old if json.loads(merged) == json.loads(old) else merged
        if old is None and item['id'] == 'base' and path.endswith('/agent.json'):      # новый агент в уже стоящей базе: навыки подключений и проекта — сразу
            new = with_skills(new, given(path.split('/')[1], done))
        if item['kind'] == 'agent' and path.endswith('/agent.json'):      # свой агент: навыки, которые ему дописали другие элементы, — не расхождение
            off = dropped_skills()                                        # навык сняли или пропустили — без него агент и должен быть
            if off & set(json.loads(new).get('skills') or []): new = dump({**json.loads(new), 'skills': [x for x in json.loads(new)['skills'] if x not in off]})
            new = with_skills(new, given(item['name'], done))
            order = lambda t: {**json.loads(t), 'skills': sorted(json.loads(t).get('skills') or [])}
            if old is not None and order(old) == order(new): new = old
        kind = 'new' if old is None else 'same' if old == new else 'stub' if old == base_text(path) and item.get('generated') else 'differs'
        res.append((path, kind, old, new))
    for path in agent_paths(item):              # дописать навык агентам, ничего больше в них не трогая
        old = g.raw(path, ref)
        if old is None and path not in BASE_FILES:
            continue                            # своего агента в ветке ещё нет: навык допишется, когда будет ставиться он сам
        new = with_skills(old if old is not None else base_text(path), [item['name']])
        res.append((path, 'new' if old is None else 'same' if old == new else 'stub', old, new))
    return res


def leftovers(g, item, ref=None):
    """Что от элемента есть в ветке: [(путь, 'gone', старое, None)] и agent.json, где назван его навык, — уже без него."""
    import source_switch
    ref = ref or g.branch
    st, tree = g.p('GET', '/repository/tree?path=%s&ref=%s&recursive=true&per_page=100' % (q('%ss/%s' % (item['kind'], item['name'])), q(ref)))
    if st not in (200, 404):
        sys.exit('ветка %s не читается: HTTP %s' % (ref, st))
    res = [(x['path'], 'gone', None, None) for x in (tree if st == 200 else []) if x.get('type') == 'blob']
    for a in source_switch.branch_names(g, ref)['agents'] if item['kind'] == 'skill' else []:
        path = 'agents/%s/agent.json' % a; old = g.raw(path, ref); meta = json.loads(old or '{}')
        if item['name'] in (meta.get('skills') or []):
            res.append((path, 'stub', old, dump({**meta, 'skills': [s for s in meta['skills'] if s != item['name']]})))
    return res


def expected_entities(item):
    """Имена сущностей, которых вправе коснуться элемент (сверяется с предпросмотром ядра в режиме «вживую»)."""
    if item['id'] != 'base':
        return {item['name']} | set(item.get('agents') or [])
    names = set()
    for f in item['files']:
        parts = repo_path(f).split('/')
        names |= {k['key'] for k in json.load(open(os.path.join(c.PACK, f), encoding='utf-8'))['keys']} if parts[-1] == 'role.json' else {parts[1]}
    return names


def missing_skills(g, item):
    """Навыки перенесённого агента (keep), которых нет в ветке POC."""
    if item['kind'] != 'agent':
        return []
    need = json.loads(dict(files_of(item))['agents/%s/agent.json' % item['name']]).get('skills') or []
    return [s for s in need if s not in dropped_skills() and g.raw('skills/%s/skill.json' % s) is None]


# ------------------------------------------------------------------ проверки
def pipeline_status(g, iid, sha, wait_seconds=300):
    """'success' | 'failed' | 'canceled' | 'skipped' | 'manual' | 'none' (CI для MR нет) | 'running' (не дождались)."""
    t0 = time.time(); seen = False
    while True:
        st, pl = g.p('GET', '/merge_requests/%d/pipelines' % iid)
        mine = [x for x in (pl if st == 200 and isinstance(pl, list) else []) if x.get('sha') == sha]
        if mine:
            seen = True
            LAST_PIPELINE.clear(); LAST_PIPELINE.update(mine[0])
            if mine[0]['status'] in ('success', 'failed', 'canceled', 'skipped', 'manual', 'scheduled'):
                return 'manual' if mine[0]['status'] in ('manual', 'scheduled') else mine[0]['status']
        if not seen and time.time() - t0 > 4 * POLL:
            return 'none'
        if time.time() - t0 > wait_seconds:
            return 'running'
        time.sleep(POLL)


LAST_PIPELINE = {}


def ci_details(g):
    """Что упало в проверке репозитория методологии: шаги, причины и хвост журнала первого упавшего шага."""
    pid = LAST_PIPELINE.get('id')
    if not pid:
        return
    if LAST_PIPELINE.get('web_url'):
        print('  сборка: %s' % LAST_PIPELINE['web_url'])
    st, jobs = g.p('GET', '/pipelines/%s/jobs?per_page=50' % pid)
    bad = [j for j in (jobs if st == 200 and isinstance(jobs, list) else []) if j.get('status') in ('failed', 'canceled')]
    if not bad:
        print('  какие шаги упали, прочитать не удалось (HTTP %s) — открой сборку по ссылке; причину не додумывай' % st); return
    for j in bad[:5]:
        print('  упал шаг «%s» (этап %s): %s' % (j.get('name'), j.get('stage'), j.get('failure_reason') or 'причина не названа'))
    st, log = c.http('GET', g.base + '/projects/%s/jobs/%s/trace' % (g.pid, bad[0]['id']), g.h, as_text=True)
    if st == 200 and isinstance(log, str) and log.strip():
        print('  конец журнала шага «%s»:' % bad[0].get('name'))
        for line in log.strip().splitlines()[-12:]:
            print('    ' + line[:200])
    else:
        print('  журнал шага прочитать не удалось (HTTP %s)' % st)


def warn_once(item_id, warnings):
    """Предупреждения ядра обычно одни и те же на каждом элементе: целиком показываем один раз."""
    s = state(); seen = s.setdefault('warnings_seen', {})
    for w in warnings or []:
        if w in seen and seen[w] != item_id:
            print('  предупреждение ядра (то же, что на элементе %s, решается не этим элементом): %s' % (seen[w], w))
        else:
            seen.setdefault(w, item_id)
            print('  ПРЕДУПРЕЖДЕНИЕ ЯДРА: %s' % w)
            print('    Перескажи его оператору сейчас. Если оно о том, что кто-то на инстансе пользуется навыком, которого нет в ветке POC, —')
            print('    это решается до переключения: python3 scripts/source_switch.py inventory, затем keep для нужного.')
    c.save_state('rollout.json', s)


def merge_hint(item_id, s):
    if state().get('merge_by_operator'):
        return ('Можно предлагать влитие. У токена мастера нет права влития в ветку POC: попроси оператора нажать Merge у MR !%s (%s) — '
                'его нажатие и есть согласие, отдельно «вливаем?» не спрашивай. После его слов выполни: merge %s --confirmed-by "<его слова>"' % (s.get('iid'), s.get('url'), item_id))
    return 'Можно предлагать оператору влитие.'


def preview(branch):
    gi = c.Gina()
    st, ps = gi.call('GET', '/api/prompt-source')
    if st != 200 or not isinstance(ps, dict):
        return {'ok': False, 'error': 'GET /api/prompt-source → %s (нужен действующий персональный токен API в gina.env либо вход из gina-ui.env)' % st}
    cfg = ps.get('config') or {}
    body = {'instance_id': cfg.get('instance_id'), 'project': c.settings()['methodology_project'].strip('/'), 'branch': branch}
    st, pv = gi.call('POST', '/api/prompt-source/preview', body, timeout=180)
    refusal = c.owner_refusal(gi, st, pv)
    if refusal:
        return {'ok': False, 'owner_only': True, 'help': refusal, 'error': 'предпросмотр ядро разрешает только вошедшему человеку (HTTP %s)' % st}
    return pv if isinstance(pv, dict) else {'ok': False, 'error': 'HTTP %s: %s' % (st, str(pv)[:200])}


def ui_preview_steps(branch, item_id, is_live, entity=None):
    """Что оператору сделать в интерфейсе, если предпросмотр выполняет он сам."""
    base = c.load_env('gina.env').get('GINA_URL', '').rstrip('/')
    return ('Путь (2) для этого элемента — оператор проверяет сам:\n'
            '    1. открыть %s%s (Настройки → «Движки»), блок источника промптов;\n'
            '    2. в поле «Ветка» вписать  %s  (репозиторий — %s);\n'
            '    3. нажать «Проверить без применения». «Сохранить» НЕ нажимать: это переключит инстанс на эту ветку;\n'
            '    4. сказать тебе, что показала проверка: прошла%s — или текст ошибки; затем обновить страницу, чтобы поле вернулось.\n'
            '  Проверка прошла — запиши её:  python3 scripts/mr_rollout.py verify %s --preview-by-operator "<слова оператора>"\n'
            '  Ошибка — покажи её оператору как ошибку ядра и действуй по wizard/4-methodology.md, раздел 4.6.'
            % (base, c.UI_ENGINES, branch, c.settings().get('methodology_project'),
               (' и что в списке изменений только «%s»' % entity) if is_live and entity else '', item_id))


def check_opened(g, item, s, is_live, by_operator=''):
    """Проверка открытого MR: CI и предпросмотр. Возвращает (можно вливать?, причины отказа)."""
    allowed = set(s['touches']) if s.get('removing') else expected_entities(item)
    st, mr = g.p('GET', '/merge_requests/%d?include_diverged_commits_count=true' % s['iid'])
    if st != 200:
        return False, ['MR !%s не читается: HTTP %s' % (s['iid'], st)]
    if mr.get('state') == 'merged':
        return True, []
    if mr.get('state') == 'closed':
        return False, ['MR !%s закрыт — открой заново: open %s' % (s['iid'], item['id'])]
    if mr.get('diverged_commits_count'):
        g.p('PUT', '/merge_requests/%d/rebase' % s['iid'], {})
        for _ in range(30):
            time.sleep(POLL)
            st, mr = g.p('GET', '/merge_requests/%d?include_rebase_in_progress=true&include_diverged_commits_count=true' % s['iid'])
            if not mr.get('rebase_in_progress'):
                break
        if mr.get('merge_error') or mr.get('diverged_commits_count'):
            return False, ['ветка MR отстала от ветки POC и не перебазировалась: %s' % (mr.get('merge_error') or 'конфликт')]
        print('  ветка MR перебазирована на свежую ветку POC')
    put(item['id'], sha=mr['sha'])
    ci = pipeline_status(g, s['iid'], mr['sha'])
    if (by_operator or '').strip():
        # Предпросмотр сделал оператор в интерфейсе: ядро мастеру его не показало, записываем со слов и так и называем.
        pv = {'ok': True, 'sha': mr['sha'], 'items': [], 'by_operator': by_operator.strip()}
        c.note_decision(4, 'предпросмотр элемента %s (%s, ветка %s, коммит %s) выполнен оператором в интерфейсе; его слова: %s'
                        % (item['id'], item['slug'], s['branch'], mr['sha'][:8], by_operator.strip()))
    else:
        pv = preview(s['branch'])
    names = [[x.get('kind'), x.get('name')] for x in pv.get('items') or []]
    unexpected = [n for n in names if n[1] not in allowed] if is_live else []
    put(item['id'], ci=ci, mode='live' if is_live else 'staging',
        preview={'ok': bool(pv.get('ok')), 'sha': pv.get('sha'), 'items': names, 'changes': pv.get('changes'),
                 'warnings': pv.get('warnings'), 'error': pv.get('error'), 'unexpected': unexpected, 'by_operator': pv.get('by_operator')})
    print('MR !%s  %s' % (s['iid'], s['url']))
    print('CI репозитория: %s' % {'none': 'для merge request-ов в этом репозитории проверки нет', 'running': 'ещё идёт — повтори verify позже',
                                  'manual': 'ждёт ручного запуска'}.get(ci, ci))
    print('Предпросмотр на инстансе (ядро разбирает ветку, ничего не применяя): %s' % (
        'выполнен оператором в интерфейсе, записан с его слов — мастер ответа ядра не видел' if pv.get('by_operator') else
        'прошёл' if pv.get('ok') else 'НЕ ВЫПОЛНЕН' if pv.get('owner_only') else 'НЕ ПРОШЁЛ'))
    if pv.get('owner_only'):
        print('  ' + pv['help'].replace('\n', '\n  '))
        print('  ' + ui_preview_steps(s['branch'], item['id'], is_live, ', '.join(sorted(allowed))))
    elif pv.get('error'):
        print('  ошибка ядра (дословно): %s' % pv['error'])
        print('  Если ошибка называет файл этого элемента — прочитай её и исправь файл. Если она не соответствует файлу (например, предел длины при коротком тексте) — '
              'текст не трогай: покажи оператору ответ ядра целиком и предложи %s.' % ('остановиться: без базового цикла накат не имеет смысла' if item['id'] == 'base' else 'пропустить элемент или остановиться'))
    if ci in ('failed', 'canceled'):
        ci_details(g)
    warn_once(item['id'], pv.get('warnings'))
    if is_live and pv.get('by_operator'):
        print('  режим «вживую»: влитие сразу изменит инстанс; что именно — видел только оператор в интерфейсе.')
    elif is_live:
        print('  режим «вживую»: влитие сразу изменит на инстансе: %s' % (', '.join('%s %s' % tuple(n) for n in names) or 'ничего (содержимое совпадает с действующим)'))
        if unexpected:
            print('  ЛИШНЕЕ в предпросмотре: %s' % unexpected)
    else:
        print('  режим «подготовка»: инстанс эту ветку пока не читает, влитие на работу агентов не повлияет')
    why = []
    if pv.get('owner_only'):
        why.append('предпросмотр не выполнен: нужен вход под учётной записью оператора либо проверка оператором в интерфейсе')
    elif not pv.get('ok'):
        why.append('предпросмотр не прошёл')
    elif pv.get('sha') != mr['sha']:
        why.append('предпросмотр сделан для другого коммита — повтори verify')
    if ci in ('failed', 'canceled', 'running', 'manual'):
        why.append('CI: %s' % ci + (' — красную проверку не обходят: ни влитием скриптом, ни кнопкой Merge у оператора' if ci in ('failed', 'canceled') else ''))
    if unexpected:
        why.append('предпросмотр затрагивает не только сущность элемента')
    return not why, why


def check_merged(g, item, s, is_live):
    """Сверка после влития: файлы в ветке POC и (вживую) применение инстансом."""
    if s.get('removing') or s.get('state') == 'skipped':
        bad = [p for p, _, _, _ in leftovers(g, item)]
        print('Файлы в ветке POC «%s»: %s' % (g.branch, 'элемент снят' if not bad else 'ОСТАЛИСЬ: %s' % bad))
    else:
        cmp = compare(g, item); bad = [p for p, k, _, _ in cmp if k != 'same']
        if not bad: put(item['id'], there=[p for p, _, _, _ in cmp])
        print('Файлы в ветке POC «%s»: %s' % (g.branch, 'на месте' if not bad else 'РАСХОЖДЕНИЕ с пакетом: %s' % bad))
        if bad:
            print('  Что разошлось — `diff %s`. Если изменение откатили в GitLab или от него отказались, верни прежний текст или настройку в пакете (HANDOFF.md, «Откатить изменение»); если правка новая — `open %s`.' % (item['id'], item['id']))
    if not getattr(check_merged, 'quiet', False):
        others = []
        for oid, o in state()['items'].items():
            if oid != item['id'] and oid in ITEMS and o.get('state') in ('merged', 'already') and applicable(ITEMS[oid])[0]:
                lost = [p for p, k, _, _ in compare(g, ITEMS[oid]) if k == 'new' and p in (o.get('there') or [])]      # чего не ставили (появилось в новой версии пакета) — не пропажа
                if lost: others.append('%s: %s' % (oid, ', '.join(lost)))
        if others:
            print('ВНИМАНИЕ: в ветке POC пропали файлы ранее влитых элементов — %s.' % '; '.join(others))
            print('  Накат не продолжай. Скажи оператору. Пропали случайно — open <элемент> (скрипт соберёт MR заново от свежей ветки POC); '
                  'сняли намеренно — remove <элемент> --reason "…": отметит снятым.')
            bad = bad or ['файлы других элементов']
    synced, note = None, 'инстанс эту ветку не читает — подействует после переключения источника'
    if is_live:
        gi = c.Gina()
        st, b = g.p('GET', '/repository/branches/' + q(g.branch))
        head = b['commit']['id'] if st == 200 else None
        for _ in range(36):
            st, ps = gi.call('GET', '/api/prompt-source')
            status = (ps.get('status') or {}) if st == 200 and isinstance(ps, dict) else {}
            if status.get('sha') == head and status.get('state'):
                synced = status.get('state') == 'ok'
                note = 'инстанс применил коммит %s: состояние %s%s' % (head[:8], status.get('state'), ', ошибка: %s' % status.get('error') if status.get('error') else '')
                break
            time.sleep(2 * POLL)
        else:
            synced, note = False, 'инстанс за отведённое время не применил голову ветки POC (%s) — проверь python3 scripts/source_switch.py show' % (head or '?')[:8]
    print('Применение: %s' % note)
    put(item['id'], files_ok=not bad, synced=synced, sync_note=note, verified=c.now())
    return not bad and synced is not False


# ------------------------------------------------------------------ команды
def cmd_plan(_):
    g = gitlab(); s = state()['items']; is_live = live()
    print('Репозиторий %s, ветка POC «%s». Режим: %s\n' % (g.project, g.branch,
          '«вживую» — инстанс читает эту ветку, каждое влитие действует сразу' if is_live else '«подготовка» — инстанс эту ветку пока не читает'))
    names = {'opened': 'открыт MR', 'merged': 'влит', 'already': 'уже был', 'skipped': 'пропущен'}
    for i in ALL_ITEMS:
        st = names.get(s.get(i['id'], {}).get('state'), 'не начат')
        ok_app, why_na = applicable(i)
        if not ok_app:
            print('%-18s %-10s не применимо: %s' % (i['id'], '—', why_na)); continue
        if not i.get('inline') and i.get('generated') and (not os.path.exists(os.path.join(c.PACK, i['files'][-1])) or 'ЗАПОЛНИ' in open(os.path.join(c.PACK, i['files'][-1]), encoding='utf-8').read()):
            print('%-18s %-10s навык ещё не составлен (шаг 3 мастера)' % (i['id'], st)); continue
        kinds = {k for _, k, _, _ in compare(g, i)}
        where = 'в ветке уже есть, содержимое другое' if 'differs' in kinds or {'same', 'new'} <= kinds else ('в ветке уже установлено' if kinds == {'same'} else 'новое')
        print('%-18s %-10s %s' % (i['id'], st, where))
        print('      зачем: %s' % i['purpose'])
        print('      что изменится: %s' % i['effect'])


def cmd_allow_open(a):
    if not (a.confirmed_by or '').strip():
        sys.exit('нужен дословный ответ оператора: --confirmed-by "..."')
    c.confirm(OPEN_CONSENT, a.confirmed_by); print('записано: мастер может создавать ветки и merge request-ы в ветке POC; каждое влитие — по отдельному согласию')
    g = gitlab()
    st, p = g.p('GET', ''); st2, b = g.p('GET', '/repository/branches/' + q(g.branch))
    perm = (p.get('permissions') or {}) if st == 200 and isinstance(p, dict) else {}
    level = max((perm.get('project_access') or {}).get('access_level') or 0, (perm.get('group_access') or {}).get('access_level') or 0)
    if st2 == 200 and isinstance(b, dict) and b.get('protected') and level < 40 and not b.get('developers_can_merge'):
        allst = state(); allst['merge_by_operator'] = True; c.save_state('rollout.json', allst)
        print('ПРАВО ВЛИТИЯ: ветка POC защищена, а у токена мастера уровень %s — вливать он не сможет. Скажи оператору сейчас, до первого элемента: '
              '«кнопку Merge у каждого изменения будете нажимать вы; либо выдайте токену право влития в эту ветку — тогда буду вливать сам после вашего "да"».' % level)
    else:
        print('Право влития: по настройкам ветки препятствий не видно; окончательно выяснится на первом влитии (GitLab может отказать — тогда вливать будет оператор).')


def cmd_diff(a):
    g = gitlab(); item = ITEMS[a.id]
    for path, kind, old, new in compare(g, item):
        print('=== %s: %s' % (path, {'new': 'новый файл', 'same': 'без изменений', 'stub': 'дополняет базовый цикл', 'differs': 'изменение существующего в ветке POC'}[kind]))
        if kind == 'new':
            print(new)
        elif kind in ('differs', 'stub'):
            print(''.join(difflib.unified_diff(old.splitlines(1), new.splitlines(1), 'в ветке POC', 'из пакета', n=2)))


def cmd_render(a):
    item = ITEMS[a.id]
    ok_app, why_na = applicable(item)
    if not ok_app:
        print('элемент %s к этому проекту не применим: %s' % (a.id, why_na)); return
    for path, text in files_of(item):
        print('=== %s' % path); print(text)


def standing(cur):
    """Запись о том, что стоит в ветке сейчас; None, если элемент ещё не ставился. По ней skip возвращает состояние при отказе от правки."""
    return {k: v for k, v in cur.items() if k != 'prev'} if cur.get('state') in ('merged', 'already') else cur.get('prev')


def close_mr(g, s):
    """Закрывает открытый MR элемента и удаляет его рабочую ветку. Возвращает False, если MR уже влит: закрывать нечего."""
    st, mr = g.p('GET', '/merge_requests/%d' % s['iid'])
    if st == 200 and mr.get('state') != 'opened':
        return mr.get('state') != 'merged'
    st, _ = g.p('PUT', '/merge_requests/%d' % s['iid'], {'state_event': 'close'})
    g.p('DELETE', '/repository/branches/' + q(s['branch']))
    print('открытый MR !%s %s' % (s['iid'], 'закрыт, его ветка удалена' if st < 300 else 'закрыть не удалось (HTTP %s) — закрой в GitLab вручную' % st))
    return True


def propose(g, slug, title, why, effect, item_id, changes, shown):
    """Рабочая ветка → коммит → MR в ветку POC. changes(ветка) — что в ней ещё надо изменить; shown — то же относительно ветки POC, для описания."""
    branch = MANIFEST['branch_prefix'] + slug
    ours = '/merge_requests?state=opened&source_branch=%s&target_branch=%s' % (q(branch), q(g.branch))   # не MR из прежней ветки POC
    st, opened_mrs = g.p('GET', ours)
    if st != 200:
        sys.exit('список merge request-ов не читается: HTTP %s %s — повтори команду' % (st, str(opened_mrs)[:200]))
    st, b = g.p('GET', '/repository/branches/' + q(branch))
    if st == 200 and not opened_mrs:
        # ветка осталась от прежнего, уже влитого или закрытого MR этого элемента: в ней старое состояние ветки POC
        g.p('DELETE', '/repository/branches/' + q(branch)); st = 404
        print('  старая рабочая ветка %s удалена и создана заново от свежей ветки POC' % branch)
    if st != 200:
        st, b = g.p('POST', '/repository/branches?branch=%s&ref=%s' % (q(branch), q(g.branch)))
        if st >= 300:
            sys.exit('не удалось создать ветку %s: HTTP %s %s' % (branch, st, str(b)[:200]))
    actions = [{'action': 'delete', 'file_path': path} if kind == 'gone' else {'action': 'create' if kind == 'new' else 'update', 'file_path': path, 'content': new}
               for path, kind, _, new in changes(branch) if kind != 'same']
    if actions:
        st, r = g.p('POST', '/repository/commits', {'branch': branch, 'commit_message': title + '\n\n' + why, 'actions': actions})
        if st >= 300:
            sys.exit('коммит не создан: HTTP %s %s' % (st, str(r)[:300]))
    st, mrs = g.p('GET', ours)
    if st == 200 and mrs:
        return mrs[0], branch
    desc = '## Зачем\n%s\n\n## Что изменится\n%s\n\n## Файлы\n%s' % (why, effect, '\n'.join('- `%s`' % p for p, k, _, _ in shown if k != 'same')) + FOOTER.format(id=item_id)
    st, mr = g.p('POST', '/merge_requests', {'source_branch': branch, 'target_branch': g.branch, 'title': title, 'description': desc, 'remove_source_branch': True})
    if st >= 300:
        sys.exit('MR не создан: HTTP %s %s' % (st, str(mr)[:300]))
    return mr, branch


def cmd_open(a):
    g = gitlab(); item = ITEMS[a.id]; s = state()['items']; cur = s.get(a.id, {})
    if a.why.strip():        # правка уже стоящего элемента: в истории ветки должно быть видно, что и зачем изменили
        item = {**item, 'title': a.why.strip()[:120], 'purpose': a.why.strip()}
    if not any(x['action'] == OPEN_CONSENT for x in c.wizard().get('confirmations', [])):
        sys.exit('нет согласия оператора на создание merge request-ов: сначала allow-open --confirmed-by "..."')
    ok_app, why_na = applicable(item)
    if not ok_app:
        sys.exit('элемент %s к этому проекту не применим: %s' % (a.id, why_na))
    if cur.get('state') == 'opened' and cur.get('removing'):
        sys.exit('открыт MR !%s на снятие этого элемента: влей его (merge) или откажись (skip %s --reason "…")' % (cur.get('iid'), a.id))
    is_live = live()                            # не читается — останавливаемся до того, как что-то создано
    notdone = [d for d in item.get('depends', []) if applicable(ITEMS[d])[0] and not installed(s.get(d, {})) and s.get(d, {}).get('state') != 'skipped']
    if notdone:
        sys.exit('сначала заверши элементы: %s' % ', '.join(notdone))
    miss = missing_skills(g, item)
    if miss:
        sys.exit('элемент ссылается на навыки, которых нет в ветке POC: %s.\nВарианты для оператора: (1) перенести и эти навыки — keep skill <имя>; '
                 '(2) не переносить и этого агента — skip %s --reason "...".' % (', '.join(miss), a.id))
    cmp_ = compare(g, item)
    if all(k == 'same' for _, k, _, _ in cmp_):
        if cur.get('state') == 'opened': close_mr(g, cur)
        put(a.id, state='already', prev=None, there=[p for p, _, _, _ in compare(g, item)]); print('в ветке POC уже установлено — MR не нужен'); return
    foreign = [p for p, k, _, _ in cmp_ if k == 'differs' and not p.endswith('/role.json')]
    if foreign and not a.replace_confirmed_by and cur.get('state') != 'opened':
        sys.exit('в ветке POC уже есть эти файлы с другим содержимым: %s. Покажи оператору `diff %s` и повтори с '
                 '--replace-confirmed-by "<его ответ на ЭТОТ элемент>"' % (', '.join(foreign), a.id))
    if a.replace_confirmed_by:
        c.confirm('замена существующих файлов элемента %s в ветке POC' % a.id, a.replace_confirmed_by)
    mr, branch = propose(g, item['id'] if item['id'] == item['slug'] else item['id'] + '-' + item['slug'], item['title'],
                         item['purpose'], item['effect'], item['id'], lambda ref: compare(g, item, ref=ref), cmp_)
    s1 = put(a.id, state='opened', iid=mr['iid'], url=mr['web_url'], branch=branch, sha=mr.get('sha'), ci=None, preview=None, removing=None, removed=None, prev=standing(cur))   # до ожиданий
    ok, why = check_opened(g, item, s1, is_live)
    print('\n' + merge_hint(a.id, s1) if ok else '\nВливать НЕЛЬЗЯ: %s.' % '; '.join(why))
    sys.exit(0 if ok else 1)


def cmd_verify(a):
    g = gitlab()
    if a.id == 'all':
        is_live = live(); bad = []; check_merged.quiet = True
        for i in ALL_ITEMS:
            s = state()['items'].get(i['id']) or {}
            if s.get('state') in ('merged', 'already') and applicable(i)[0]:
                print('--- %s' % i['id'])
                if not check_merged(g, i, s, is_live): bad.append(i['id'])
        print('\nСверка всех влитых элементов: %s' % ('расхождений нет' if not bad else 'НЕ в порядке: %s' % ', '.join(bad)))
        sys.exit(1 if bad else 0)
    item = ITEMS[a.id]; s = state()['items'].get(a.id) or {}
    if s.get('state') == 'opened':
        ok, why = check_opened(g, item, s, live(), getattr(a, 'preview_by_operator', ''))
        print('\n' + merge_hint(a.id, s) if ok else '\nВливать НЕЛЬЗЯ: %s.' % '; '.join(why)); sys.exit(0 if ok else 1)
    if s.get('state') in ('merged', 'already') or s.get('removed'):
        sys.exit(0 if check_merged(g, item, s, live()) else 1)
    sys.exit('элемент %s в состоянии «%s» — проверять нечего' % (a.id, s.get('state', 'не начат')))


def cmd_merge(a):
    g = gitlab(); item = ITEMS[a.id]; s = state()['items'].get(a.id) or {}; is_live = live()
    if s.get('state') == 'merged' or s.get('removed'):
        print('элемент уже %s — выполняю сверку' % ('снят' if s.get('removed') else 'влит')); sys.exit(0 if check_merged(g, item, s, is_live) else 1)
    if s.get('state') != 'opened':
        sys.exit('элемент %s не открыт (сейчас: %s) — сначала open' % (a.id, s.get('state', 'не начат')))
    if not (a.confirmed_by or '').strip():
        sys.exit('нужен дословный ответ оператора на вопрос о влитии ЭТОГО элемента: --confirmed-by "..."')
    st, mr = g.p('GET', '/merge_requests/%d?include_diverged_commits_count=true' % s['iid'])
    if st != 200:
        sys.exit('MR !%s не читается: HTTP %s %s. Ничего не влито — повтори команду.' % (s['iid'], st, str(mr)[:200]))
    if mr.get('state') != 'merged':
        pv = s.get('preview') or {}
        problems = []
        if mr.get('diverged_commits_count'): problems.append('ветка MR отстала от ветки POC')
        if mr['sha'] != s.get('sha'): problems.append('в ветке MR появились коммиты после проверки')
        if not pv.get('ok') or pv.get('sha') != mr['sha']: problems.append('нет успешного предпросмотра для текущего коммита')
        if s.get('ci') not in ('success', 'none', 'skipped'): problems.append('CI: %s' % s.get('ci'))
        if is_live and (s.get('mode') != 'live' or pv.get('unexpected')): problems.append('предпросмотр сделан до переключения инстанса или затрагивает лишнее')
        if problems:
            sys.exit('влитие отклонено: %s. Выполни `verify %s` и повтори.' % ('; '.join(problems), a.id))
        st, r = g.p('PUT', '/merge_requests/%d/merge' % s['iid'], {'sha': mr['sha'], 'should_remove_source_branch': True})
        if st in (401, 403, 405):
            allst = state(); allst['merge_by_operator'] = True; c.save_state('rollout.json', allst)
            sys.exit('GitLab отклонил влитие: HTTP %s %s.\nПохоже, у токена мастера нет права влития в ветку POC. Ничего не влито, согласие в журнал не записано.\n'
                     'Дальше вливает оператор: попроси его нажать Merge у MR !%s (%s). Скажи ему причину одной фразой: «у выданного мне токена нет права влития в эту ветку, '
                     'кнопку нажимаете вы». После его слов повтори эту команду — она увидит влитый MR и сверит. Для следующих элементов скрипт сразу подскажет этот порядок.'
                     % (st, str(r)[:160], s['iid'], s.get('url')))
        if st >= 300:
            sys.exit('GitLab отклонил влитие: HTTP %s %s. Ничего не влито, согласие в журнал не записано. Выполни `verify %s` и повтори.' % (st, str(r)[:200], a.id))
        c.confirm('влитие элемента %s (%s), MR !%s%s' % (a.id, item['title'], s['iid'], ' — ВЖИВУЮ' if is_live else ''), a.confirmed_by)
    else:
        pv = s.get('preview') or {}
        unchecked = []
        if s.get('ci') not in ('success', 'none', 'skipped'): unchecked.append('проверка репозитория (CI): %s' % s.get('ci'))
        if not pv.get('ok') or pv.get('sha') != mr.get('sha'): unchecked.append('нет успешного предпросмотра ядром для влитого коммита')
        c.confirm('влитие элемента %s (%s) выполнено оператором в GitLab, MR !%s' % (a.id, item['title'], s['iid']), a.confirmed_by)
        print('MR уже влит в GitLab — выполняю сверку')
        if unchecked:
            note = 'элемент %s влит оператором вручную при непройденной проверке: %s' % (a.id, '; '.join(unchecked))
            c.note_decision(4, note)
            print('ВНИМАНИЕ: %s. Это записано в журнал и попадёт в итог. Скажи оператору прямо, что влитое не проверено.' % note)
    if s.get('removing'):
        put(a.id, state='skipped', reason=s['removing'], confirmed_by=a.confirmed_by, removing=None, prev=None, removed=True, files_ok=None, synced=None)
        c.note_decision(4, 'элемент %s (%s) снят: %s' % (a.id, item['title'], s['removing']))
        print('Влито снятие элемента %s. Вернуть позже: open %s.' % (a.id, a.id))
    else:
        s = put(a.id, state='merged', confirmed_by=a.confirmed_by, prev=None)   # до ожидания применения
        print('Влито: %s' % item['title'])
    sys.exit(0 if check_merged(g, item, s, is_live) else 1)


def consequences(item):
    """Что значит пропуск элемента — строками для оператора."""
    if item['id'] == 'base':
        return ['без базового цикла ставить нечего: в ветке не будет ни агентов, ни маршрута, остальные элементы не откроются.']
    out = ['%s «%s» на инстанс не попадёт; одноимённый прежний после переключения будет выключен.' % ('агент' if item['kind'] == 'agent' else 'навык', item['name'])]
    if item['id'] == 'project':
        out = ['агенты останутся с заготовкой: о проекте им ничего не известно, всё будут узнавать заново в каждом деле.']
    elif item['id'] == 'gitlab':
        out.append('менять код агентам будет нечем: дела будут кончаться спецификацией и ответом.')
    need = [i['id'] for i in ALL_ITEMS if item['id'] in i.get('depends', [])]
    if need:
        out.append('без него не поставить: %s.' % ', '.join(need))
    return out


def cmd_skip(a):
    item = ITEMS[a.id]; cons = consequences(item); s = state()['items'].get(a.id) or {}
    done = 'MR !%s уже влит в GitLab — отказываться поздно. Запиши влитие: merge %s --confirmed-by "…"; снять элемент — потом, remove' % (s.get('iid'), a.id)
    if s.get('state') == 'opened' and s.get('prev'):        # отказ от правки: сам элемент остаётся
        print('MR !%s закроется, элемент %s останется таким, какой он в ветке POC сейчас.' % (s['iid'], a.id))
        if a.dry_run:
            print('Ничего не сделано: это только показ последствий.'); return
        if not (a.reason or '').strip():
            sys.exit('нужна причина словами оператора: --reason "..."')
        if not close_mr(gitlab(), s): sys.exit(done)
        put(a.id, **{**{k: None for k in s}, **s['prev']})
        c.note_decision(4, 'изменение элемента %s (%s) отклонено: %s' % (a.id, item['title'], a.reason))
        if not s.get('removing'):
            print('Верни прежний текст или настройку в пакете: иначе verify покажет расхождение, а следующий open принесёт эту же правку. По `diff %s`: строки «+» убери, строки «-» верни; проверка — `verify %s`: «на месте».' % (a.id, a.id))
        return
    if s.get('state') in ('merged', 'already'):
        sys.exit('элемент уже стоит в ветке POC. Снять его — remove %s --reason "…"' % a.id if a.id not in ('base', 'project') else 'элемент уже стоит в ветке POC; %s не снимается' % a.id)
    if a.dry_run or a.id == 'base':
        print('Пропуск элемента %s — что это значит:' % a.id)
        for x in cons: print('  - ' + x)
        if a.dry_run:
            print('Ничего не пропущено: это только показ последствий.'); return
        sys.exit('Базовый цикл не пропускается. Оператор от него отказался — остановись на шаге 4 (step 4 partial).')
    if not (a.reason or '').strip():
        sys.exit('нужна причина словами оператора: --reason "..."')
    if s.get('state') == 'opened' and not close_mr(gitlab(), s): sys.exit(done)
    put(a.id, state='skipped', reason=a.reason)
    c.note_decision(4, 'элемент %s (%s) пропущен: %s' % (a.id, item['title'], a.reason))
    print('Что это значит:')
    for x in cons: print('  - ' + x)
    print('элемент %s пропущен. Вернуть позже: open %s.' % (a.id, a.id))


def cmd_remove(a):
    """Снять стоящий навык или агента. Кнопка Revert в GitLab для этого не годится: следующие элементы правили те же списки навыков, и откат упирается в конфликт."""
    g = gitlab(); item = ITEMS[a.id]; s = state()['items']; cur = s.get(a.id, {}); reason = (a.reason or '').strip()
    if a.id in ('base', 'project'):
        sys.exit('%s не снимается: %s' % (a.id, 'без него цикла нет. Вернуть прежнюю методологию целиком — source_switch.py rollback' if a.id == 'base' else
                                          'на навык project опираются все агенты. Неверное в нём правь и проводи open project'))
    if not reason:
        sys.exit('нужна причина словами оператора: --reason "..."')
    if cur.get('state') == 'opened' and not cur.get('removing'):
        sys.exit('у элемента открыт MR !%s — сначала влей его или откажись: skip %s --reason "…"' % (cur.get('iid'), a.id))
    is_live = live(); left = leftovers(g, item)
    if not left:
        s1 = put(a.id, state='skipped', reason=reason, removing=None, prev=None, removed=True, files_ok=None, synced=None)
        c.note_decision(4, 'элемент %s (%s) снят: %s' % (a.id, item['title'], reason))
        print('В ветке POC его уже нет — отмечен снятым. Вернуть позже: open %s.' % a.id); sys.exit(0 if check_merged(g, item, s1, is_live) else 1)
    agents = [p.split('/')[1] for p, k, _, _ in left if k == 'stub']
    what = ('навык «%s» исчезнет, из списка навыков он уйдёт у агентов: %s' % (item['name'], ', '.join(agents) or 'ни у кого не числился')) if item['kind'] == 'skill' else 'агент «%s» исчезнет' % item['name']
    print('Что изменится: %s.' % what)
    if item['kind'] == 'agent':
        print('Строку маршрута о нём в planner_rules.md убери правкой элемента base до влития: иначе планировщик будет звать агента, которого нет.')
    mr, branch = propose(g, 'remove-' + item['id'], 'Снять: %s' % item['name'], reason, what[0].upper() + what[1:] + '.', item['id'], lambda ref: leftovers(g, item, ref), left)
    s1 = put(a.id, state='opened', iid=mr['iid'], url=mr['web_url'], branch=branch, sha=mr.get('sha'), ci=None, preview=None,
             removing=reason, touches=sorted({item['name'], *agents}), prev=standing(cur))
    ok, why = check_opened(g, item, s1, is_live)
    print('\n' + merge_hint(a.id, s1) if ok else '\nВливать НЕЛЬЗЯ: %s.' % '; '.join(why))
    sys.exit(0 if ok else 1)


def unconfirmed(x):
    """Снятие влито, но сверка оборвалась: применил ли его инстанс, не известно."""
    return bool(x.get('removed')) and (not x.get('files_ok') or x.get('synced') is False)


def cmd_status(_):
    s = state()['items']
    names = {'opened': 'открыт MR', 'merged': 'влит', 'already': 'уже был', 'skipped': 'пропущен'}
    if state().get('merge_by_operator'):
        print('Влитие: у токена мастера нет права влития в ветку POC — кнопку Merge нажимает оператор.')
    old = {k: s[k] for k in c.old_rollout(s)}
    if old:
        print('Накат сделан прежней версией пакета, элементов: %d. Новый состав поверх него не ставится (CHANGES.md, запись 2026.12.22).' % len(old))
        for k, x in sorted(old.items()):
            print('%-18s %-10s %s' % (k, names.get(x.get('state'), x.get('state')), x.get('url', '')))
        return
    for i in ALL_ITEMS:
        x = s.get(i['id'], {}); st = x.get('state')
        extra = x.get('url', '')
        if st == 'skipped': extra = 'причина: %s' % x.get('reason', '') + ('  (снятие не подтверждено — выполни verify %s)' % i['id'] if unconfirmed(x) else '')
        if st == 'merged' and x.get('files_ok') is None: extra += '  (сверка не завершена — выполни verify %s)' % i['id']
        if st == 'merged' and x.get('synced') is False: extra += '  (инстанс не применил — выполни verify %s)' % i['id']
        ok_app, why_na = applicable(i)
        if not ok_app and not st:
            print('%-18s %-10s %s' % (i['id'], 'не нужно', why_na)); continue
        if st == 'opened' and x.get('prev'): extra += '  (%s; действует прежнее)' % ('снятие элемента' if x.get('removing') else 'правка стоящего элемента')
        print('%-18s %-10s %s' % (i['id'], names.get(st, 'не начат'), extra))
    for k in sorted(k for k, x in s.items() if k not in ITEMS and x.get('state') != 'skipped'):
        print('%-18s %-10s записи о нём в methodology/project/rollout.json больше нет. Верни её; снять элемент — remove %s --reason "…", потом убирай запись' % (k, names.get(s[k].get('state')), k))


def cmd_confirmations(_):
    import wizard_state
    wizard_state.consents(c.wizard())


def cmd_keep(a):
    """Перенос действующего навыка или агента с инстанса в ветку POC — как есть, по прямой просьбе оператора."""
    if not (a.confirmed_by or '').strip():
        sys.exit('нужен дословный ответ оператора о ЭТОМ навыке или агенте: --confirmed-by "..."')
    g = gitlab()
    # Откуда брать: то, что инстанс читает сейчас; если он уже на ветке POC — то, что читал до переключения.
    import source_switch
    cfg = (c.load_state('source_before.json') or {}).get('config') or {} if live() else source_switch.current(c.Gina())[0]
    if not cfg.get('project') or not cfg.get('branch'):
        sys.exit('не известно, откуда переносить: у инстанса не указаны репозиторий и ветка методологии (python3 scripts/source_switch.py show)')
    if cfg.get('branch') == g.branch and (cfg.get('project') or '').strip('/') == g.project:
        sys.exit('источник «до установки» не сохранён: инстанс уже читает ветку POC')
    folder = '%ss/%s' % (a.kind, a.name); pid = q((cfg['project'] or '').strip('/'))
    st, tree = g.call('GET', '/projects/%s/repository/tree?path=%s&ref=%s&recursive=true&per_page=100' % (pid, q(folder), q(cfg['branch'])))
    files = [x['path'] for x in (tree if st == 200 and isinstance(tree, list) else []) if x.get('type') == 'blob']
    if not files:
        sys.exit('в %s@%s нет каталога %s (HTTP %s) — проверь имя по выводу source_switch.py inventory' % (cfg['project'], cfg['branch'], folder, st))
    if len(files) > 25:
        sys.exit('в %s больше 25 файлов — такой перенос мастер не делает; обсуди с оператором' % folder)
    inline = {}
    for f in files:
        st, body = c.http('GET', g.base + '/projects/%s/repository/files/%s/raw?ref=%s' % (pid, q(f), q(cfg['branch'])), g.h, as_text=True)
        if st != 200:
            sys.exit('файл %s не читается: HTTP %s' % (f, st))
        inline[f] = body
    extra = c.load_state('rollout_extra.json', {'items': []}) or {'items': []}
    if any(x['kind'] == a.kind and x['name'] == a.name for x in extra['items']):
        sys.exit('%s уже перенесён: python3 scripts/mr_rollout.py plan' % folder)
    kid = 'K%d' % (len(extra['items']) + 1); what = 'навык' if a.kind == 'skill' else 'агент'
    extra['items'].append({'id': kid, 'kind': a.kind, 'name': a.name, 'slug': 'keep-%s-%s' % (a.kind, a.name), 'kept': True, 'depends': [], 'inline': inline,
                           'title': 'POC %s: перенос действующего %sа %s без изменений' % (kid, what, a.name),
                           'purpose': 'Оператор попросил сохранить %s «%s», который действует на инстансе сейчас. Текст взят из %s@%s как есть; мастер его не менял и не оценивал.'
                                      % (what + ('а' if a.kind == 'agent' else ''), a.name, cfg['project'], cfg['branch']),
                           'effect': 'В ветке POC появится %s %s; после переключения инстанса он останется включённым.' % (what, a.name)})
    c.save_state('rollout_extra.json', extra)
    c.confirm('перенос действующего %sа «%s» в ветку POC без изменений' % (what, a.name), a.confirmed_by)
    print('Добавлен элемент %s: %s (%d файлов). Дальше обычный цикл: diff %s → open %s → показать → merge %s.' % (kid, folder, len(inline), kid, kid, kid))
    if a.kind == 'agent':
        print('Агент ссылается на свои навыки: если их нет в ветке POC, open скажет, каких, — перенеси и их.')


def cmd_branches(a):
    g = gitlab(); names, page = [], 1
    while True:
        st, br = g.p('GET', '/repository/branches?search=%s&per_page=100&page=%d' % (q('^' + MANIFEST['branch_prefix']), page))
        got = [b['name'] for b in (br if st == 200 and isinstance(br, list) else []) if b['name'].startswith(MANIFEST['branch_prefix'])]
        names += got
        if st != 200 or not isinstance(br, list) or len(br) < 100: break
        page += 1
    opened = {x.get('branch') for x in state()['items'].values() if x.get('state') == 'opened'}
    stale = [n for n in names if n not in opened]
    print('Рабочие ветки мастера в репозитории: %d; из них по открытым MR: %d; оставшиеся от влитых и закрытых: %d' % (len(names), len(names) - len(stale), len(stale)))
    for n in stale: print('  ' + n)
    if not a.delete or not stale:
        return
    if not (a.confirmed_by or '').strip():
        sys.exit('удаление веток — по согласию оператора: --confirmed-by "..."')
    for n in stale:
        st, _ = g.p('DELETE', '/repository/branches/' + q(n)); print('  %s: %s' % (n, 'удалена' if st < 300 else 'не удалена (HTTP %s)' % st))
    c.confirm('удаление рабочих веток мастера (%d) в репозитории методологии' % len(stale), a.confirmed_by)


def cmd_preview_branch(a):
    pv = preview(a.branch)
    if pv.get('owner_only'):
        print(pv['help']); print('Для пути (2): в интерфейсе (%s) в поле «Ветка» вписать %s и нажать «Проверить без применения»; «Сохранить» не нажимать.' % (c.UI_ENGINES, a.branch)); sys.exit(1)
    print('Предпросмотр ветки %s: %s' % (a.branch, 'прошёл' if pv.get('ok') else 'НЕ ПРОШЁЛ: %s' % pv.get('error')))
    print('  коммит %s; изменится на инстансе: %s' % ((pv.get('sha') or '')[:8], ', '.join('%s %s' % (x.get('kind'), x.get('name')) for x in pv.get('items') or []) or 'ничего'))
    print('  сводка: %s' % json.dumps(pv.get('changes'), ensure_ascii=False))
    sys.exit(0 if pv.get('ok') else 1)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest='cmd', required=True)
    for n in ('plan', 'status', 'confirmations'):
        sub.add_parser(n)
    sub.add_parser('allow-open').add_argument('--confirmed-by', default='')
    sub.add_parser('preview-branch').add_argument('branch')
    p = sub.add_parser('keep'); p.add_argument('kind', choices=['skill', 'agent']); p.add_argument('name'); p.add_argument('--confirmed-by', default='')
    p = sub.add_parser('branches'); p.add_argument('--delete', action='store_true'); p.add_argument('--confirmed-by', default='')
    for name in ('render', 'diff', 'open', 'verify', 'merge', 'skip', 'remove'):
        p = sub.add_parser(name); p.add_argument('id', choices=sorted(ITEMS) + (['all'] if name == 'verify' else []))
        if name == 'open': p.add_argument('--replace-confirmed-by', default=''); p.add_argument('--why', default='')
        if name == 'verify': p.add_argument('--preview-by-operator', default='')
        if name == 'merge': p.add_argument('--confirmed-by', default='')
        if name in ('skip', 'remove'): p.add_argument('--reason', default='')
        if name == 'skip': p.add_argument('--dry-run', action='store_true')
    a = ap.parse_args()
    foreign = c.old_rollout(state()['items'])
    if foreign and a.cmd not in ('confirmations', 'branches', 'status', 'preview-branch', 'render'):
        sys.exit('Накат в ветку «%s» начат прежней версией пакета (элементов с прежними номерами: %d). С версии 2026.12.22 состав методологии другой, '
                 'поверх прежнего он не ставится.\nПорядок перехода — в CHANGES.md, запись 2026.12.22: новая ветка POC и накат заново (базовый цикл и особенности проекта). '
                 'Прежняя ветка остаётся, работающий инстанс до переключения не меняется.' % (c.settings().get('poc_branch'), len(foreign)))
    try:
        {'plan': cmd_plan, 'allow-open': cmd_allow_open, 'diff': cmd_diff, 'open': cmd_open, 'verify': cmd_verify, 'merge': cmd_merge,
         'skip': cmd_skip, 'remove': cmd_remove, 'status': cmd_status, 'confirmations': cmd_confirmations, 'preview-branch': cmd_preview_branch,
         'keep': cmd_keep, 'branches': cmd_branches, 'render': cmd_render}[a.cmd](a)
    except RuntimeError as e:                    # GitLab не отдал файл или дерево ветки
        sys.exit('%s. Повтори команду.' % e)
