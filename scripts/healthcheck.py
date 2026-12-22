#!/usr/bin/env python3
"""Шаг 6 мастера: итоговая проверка после установки. Ничего не меняет.

Запуск: python3 scripts/healthcheck.py
Проверяет: доступы (как на шаге 1), поды инстанса, прокси GitLab и Jira изнутри пространства, какую ветку читает
инстанс, каталог инстанса против элементов POC, сторожа инстанса, стенды продукта.

Статусы: OK — работает; WARN — работает с оговоркой или не проверено; MISS — не ставилось / не задано по решению
оператора; FAIL — должно работать, но не работает. Код возврата 1, если есть FAIL.
"""
import json, os, subprocess, sys, time, urllib.parse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c
import mr_rollout

R = []
def add(group, name, status, note=''):
    R.append({'group': group, 'check': name, 'status': status, 'note': note})

# 1. доступы — тем же скриптом, что на шаге 1
subprocess.run([sys.executable, os.path.join(c.PACK, 'scripts', 'access_check.py'), '--json'], capture_output=True)
for r in c.load_state('access_check.json', []):
    add('доступы: ' + r['group'], r['check'], r['status'], r['note'])

# 2. поды
rc, out, err = c.kubectl(['get', 'pods', '-o', 'json'])
if rc == 0:
    for p in json.loads(out)['items']:
        if p['status'].get('phase') == 'Succeeded':
            continue
        cs = p['status'].get('containerStatuses') or []
        ok = p['status'].get('phase') == 'Running' and cs and all(x.get('ready') for x in cs)
        add('поды', p['metadata']['name'], 'OK' if ok else 'FAIL', '%s, рестартов %d' % (p['status'].get('phase'), sum(x.get('restartCount', 0) for x in cs)))
else:
    add('поды', 'чтение', 'FAIL', (err or out).strip()[:160])

# 3. прокси изнутри пространства (так ходят агенты Gina) — нужен exec
probe = r'''
const L="http://localhost:8080";const out={};
(async()=>{for(const [k,p] of [["usage","/api/adapters/binding-usage"],["gitlab","/gitlab/api/v4/user"],["jira","/jira/rest/api/2/myself"],["skills","/api/catalog/skills"],["agents","/api/catalog/agents"]]){
 try{const r=await fetch(L+p);const t=await r.text();let j=null;try{j=JSON.parse(t)}catch{};
  if(k=="usage")out[k]={status:r.status,items:(j&&j.items||[]).map(x=>({name:x.display_name,state:x.state,direction:x.direction}))};
  else if(k=="gitlab")out[k]={status:r.status,user:j&&j.username};
  else if(k=="jira")out[k]={status:r.status,user:j&&j.name};
  else{const a=Array.isArray(j)?j:(j&&(j.items||j.skills||j.agents));out[k]={status:r.status,names:(r.status==200&&Array.isArray(a))?a.filter(x=>x.enabled!==false).map(x=>x.name):null}}
 }catch(e){out[k]={status:0,error:String(e.message)}}}
// Побудка дел по окончании сборки встроена в ядро с 1.8.2; своего адреса у неё нет — смотрим, есть ли её файл рядом с остальными файлами ядра.
try{const fs=require("fs");const dirs=["packages/core/src/runtime","packages/core/dist/runtime"].filter(d=>fs.existsSync(d));
 out.build_watch={known:dirs.length>0,found:dirs.some(d=>fs.readdirSync(d).some(f=>f.startsWith("build-watch.")))}}catch(e){out.build_watch={known:false}}
console.log(JSON.stringify(out))})()'''
rc, out, err = c.kubectl(['exec', 'deploy/gina-evd', '--', 'node', '-e', probe], timeout=90)
inside = {}
if rc == 0:
    try:
        inside = json.loads(out.strip().splitlines()[-1])
    except Exception:
        add('прокси Gina', 'разбор ответа', 'WARN', 'ответ пода не разобран — не проверено')
else:
    add('прокси Gina', 'проверка изнутри пространства', 'WARN', 'нет права exec или под недоступен — прокси к внешним системам и каналы общения НЕ проверены')
if inside:
    g, j = inside.get('gitlab', {}), inside.get('jira', {})
    for key, title, d in (('gitlab', 'GitLab без токена', g), ('jira', 'Jira без токена', j)):
        if not c.feature(key):
            add('прокси Gina', title, 'MISS', 'к этому проекту не применимо: признак %s выключен на шаге 3' % key)
    if c.feature('gitlab'): add('прокси Gina', 'GitLab без токена', 'OK' if g.get('status') == 200 else 'FAIL', 'пользователь %s' % g.get('user') if g.get('status') == 200 else 'HTTP %s' % g.get('status'))
    if c.feature('jira'): add('прокси Gina', 'Jira без токена', 'OK' if j.get('status') == 200 else 'FAIL', 'пользователь %s' % j.get('user') if j.get('status') == 200 else 'HTTP %s' % j.get('status'))
    bw = inside.get('build_watch') or {}
    if c.feature('gitlab') and not c.old_rollout((c.load_state('rollout.json') or {}).get('items', {})):   # прежний накат будит дела своим регламентом
        add('инстанс', 'побудка дел по окончании сборки', 'OK' if bw.get('found') else 'WARN', 'встроена в ядро' if bw.get('found') else
            'в ядре её нет (нужно 1.8.2 или новее): дело, которое ждёт долгую сборку, само не проснётся. Допиши в навык project строку «Побудки по сборке нет»' if bw.get('known') else
            'не определено: устройство образа ядра незнакомое. Нужно ядро 1.8.2 или новее — уточни версию у владельца инстанса')
    convo = [x for x in inside.get('usage', {}).get('items', []) if x.get('direction') == 'conversation']
    add('прокси Gina', 'каналы общения', 'OK' if convo else 'WARN', ', '.join(x['name'] for x in convo)[:140] or 'привязок разговоров нет: просьбы из чата до агентов не дойдут')

# 3а. подключения, созданные мастером на шаге 2
for x in (c.load_state('adapters.json', {'items': []}) or {}).get('items', []):
    try:
        (s1, d1), (s2, d2) = c.core_call([{'path': '/api/adapters/instances/%s' % x['instance_id']},
                                          {'path': '/api/adapters/instances/%s/healthcheck' % x['instance_id']}])
    except Exception:
        add('подключения', x['name'], 'WARN', 'нет права exec или под недоступен — не проверено'); continue
    hc = (d2 or {}).get('healthcheck') if isinstance(d2, dict) else None
    if s1 != 200 or not isinstance(d1, dict) or d1.get('state') != 'active':
        add('подключения', x['name'], 'FAIL', 'создано мастером, но сейчас не действует (состояние: %s)' % (d1.get('state') if isinstance(d1, dict) else 'HTTP %s' % s1))
    elif not hc:
        add('подключения', x['name'], 'WARN', 'действует; проверка связи не запускалась — python3 scripts/adapter_setup.py check')
    else:
        add('подключения', x['name'], 'OK' if hc.get('status') == 'healthy' else 'FAIL' if hc.get('status') == 'unhealthy' else 'WARN',
            '%s (%s), проверено %s; адрес для агентов: %s' % (hc.get('status'), hc.get('message'), str(hc.get('checked_at'))[:16], x.get('address')))

# 3б. есть ли агентам чем работать (код, задачи, канал общения)
rd = c.load_state('readiness.json')
if rd:
    for x in rd.get('blocking') or []:
        add('готовность', 'агентам есть чем работать', 'FAIL', x)
    for x in rd.get('limits') or []:
        add('готовность', 'ограничение', 'WARN', x)
    if not rd.get('blocking') and not rd.get('limits'):
        add('готовность', 'агентам есть чем работать', 'OK', 'код, задачи и канал общения подключены (снято %s)' % str(rd.get('ts'))[:16])
else:
    add('готовность', 'агентам есть чем работать', 'WARN', 'не проверялось — python3 scripts/adapter_setup.py readiness')

# 4. какую ветку читает инстанс
is_live = None        # None — узнать не удалось
try:
    gi = c.Gina(); st, ps = gi.call('GET', '/api/prompt-source')
    cfg, status = ((ps.get('config') or {}), (ps.get('status') or {})) if st == 200 and isinstance(ps, dict) else ({}, {})
    s = c.settings()
    if st == 200: is_live = mr_rollout.live()
    if st != 200:
        add('инстанс', 'источник промптов', 'FAIL', 'не читается: HTTP %s' % st)
    elif is_live:
        add('инстанс', 'читает ветку POC', 'OK' if status.get('state') == 'ok' else 'FAIL', '%s@%s, состояние %s, коммит %s%s' % (
            cfg.get('project'), cfg.get('branch'), status.get('state'), (status.get('sha') or '')[:8], ', ошибка: %s' % status.get('error') if status.get('error') else ''))
    else:
        add('инстанс', 'читает ветку POC', 'MISS', 'НЕТ: инстанс читает %s@%s. Методология POC лежит в ветке «%s» и на работу агентов не влияет, пока источник не переключён'
            % (cfg.get('project'), cfg.get('branch'), s.get('poc_branch')))
except SystemExit as e:
    add('инстанс', 'источник промптов', 'FAIL', str(e)[:400])

# 5. элементы POC: ветка и каталог
manifest = c.rollout()
manifest['items'] = manifest['items'] + (c.load_state('rollout_extra.json', {'items': []}) or {'items': []})['items']   # перенесённое с инстанса
rollout = (c.load_state('rollout.json', {'items': {}}))['items']
skills, agents = (inside.get('skills') or {}).get('names'), (inside.get('agents') or {}).get('names')
if skills is None or agents is None:        # запасной путь — внешний API с токеном из gina.env
    try:
        gi = c.Gina()
        for kind in ('skills', 'agents'):
            st, d = gi.call('GET', '/api/catalog/' + kind)
            a = d if isinstance(d, list) else ((d.get('items') or d.get(kind)) if isinstance(d, dict) else None)
            names = [x.get('name') for x in a if x.get('enabled') is not False] if st == 200 and isinstance(a, list) else None
            if kind == 'skills' and skills is None: skills = names
            if kind == 'agents' and agents is None: agents = names
    except SystemExit:
        pass
old = c.old_rollout(rollout)
for k in sorted(k for k, x in rollout.items() if k not in old and k not in {i['id'] for i in manifest['items']} and x.get('state') != 'skipped'):
    add('методология', k, 'WARN', 'стоит в ветке POC, а записи о нём в methodology/project/rollout.json нет — верни запись; снять элемент: mr_rollout.py remove %s' % k)
if old:
    add('методология', 'накат прежней версией пакета', 'WARN', 'элементов: %d. Он действует как действовал; дела, ждущие сборку, будит регламент «СТОРОЖ СБОРКИ» — он должен оставаться включённым. Новый состав ставится в новую ветку — CHANGES.md, запись 2026.12.22' % len(old))
for i in [] if old else manifest['items']:
    x = rollout.get(i['id'], {}); st = x.get('state'); label = i['title'] if i['id'] != 'base' else 'базовый цикл'
    if i.get('feature') and not c.feature(i['feature']) and st is None:
        add('методология', label, 'MISS', 'к этому проекту не применимо: ' + (((c.settings().get('features') or {}).get(i['feature']) or {}).get('reason') or 'признак не включён')); continue
    if i.get('feature') and not c.feature(i['feature']) and st in ('merged', 'already'):
        still = not is_live or skills is None or i['name'] in skills
        add('методология', label, 'WARN' if still else 'MISS', 'признак выключен, а навык ещё стоит — сними его: mr_rollout.py remove %s --reason "…"' % i['id'] if still else 'признак выключен, навык снят'); continue
    if mr_rollout.unconfirmed(x):
        add('методология', label, 'WARN', 'снятие влито, но не подтверждено, что инстанс его применил — mr_rollout.py verify %s' % i['id']); continue
    if st == 'skipped':
        add('методология', label, 'MISS', 'пропущено по решению оператора: ' + x.get('reason', '')); continue
    if st is None:
        add('методология', label, 'MISS', 'не ставилось (накат до этого элемента не дошёл)'); continue
    if st == 'opened':
        add('методология', label, 'WARN', '%s, но не влит: %s' % ('стоит прежний текст; merge request с изменением открыт' if x.get('prev') else 'merge request открыт', x.get('url', ''))); continue
    try:                                     # сверяем с веткой сейчас: в журнале — итог последнего verify, а изменение могли откатить в GitLab
        x['files_ok'] = all(k == 'same' for _, k, _, _ in mr_rollout.compare(mr_rollout.gitlab(), i))
    except (Exception, SystemExit) as e:
        add('методология', label, 'WARN', 'сверить с веткой POC не удалось: %s' % str(e)[:160]); continue
    if x.get('files_ok') is False:
        add('методология', label, 'FAIL', 'влито, но файлы в ветке POC не совпадают с пакетом. Пакет обновили — проведи элемент заново (mr_rollout.py plan, diff %s); изменение откатили в GitLab — верни прежний текст и в пакете (HANDOFF.md, «Откатить изменение»)' % i['id']); continue
    if is_live is None:
        add('методология', label, 'WARN', 'в ветке POC; действует ли на инстансе — не проверено: источник промптов не читается'); continue
    if not is_live:
        add('методология', label, 'OK' if x.get('files_ok') else 'WARN', 'в ветке POC%s; на инстансе не действует (источник не переключён)' % ('' if x.get('files_ok') else ', сверка не завершена — verify %s' % i['id'])); continue
    if x.get('synced') is False:
        add('методология', label, 'FAIL', 'инстанс не применил: %s' % x.get('sync_note', '')); continue
    want = {'agents': [], 'skills': []}
    if i['kind'] == 'base': want = mr_rollout.base_names()
    else: want[i['kind'] + 's'] = [i['name']]
    if (want['agents'] and agents is None) or (want['skills'] and skills is None):
        add('методология', label, 'WARN', 'в ветке POC; каталог инстанса не читается — наличие на инстансе не проверено'); continue
    lost = [n for n in want['agents'] if n not in (agents or [])] + [n for n in want['skills'] if n not in (skills or [])]
    add('методология', label, 'FAIL' if lost else 'OK', ('влито, но в каталоге инстанса нет: %s — см. source_switch.py show' % ', '.join(lost)) if lost else 'в каталоге инстанса')

# 5а. автотесты: видят ли агенты репозиторий и чем кончился пробный прогон нового
s = c.settings(); auto = c.load_state('autotests.json') or {}
if c.feature('autotest_repo'):
    for w in [x.strip().partition('#')[0].strip('/') for x in (s.get('autotest_repos') or '').split(',') if x.strip()]:
        try:
            st, _ = c.core_call([{'path': '/%s/api/v4/projects/%s' % ((s.get('autotest_gitlab') or 'gitlab').strip('/'), urllib.parse.quote(w, safe=''))}])[0]
            add('автотесты', 'репозиторий ' + w, 'OK' if st == 200 else 'FAIL', 'учётная запись агентов его видит' if st == 200 else 'учётная запись агентов его не видит: HTTP %s' % st)
        except Exception:
            add('автотесты', 'репозиторий ' + w, 'WARN', 'нет права exec или под недоступен — не проверено')
else:
    add('автотесты', 'репозиторий автотестов', 'MISS', ((s.get('features') or {}).get('autotest_repo') or {}).get('reason') or 'не разбирались — wizard/3a-autotests.md')
if auto.get('id'):
    run = auto.get('run') or {}
    add('автотесты', 'пробный прогон', 'OK' if run.get('status') == 'success' else 'WARN',
        'прошёл %s' % str(run.get('ts'))[:16] if run.get('status') == 'success' else '%s — autotest_repo.py check' % (run.get('cause') or run.get('status') or 'не запускался'))

# 6. сторож инстанса
sp = os.path.join(c.PACK, 'watcher', 'state.json')
plan = c.load_state('watcher.json', {})
def age_min(ts):
    return (time.time() - time.mktime(time.strptime(ts[:19], '%Y-%m-%dT%H:%M:%S')) + time.timezone) / 60
if os.path.exists(sp):
    s = json.load(open(sp)); last, cron = s.get('last_run') or '', s.get('last_cron_run') or ''
    add('сторож инстанса', 'последний запуск', 'OK', '%s UTC (%.0f мин назад), открытых тревог: %d, ждёт отправки: %d' % (last[:16], age_min(last), len(s.get('open') or {}), len(s.get('outbox') or [])))
    limit = (int(plan.get('interval_minutes') or 60)) * 2
    if not plan.get('schedule'):
        add('сторож инстанса', 'расписание', 'MISS', 'расписание не установлено%s' % ((': ' + plan['schedule_note']) if plan.get('schedule_note') else ' (шаг 8)'))
    elif not cron or (plan.get('schedule_installed_at') and cron[:19] <= plan['schedule_installed_at'][:19]):
        add('сторож инстанса', 'расписание', 'WARN', 'установлено («%s»), но по расписанию сторож ещё ни разу не запускался — проверь после первого срабатывания' % plan['schedule'][:60])
    else:
        add('сторож инстанса', 'расписание', 'OK' if age_min(cron) < limit else 'FAIL', 'последний запуск по расписанию %s UTC (%.0f мин назад)' % (cron[:16], age_min(cron)))
else:
    add('сторож инстанса', 'последний запуск', 'FAIL', 'сторож ещё ни разу не запускался')

# 7. стенды продукта (справочно)
cfgp = os.path.join(c.PACK, 'watcher', 'config.json')
for u in (json.load(open(cfgp, encoding='utf-8')).get('urls', []) if os.path.exists(cfgp) else []):
    st, _ = c.http('GET', u['url'], timeout=15, as_text=True)
    up = st in (200, 301, 302, 401, 403)
    add('стенды продукта', u['name'], 'OK' if up else 'WARN', 'HTTP %s%s' % (st or 'нет связи', ' — отвечает' + (', требует вход' if st in (401, 403) else '') if up else (' — приложение не развёрнуто' if st == 503 else '')))

c.save_state('healthcheck.json', {'ts': c.now(), 'results': R})
for r in R:
    print('%-5s %-24s %-58s %s' % (r['status'], r['group'][:24], r['check'][:58], r['note']))
n = {k: sum(1 for r in R if r['status'] == k) for k in ('OK', 'WARN', 'MISS', 'FAIL')}
print('\nИтог: работает %(OK)d, с оговоркой или не проверено %(WARN)d, не ставилось / не задано %(MISS)d, не работает %(FAIL)d' % n)
sys.exit(1 if n['FAIL'] else 0)
