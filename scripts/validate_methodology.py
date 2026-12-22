#!/usr/bin/env python3
"""Локальная проверка методологии до открытия merge request-ов: структура и пределы ядра Gina, нейтральность базового цикла,
навыки, составленные мастером. Окончательную проверку делает предпросмотр на инстансе.

Запуск: python3 scripts/validate_methodology.py   (0 — в порядке, 1 — ошибки, 2 — замечания к составленным навыкам)
"""
import json, os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c, mr_rollout as R

NAME = re.compile(r'^[a-z](?:[a-z0-9-]{0,62}[a-z0-9])?$')
# Только тексты. Модель, пределы ходов, таймауты и способ выдачи навыков база не называет: чего в ветке нет, ядро не трогает.
ROLE_KEYS = {'feature-lead': {'planner_base_prompt', 'planner_rules', 'planner_prompt_composition', 'planner_reminder_instructions'},
             'worker': {'worker_base_prompt', 'worker_rules'},
             'delivery-lead': {'facilitator_prompt', 'facilitator_rules', 'supervisor_rules', 'waiting_reminder_prompt'},
             'dispatcher': {'chooser_prompt', 'chooser_rules', 'router_rules'}}
# Базовый цикл ставится на любой проект: слов, привязывающих его к хостингу, трекеру, мессенджеру, стеку или площадке, в нём быть не должно.
BOUND = re.compile(r'gitlab|github|jira|yandex|mattermost|telegram|merge request|pull request|пайплайн|docker|kubernetes|\bпод(?:а|у|ом|ы|ов)\b|namespace|npm|pip\b|python|java|react|django|frontend|backend|фронтенд|бэкенд|playwright|pytest|selenium|cypress|\{\{|\[если', re.I)
# Навыки написания автотестов — отдельный пул: они есть у одного агента и ни у кого больше.
POOL, POOL_OWNER = {'autotests', 'test-design', 'autotest-repo'}, 'autotest-developer'
P, W, pending = [], [], []


def js(path):
    try:
        return json.load(open(path, encoding='utf-8'))
    except Exception as e:
        P.append('%s: не JSON (%s)' % (os.path.relpath(path, c.PACK), e)); return {}


def ln(s):  # длина как в JS: единицы UTF-16
    return len(s.strip().encode('utf-16-le')) // 2


def read(f):
    return open(os.path.join(c.PACK, f), encoding='utf-8').read()


skills, agents = set(), set()
for item in R.MANIFEST['items']:
    if not R.applicable(item)[0]:
        continue
    files = {R.repo_path(f): f for f in item['files']}
    if item.get('generated'):
        md = [f for f in item['files'] if f.endswith('.md')][0]
        if not os.path.exists(os.path.join(c.PACK, md)) or 'ЗАПОЛНИ' in read(md):
            pending.append(item['name']); skills.add(item['name']); continue
    for path, f in files.items():
        if not os.path.exists(os.path.join(c.PACK, f)):
            P.append('ROLLOUT.json: нет файла ' + f); continue
        kind, name = path.split('/')[0], path.split('/')[1]
        if item['id'] == 'base':
            for m in BOUND.finditer(read(f)):
                P.append('%s: «%s» — базовый цикл не должен зависеть от проекта, хостинга или стека; место этому в навыке проекта или подключения' % (path, m.group(0)))
        if path.endswith('.md'):
            if not 0 < ln(read(f)) <= 100000: P.append('%s: пусто или длиннее 100000 знаков' % path)
            continue
        m = js(os.path.join(c.PACK, f))
        if kind in ('skills', 'agents'):
            limit = 1000 if kind == 'skills' else 4000
            if m.get('name') != name or not NAME.match(name): P.append('%s: имя папки и name должны совпадать' % path)
            if not 0 < ln(m.get('description') or '') <= limit: P.append('%s: описание пустое или длиннее %d знаков' % (path, limit))
            (skills if kind == 'skills' else agents).add(name)
            if kind == 'agents' and not (m.get('limits') or {}).get('max_turns'):
                P.append('%s: не задан limits.max_turns — ядро обрежет заход на 30 вызовах' % path)
        elif kind == 'roles':
            if name not in ROLE_KEYS or m.get('role') != name: P.append('%s: неизвестная роль' % path); continue
            got = {k.get('key') for k in m.get('keys') or []}
            for k in got - ROLE_KEYS[name]: P.append('%s: неизвестный ключ %s' % (path, k))
            # Ключ, которого нет в файле, ядро оставляет прежним: на свежем анклаве это чужая инструкция на сотню килобайт.
            for k in ROLE_KEYS[name] - got: P.append('%s: ключ %s не назван — на инстансе останется прежнее значение; задай его или поставь "present": false' % (path, k))
            for k in m.get('keys') or []:
                if k.get('present') and 'roles/%s/%s' % (name, k.get('file')) not in files: P.append('%s: нет файла %s' % (path, k.get('file')))
listed = {f for i in R.MANIFEST['items'] for f in i['files']}
for layer in ('base', 'modules', 'project'):
    for d, _, fs in os.walk(os.path.join(c.PACK, 'methodology', layer)):
        for f in fs:
            rel = os.path.relpath(os.path.join(d, f), c.PACK)
            if rel not in listed and rel != 'methodology/project/rollout.json': P.append('файл не входит ни в один элемент наката (ROLLOUT.json, project/rollout.json): ' + rel)
ids = [i['id'] for i in R.MANIFEST['items']]
for i in R.MANIFEST['items']:
    for dep in i.get('depends', []):
        if dep not in ids or ids.index(dep) >= ids.index(i['id']): P.append('ROLLOUT.json: элемент %s зависит от %s, который идёт не раньше' % (i['id'], dep))
    for a in i.get('agents') or []:
        if a not in agents: P.append('ROLLOUT.json: элемент %s дописывает навык агенту %s, которого нет в базовом цикле' % (i['id'], a))
for f in R.BASE_FILES.values():
    if f.endswith('agent.json'):
        for s in js(os.path.join(c.PACK, f)).get('skills') or []:
            if s not in skills: P.append('%s: навыка %s нет в базовом цикле' % (f, s))
            if s in POOL and '/%s/' % POOL_OWNER not in f: P.append('%s: навык %s — только для %s' % (f, s, POOL_OWNER))
for i in R.MANIFEST['items']:
    if i['name'] in POOL and i.get('agents') != [POOL_OWNER]: P.append('ROLLOUT.json: навык %s — только для %s' % (i['name'], POOL_OWNER))

# Навыки, составленные мастером: то, что агентам Gina читать нельзя или бессмысленно.
for item in R.MANIFEST['items']:
    md = item['files'][-1]
    if not item.get('generated') or not R.applicable(item)[0] or item['name'] in pending:
        continue
    txt = R.render(read(md)); name = item['name']; low = txt.lower()
    for word in ('мастер установки', 'мастером установки', 'оператор', 'при установке'):
        if word in low: W.append('%s: слово «%s» агентам Gina ничего не говорит — замени («команда», «не назначен») или убери' % (name, word))
    if re.search(r'\[/?если|\{если', low): W.append('%s: осталась метка условного текста прежней версии ([если:…]) — оставь нужный вариант обычным текстом' % name)
    for gone in ('sdlc-workflow', 'development-and-testing', 'team-communication', 'build-watch'):
        if gone in low: W.append('%s: ссылка на навык %s, которого в пакете больше нет, — убери' % (name, gone))
    if name == 'project':
        if not c.feature('jira') and 'Разрешённые агентам переходы' in txt: W.append('project: трекер не подключён, а в тексте есть переходы статусов — замени раздел «Задачи» строкой из его пометки')
        if not c.feature('gitlab') and 'Имя рабочей ветки' in txt: W.append('project: хостинг кода не подключён, а в тексте есть правило веток — убери раздел «Как предложить изменение»')
    if name == 'project':
        section = (re.search(r'^## Автотесты\s*\n(.*?)(?=^## |\Z)', txt, re.M | re.S) or [None, ''])[1]
        if not section.strip() or c.feature('autotest_repo') == ('Автотестов нет' in section):
            W.append('project: раздел «Автотесты» %s — wizard/3a-autotests.md' % ('пуст или убран: агенты решат, что автотестов нет' if not section.strip() else 'не совпадает с признаком autotest_repo'))
    if '{{' in txt: W.append('%s: осталась неизвестная подстановка %s' % (name, re.search(r'\{\{[^}]*\}?\}?', txt).group(0)))
    if re.search(r'запроси[^.\n]{0,60}(учётн|парол|логин|токен)', low):
        W.append('%s: текст велит агенту запрашивать учётные данные — убери: ключи подставляет платформа' % name)
    if any(re.search(r'127\.0\.0\.1|localhost', x) and not re.search(r'не проверен', x) for x in txt.split('\n')):
        W.append('%s: адрес с 127.0.0.1 или localhost из машины агента может не открыться — запиши адрес, видимый из кластера, либо допиши «из машины агента не проверено»' % name)
    if ln(txt) > 12000:
        W.append('%s: длиннее двух экранов (%d знаков) — сократи до главного и ссылок на источники' % (name, ln(txt)))

P = list(dict.fromkeys(P))
if P:
    print('\n'.join(P + ['замечание — ' + x for x in W])); sys.exit(1)
size = sum(ln(read(f)) for f in R.MANIFEST['items'][0]['files'] if f.endswith('.md'))
print('OK: агентов %d; правила и инструкции базового цикла — %d знаков; элементов наката, применимых к проекту, — %d' % (len(agents), size, sum(1 for i in R.MANIFEST['items'] if R.applicable(i)[0])))
if pending: print('Ещё не составлены мастером (шаг 3): %s' % ', '.join(pending))
print('Включённые признаки: %s' % (', '.join(f for f in R.MANIFEST['features'] if c.feature(f)) or 'нет'))
if W:
    print('ЗАМЕЧАНИЯ К СОСТАВЛЕННЫМ НАВЫКАМ (исправь до показа оператору; повтори проверку):')
    for x in W: print('  - ' + x)
    sys.exit(2)
