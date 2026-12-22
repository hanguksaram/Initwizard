#!/usr/bin/env python3
"""Переключение инстанса Gina на ветку POC (и обратно).

Инстанс применяет методологию из одной ветки одного репозитория — это его «источник промптов».
Пока источник смотрит на прежнюю ветку, всё, что влито в ветку POC, на работу агентов не влияет.
Переключение — момент, когда POC начинает действовать: каталог инстанса приводится к содержимому ветки POC,
а агенты и навыки, которых в ветке нет, ВЫКЛЮЧАЮТСЯ.

  python3 scripts/source_switch.py show                                  — что инстанс читает сейчас
  python3 scripts/source_switch.py inventory                             — что включено на инстансе сейчас и что с этим станет после
                                                                           переключения (до наката; ничего не меняет)
  python3 scripts/source_switch.py preview                               — что изменится при переключении (ничего не применяет)
  python3 scripts/source_switch.py switch --confirmed-by "<ответ оператора>"
  python3 scripts/source_switch.py rollback --confirmed-by "<ответ оператора>"   — вернуть прежний источник
"""
import argparse, json, os, re, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c


def current(gi):
    st, ps = gi.call('GET', '/api/prompt-source')
    if st != 200 or not isinstance(ps, dict):
        sys.exit('GET /api/prompt-source → %s: нужен действующий персональный токен API в gina.env (право чтения «Промпты, исполнители и навыки») либо вход из gina-ui.env' % st)
    return ps.get('config') or {}, ps.get('status') or {}


def target(cfg):
    s = c.settings()
    if not s.get('poc_branch') or not s.get('methodology_project'):
        sys.exit('в журнале нет ветки POC или репозитория — сначала scripts/branch_setup.py create')
    t = dict(cfg); t.update({'mode': 'git', 'project': s['methodology_project'], 'branch': s['poc_branch']})
    return t


def is_live():
    """True, если инстанс уже читает ветку POC. Источник не читается — останавливаемся: «не знаю» нельзя выдавать за «не переключён»."""
    cfg, _ = current(c.Gina()); s = c.settings()
    return cfg.get('mode') == 'git' and (cfg.get('project') or '').strip('/') == (s.get('methodology_project') or '').strip('/') and cfg.get('branch') == s.get('poc_branch')


def arr_of(d, *keys):
    """Список из ответа ядра: сам ответ либо значение одного из ключей (пустой список — тоже список)."""
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        for k in keys:
            if isinstance(d.get(k), list):
                return d[k]
    return None


def catalog_now(gi):
    """({'skills': {имя: описание}, 'agents': {…}}, '') — что включено в каталоге инстанса сейчас; (None, причина), если не читается."""
    out = {}
    for kind in ('skills', 'agents'):
        st, d = gi.call('GET', '/api/catalog/' + kind)
        arr = arr_of(d, 'items', kind)
        if st != 200 or not isinstance(arr, list):
            return None, 'GET /api/catalog/%s → HTTP %s' % (kind, st)
        out[kind] = {x['name']: ' '.join(str(x.get('description') or '').split()) for x in arr if isinstance(x, dict) and x.get('name') and x.get('enabled') is not False}
    return out, ''


def branch_names(g, ref):
    """{'skills': [имена], 'agents': [имена]} — что лежит в ветке репозитория методологии."""
    out = {}
    for kind in ('skills', 'agents'):
        names, page = [], 1
        while True:
            st, t = g.p('GET', '/repository/tree?path=%s&ref=%s&per_page=100&page=%d' % (kind, c.urllib.parse.quote(ref, safe=''), page))
            if st == 404:
                break
            if st != 200 or not isinstance(t, list):
                raise RuntimeError('дерево ветки %s не читается: HTTP %s' % (ref, st))
            names += [x['name'] for x in t if x.get('type') == 'tree']
            if len(t) < 100:
                break
            page += 1
        out[kind] = sorted(names)
    return out


def references(gi, skills):
    """Кто на инстансе пользуется навыками из списка: профили ботов и регламенты. ([(кто, навык)], [что прочитать не удалось])."""
    found, unread = [], []
    st, d = gi.call('GET', '/api/bots/profiles')
    arr = arr_of(d, 'items', 'profiles')
    if st == 200 and isinstance(arr, list):
        for p in arr:
            if not isinstance(p, dict) or p.get('enabled') is False or p.get('archived_at'):
                continue
            for s in p.get('static_skills') or p.get('skills') or []:
                n = s.get('name') if isinstance(s, dict) else s
                if n in skills:
                    found.append(('профиль бота «%s»' % (p.get('display_name') or p.get('name')), n))
    else:
        unread.append('профили ботов (HTTP %s)' % st)
    st, d = gi.call('GET', '/api/automations')
    arr = arr_of(d, 'items', 'automations')
    if st == 200 and isinstance(arr, list):
        for a in arr:
            for n in (a.get('dispatch_skills') or []) if isinstance(a, dict) and a.get('state') != 'retired' else []:
                if n in skills:
                    found.append(('расписание «%s»' % a.get('name'), n))
    else:
        unread.append('расписания (HTTP %s)' % st)
    return found, unread


def planned():
    """Навыки и агенты, которые накат поставит в ветку POC (применимые элементы и перенесённые по просьбе оператора)."""
    import mr_rollout as r
    out = {'skills': [], 'agents': []}
    for i in r.ALL_ITEMS:
        if i['id'] == 'base':
            out['agents'] += sorted({r.repo_path(f).split('/')[1] for f in i['files'] if r.repo_path(f).startswith('agents/')}); out['skills'].append('project')
        elif i['kind'] in ('skill', 'agent') and i['name'] != 'project' and r.applicable(i)[0] and r.state()['items'].get(i['id'], {}).get('state') != 'skipped':
            out[i['kind'] + 's'].append(i['name'])
    return out


def orphan_schedules(gi, agents):
    """Включённые расписания инстанса, которые отдают работу агенту, выключаемому переключением. Ядро их само не остановит."""
    st, d = gi.call('GET', '/api/automations')
    arr = arr_of(d, 'items', 'automations') if st == 200 else None
    return ['ВНИМАНИЕ: расписание «%s» включено и отдаёт работу агенту %s, которого после переключения не будет. Попроси оператора выключить его '
            'в интерфейсе Gina до переключения: ядро само его не остановит.' % (a.get('name'), a.get('dispatch_agent'))
            for a in arr or [] if isinstance(a, dict) and a.get('state') == 'armed' and a.get('dispatch_agent') in set(agents)]


ROLES_NOTE = ('Инструкции ролей платформы (планировщик, исполнитель, распределитель, завершение), пришедшие с анклавом, сменятся: действовать будут '
              'встроенные инструкции платформы и короткие правила базового цикла. Возврат прежнего источника вернёт те из них, что записаны в его ветке.')


def split(now, after, touched=()):
    """Поимённо: что появится, что останется (и изменится ли), что выключится."""
    res = {}
    for kind in ('skills', 'agents'):
        cur, new = set(now.get(kind) or {}), set(after.get(kind) or [])
        res[kind] = {'created': sorted(new - cur), 'disabled': sorted(cur - new),
                     'replaced': sorted(n for n in cur & new if (kind[:-1], n) in touched or not touched),
                     'same': sorted(n for n in cur & new if touched and (kind[:-1], n) not in touched)}
    return res


def print_split(res, now, refs, unread, word_after):
    kinds = {'skills': 'Навыки', 'agents': 'Агенты'}
    lines = []
    for kind in ('skills', 'agents'):
        r = res[kind]
        lines.append('%s:' % kinds[kind])
        lines.append('  появятся (%d): %s' % (len(r['created']), ', '.join(r['created']) or '—'))
        lines.append('  будут заменены одноимёнными из пакета (%d): %s' % (len(r['replaced']), ', '.join(r['replaced']) or '—'))
        if r['same']:
            lines.append('  останутся без изменений (%d): %s' % (len(r['same']), ', '.join(r['same'])))
        lines.append('  БУДУТ ВЫКЛЮЧЕНЫ (%d): %s' % (len(r['disabled']), '—' if not r['disabled'] else ''))
        for n in r['disabled']:
            users = [who for who, s in refs if s == n] if kind == 'skills' else []
            lines.append('    - %s — «%s»%s' % (n, ((now[kind].get(n) or 'описания нет')[:110]), ('; ИМ ПОЛЬЗУЕТСЯ: ' + ', '.join(users)) if users else ''))
    if unread:
        lines.append('Не удалось прочитать, кто пользуется выключаемыми навыками: %s — НЕ проверено.' % ', '.join(unread))
    lines.append(word_after)
    print('\n'.join(lines))
    return lines


def cmd_inventory(_):
    gi = c.Gina(); cfg, _st = current(gi)
    remember(gi, cfg, _st)
    now, why = catalog_now(gi)
    if now is None:
        sys.exit('каталог инстанса не читается (%s) — список того, что работает сейчас, составить нечем. Спроси оператора, чем на инстансе пользуются.' % why)
    if is_live():
        print('инстанс уже читает ветку POC: это его нынешнее состояние, а не то, что было до установки'); return
    plan = planned(); res = split(now, plan)
    dis = set(res['skills']['disabled'])
    refs, unread = references(gi, dis) if dis else ([], [])
    print('Инстанс сейчас читает: репозиторий %s, ветка %s.' % (cfg.get('project'), cfg.get('branch')))
    print('Что включено в каталоге инстанса и что с этим станет после переключения на ветку POC (по плану наката; ничего не изменено):')
    lines = print_split(res, now, refs, unread,
                        '\n'.join([ROLES_NOTE] + orphan_schedules(gi, res['agents']['disabled'])) + '\n'
                        'Спроси оператора про каждую строку из «БУДУТ ВЫКЛЮЧЕНЫ»: нужна ли она. По строкам с «ИМ ПОЛЬЗУЕТСЯ» нужен отдельный прямой ответ. Нужна — перенеси в ветку POC как есть:\n'
                        '  python3 scripts/mr_rollout.py keep skill|agent <имя> --confirmed-by "<ответ оператора>"')
    c.save_state('instance_inventory.json', {'ts': c.now(), 'source': {k: cfg.get(k) for k in ('mode', 'project', 'branch')}, 'now': now, 'planned': plan, 'split': res, 'references': refs})
    path = os.path.join(c.STATE, 'instance-inventory.md')
    open(path, 'w', encoding='utf-8').write('# Что работает на инстансе сейчас и что изменит новая методология\n\nСнято %s UTC. Ничего не применено.\n\n```\n%s\n```\n' % (c.now()[:16].replace('T', ' '), '\n'.join(lines)))
    print('Сводка для показа команде: %s' % path)


def cmd_show(_):
    cfg, st = current(c.Gina()); s = c.settings()
    print('Инстанс читает: репозиторий %s, ветка %s' % (cfg.get('project'), cfg.get('branch')))
    print('Состояние: %s, применён коммит %s, синхронизация %s, ошибка: %s' % (st.get('state'), (st.get('sha') or '')[:8], st.get('synced_at'), st.get('error')))
    print('Ветка POC: %s@%s — %s' % (s.get('methodology_project'), s.get('poc_branch'), 'инстанс УЖЕ читает её' if is_live() else 'инстанс её пока НЕ читает'))
    sw = c.load_state('switch.json')
    if sw and is_live():
        print('Переключено %s: %s UTC; прежний источник: %s@%s (вернуть: rollback)' % ('оператором в интерфейсе' if sw.get('by_operator') else 'мастером', sw['ts'][:16].replace('T', ' '), sw.get('from_project'), sw.get('from_branch')))


def ui_steps(project, branch, press):
    base = c.load_env('gina.env').get('GINA_URL', '').rstrip('/')
    return ('    1. открыть %s%s (Настройки → «Движки»), блок источника промптов;\n'
            '    2. репозиторий — %s, в поле «Ветка» вписать  %s;\n'
            '    3. нажать «%s».' % (base, c.UI_ENGINES, project, branch, press))


def cmd_preview(a):
    gi = c.Gina(); cfg, st0 = current(gi); t = target(cfg)
    if is_live():
        print('Инстанс УЖЕ читает ветку POC — переключать нечего.' + ('' if c.load_state('switch.json') else
              ' Переключение в журнале не записано: похоже, в интерфейсе нажали «Сохранить». Скажи оператору и запиши: source_switch.py switch --by-operator "<его слова>". '
              'Что при этом выключилось — state/instance-inventory.md.')); return
    remember(gi, cfg, st0)
    if base_missing():
        print('ВНИМАНИЕ: базовый цикл (элемент base) ещё не влит — переключать пока нечего, switch откажет.')
    by_op = (getattr(a, 'by_operator', '') or '').strip()
    if by_op:
        # Проверку сделал оператор в интерфейсе. Ответа ядра у мастера нет: поимённый список строится по каталогу и дереву ветки.
        pv = {'ok': True, 'sha': head_of(t['project'], t['branch']), 'items': [], 'by_operator': by_op}
        c.note_decision(4, 'предпросмотр переключения на %s@%s выполнен оператором в интерфейсе; его слова: %s' % (t['project'], t['branch'], by_op))
    else:
        st, pv = gi.call('POST', '/api/prompt-source/preview', {'instance_id': t.get('instance_id'), 'project': t['project'], 'branch': t['branch']}, timeout=180)
        refusal = c.owner_refusal(gi, st, pv)
        if refusal:
            print('Предпросмотр не выполнен.\n' + refusal)
            print('Путь (2) для этого шага — оператор проверяет сам:\n%s «Сохранить» пока НЕ нажимать.\n'
                  '  Проверка прошла — выполни:  python3 scripts/source_switch.py preview --by-operator "<слова оператора>"  — команда покажет поимённо, что изменится.'
                  % ui_steps(t['project'], t['branch'], 'Проверить без применения'))
            sys.exit(1)
    if not isinstance(pv, dict) or not pv.get('ok'):
        print('Предпросмотр НЕ прошёл: %s' % (pv.get('error') if isinstance(pv, dict) else 'HTTP %s %s' % (st, str(pv)[:200])))
        print('Переключать нельзя, пока ошибка не устранена.'); sys.exit(1)
    c.save_state('switch_preview.json', {'ts': c.now(), 'sha': pv.get('sha'), 'changes': pv.get('changes'), 'items': pv.get('items'), 'warnings': pv.get('warnings'),
                                         'by_operator': pv.get('by_operator')})
    if pv.get('by_operator'):
        print('Предпросмотр переключения на %s@%s выполнен оператором в интерфейсе (записан с его слов). Ничего не применено.' % (t['project'], t['branch']))
        print('Список ниже составлен по каталогу инстанса и содержимому ветки; какие из одноимённых элементов изменятся по содержанию, из него не видно.')
    else:
        print('Предпросмотр переключения на %s@%s (коммит %s) прошёл. Ничего не применено.' % (t['project'], t['branch'], (pv.get('sha') or '')[:8]))
    touched = {(x.get('kind'), x.get('name')) for x in pv.get('items') or []}
    now, why = catalog_now(gi)
    lines = []
    if now is not None:
        try:
            res = split(now, branch_names(c.GitLab(), t['branch']), touched)
        except (RuntimeError, SystemExit) as e:
            res, why = None, str(e)
    if now is None or res is None:
        print('Поимённый список составить не удалось (%s). Сводка ядра:' % why)
        for kind, v in (pv.get('changes') or {}).items():
            if isinstance(v, dict) and any(v.values()):
                print('  %-14s создано %s, обновлено %s, выключено %s' % (kind, v.get('created', 0), v.get('updated', 0), v.get('disabled', 0)))
        print('  затронуто: %s' % ', '.join('%s %s' % (x.get('kind'), x.get('name')) for x in pv.get('items') or []))
        print('Что именно выключается, из этой сводки НЕ видно — скажи это оператору прямо; не переключай, пока он не посмотрел каталог в интерфейсе Gina.')
    else:
        dis = set(res['skills']['disabled'])
        refs, unread = references(gi, dis) if dis else ([], [])
        print('Что изменится в каталоге инстанса:')
        tail = '\n'.join([ROLES_NOTE] + orphan_schedules(gi, res['agents']['disabled']))
        lines = print_split(res, now, refs, unread, tail)
        c.save_state('switch_preview.json', {'ts': c.now(), 'sha': pv.get('sha'), 'changes': pv.get('changes'), 'items': pv.get('items'), 'warnings': pv.get('warnings'),
                                             'split': res, 'references': refs, 'by_operator': pv.get('by_operator')})
    for wmsg in pv.get('warnings') or []:
        print('  предупреждение ядра: %s' % wmsg); lines.append('предупреждение ядра: %s' % wmsg)
    path = os.path.join(c.STATE, 'switch-preview.md')
    open(path, 'w', encoding='utf-8').write('# Что изменится при переключении инстанса на ветку %s\n\nПредпросмотр от %s UTC, коммит %s. Ничего не применено.\n\n```\n%s\n```\n'
                                            % (t['branch'], c.now()[:16].replace('T', ' '), (pv.get('sha') or '')[:8], '\n'.join(lines) or 'поимённый список не составлен'))
    print('Сводка для показа команде: %s' % path)
    print('Покажи оператору список «БУДУТ ВЫКЛЮЧЕНЫ» целиком до вопроса о переключении. Нужное — перенеси: python3 scripts/mr_rollout.py keep skill|agent <имя> --confirmed-by "…"')


def put(gi, cfg):
    body = {k: cfg.get(k) for k in ('mode', 'instance_id', 'project', 'branch', 'interval_seconds') if cfg.get(k) is not None}
    st, r = gi.call('PUT', '/api/prompt-source', body, timeout=120)
    if not st:
        sys.exit('Инстанс не ответил (%s): сменился ли источник, не известно. Смотри source_switch.py show и повтори команду.' % r)
    return st, r


def head_of(project, branch):
    """Голова ветки в GitLab; None, если узнать не удалось (другой репозиторий, нет доступа)."""
    try:
        g = c.GitLab(need_project=False)
        st, b = g.call('GET', '/projects/%s/repository/branches/%s' % (c.urllib.parse.quote(project.strip('/'), safe=''), c.urllib.parse.quote(branch, safe='')))
        return b['commit']['id'] if st == 200 else None
    except SystemExit:
        return None


def remember(gi, cfg, status):
    """Прежний источник и инструкции ролей — для возврата. Снимается до первого места, где оператор может нажать «Сохранить» в интерфейсе.
    Ветки самого мастера прежним источником не считаются."""
    import mr_rollout as r
    s = c.settings(); b = cfg.get('branch') or ''
    if (cfg.get('project') or '').strip('/') == (s.get('methodology_project') or '').strip('/') and (b == s.get('poc_branch') or b.startswith(r.MANIFEST['branch_prefix'])):
        return
    if os.path.exists(os.path.join(c.STATE, 'switch.json')): os.remove(os.path.join(c.STATE, 'switch.json'))     # инстанс не на ветке POC: запись о прошлом переключении устарела
    c.save_state('source_before.json', {'ts': c.now(), 'config': cfg, 'status': {k: status.get(k) for k in ('state', 'sha')}})
    save_roles(gi)


def save_roles(gi):
    """Тексты и настройки ролей до переключения. Возврат источника вернёт только то, что записано в прежней ветке;
    заданное руками в интерфейсе восстанавливается по этому файлу. Прежний снимок с другим содержимым остаётся рядом, с датой в имени."""
    got = {name: gi.call('GET', '/api/' + name) for name in ('planner', 'worker', 'chooser', 'facilitator')}
    bad = ['%s (HTTP %s)' % (n, st) for n, (st, _) in got.items() if st not in (200, 404)]   # 404 — такой роли на этой версии ядра нет
    if bad:
        sys.exit('Прежние инструкции ролей не прочитаны: %s. Переключение не выполнялось: без копии их не восстановить. Повтори команду.' % ', '.join(bad))
    roles = {n: d for n, (st, d) in got.items() if st == 200}; old = c.load_state('roles_before.json') or {}
    if old.get('roles') == roles:
        return
    if old.get('roles'):
        c.save_state('roles_before-%s.json' % re.sub(r'\D', '', old.get('ts') or '')[:14], old)
    c.save_state('roles_before.json', {'ts': c.now(), 'roles': roles})
    print('Прежние инструкции ролей сохранены: %s' % os.path.join(c.STATE, 'roles_before.json'))


def base_missing():
    """Базовый цикл стоит в ветке POC? Журналу одному не верим: он мог остаться от другой ветки."""
    import mr_rollout as r
    if not r.installed(r.state()['items'].get('base', {})):
        return True
    try:
        there = branch_names(c.GitLab(), c.settings()['poc_branch'])['agents']
    except RuntimeError as e:
        sys.exit('%s — не видно, есть ли в ветке POC базовый цикл. Повтори команду.' % e)
    return bool({p.split('/')[1] for p in r.BASE_FILES if p.startswith('agents/')} - set(there))


def wait(gi, project, branch, before_sha):
    """Ждёт, пока инстанс применит голову указанной ветки. Возвращает статус или None."""
    head = head_of(project, branch)
    for _ in range(36):
        cfg, st = current(gi)
        applied = st.get('sha')
        done = (applied == head) if head else (applied and applied != before_sha)
        if cfg.get('branch') == branch and done and st.get('state'):
            return st
        time.sleep(float(os.environ.get('GINA_POC_POLL_SECONDS', '5')) * 2)
    return None


def switched_by_operator(a):
    """Оператор сам нажал «Сохранить» в интерфейсе: сверяем, что инстанс читает ветку POC, и записываем это."""
    before = c.load_state('source_before.json') or {}
    gi = c.Gina(); cfg, _ = current(gi); t = target(cfg)
    if not is_live():
        sys.exit('Инстанс всё ещё читает %s@%s, а не ветку POC %s@%s. Переключение не состоялось — уточни у оператора, нажал ли он «Сохранить».'
                 % (cfg.get('project'), cfg.get('branch'), t['project'], t['branch']))
    old = before.get('config') or {}
    if not old:
        print('ВНИМАНИЕ: какую ветку инстанс читал раньше, мастер записать не успел. Спроси оператора и запиши решением; вернуть её сможет только он — в интерфейсе (%s).' % c.UI_ENGINES)
    c.confirm('переключение источника промптов на %s@%s выполнено оператором в интерфейсе' % (t['project'], t['branch']), a.by_operator)
    c.save_state('switch.json', {'ts': c.now(), 'from_project': old.get('project'), 'from_branch': old.get('branch'), 'from_mode': old.get('mode'), 'by_operator': True})
    s = wait(gi, t['project'], t['branch'], (before.get('status') or {}).get('sha'))
    if not s:
        print('Источник переключён, но инстанс за отведённое время не сообщил о применении головы ветки POC. Проверь: python3 scripts/source_switch.py show'); sys.exit(1)
    print('Инстанс читает ветку POC: состояние %s, коммит %s, ошибка: %s' % (s.get('state'), (s.get('sha') or '')[:8], s.get('error')))
    if s.get('state') != 'ok':
        print('Ветка не применена. Вернуть прежний источник: python3 scripts/source_switch.py rollback --confirmed-by "..."'); sys.exit(1)


def cmd_switch(a):
    if (getattr(a, 'by_operator', '') or '').strip():
        return switched_by_operator(a)
    if not (a.confirmed_by or '').strip():
        sys.exit('нужен дословный ответ оператора: --confirmed-by "..."')
    pv = c.load_state('switch_preview.json')
    if not pv:
        sys.exit('сначала preview: оператор должен увидеть, что изменится')
    gi = c.Gina(); cfg, st0 = current(gi); t = target(cfg)
    if is_live():
        if c.load_state('switch.json'):
            print('инстанс уже читает ветку POC — переключение не требуется'); return
        a.by_operator = a.confirmed_by; return switched_by_operator(a)      # «Сохранить» нажали раньше, чем спросил мастер: записываем как есть
    if base_missing():
        sys.exit('Базовый цикл (элемент base) не влит — переключать нечего. Если ветку собирала прежняя версия пакета, сначала перейди на новый состав: CHANGES.md, запись 2026.12.22.')
    remember(gi, cfg, st0)
    st, r = put(gi, t)
    refusal = c.owner_refusal(gi, st, r)
    if refusal:
        c.save_state('switch_pending.json', {'ts': c.now(), 'confirmed_by': a.confirmed_by})
        sys.exit('Переключение не выполнено, прежний источник не изменён (он записан для возврата).\n' + refusal + '\n'
                 'Путь (2) для этого шага — оператор переключает сам:\n%s\n'
                 '  После его слов «переключил» выполни:  python3 scripts/source_switch.py switch --by-operator "<его слова>"  — команда сверит, что инстанс читает ветку POC.'
                 % ui_steps(t['project'], t['branch'], 'Сохранить'))
    if st >= 300:
        sys.exit('переключение отклонено: HTTP %s %s\nПрежний источник не изменён. Оператор может переключить ветку сам в интерфейсе Gina (%s).' % (st, json.dumps(r, ensure_ascii=False)[:400], c.UI_ENGINES))
    c.confirm('переключение источника промптов на %s@%s' % (t['project'], t['branch']), a.confirmed_by)
    c.save_state('switch.json', {'ts': c.now(), 'from_project': cfg.get('project'), 'from_branch': cfg.get('branch'), 'from_mode': cfg.get('mode')})
    s = wait(gi, t['project'], t['branch'], st0.get('sha'))
    if not s:
        print('Источник переключён, но инстанс за отведённое время не сообщил о применении головы ветки POC. Проверь: python3 scripts/source_switch.py show'); sys.exit(1)
    print('Инстанс читает ветку POC: состояние %s, коммит %s, ошибка: %s' % (s.get('state'), (s.get('sha') or '')[:8], s.get('error')))
    if s.get('state') != 'ok':
        print('Ветка не применена. Верни прежний источник: python3 scripts/source_switch.py rollback --confirmed-by "..."'); sys.exit(1)


def cmd_rollback(a):
    if not (a.confirmed_by or '').strip():
        sys.exit('нужен дословный ответ оператора: --confirmed-by "..."')
    before = c.load_state('source_before.json')
    if not before:
        sys.exit('Прежний источник мастеру не известен: инстанс переключили в интерфейсе раньше, чем он был записан. Вернуть его может оператор: '
                 'Настройки → «Движки» (%s), вписать прежние репозиторий и ветку, «Сохранить».' % c.UI_ENGINES)
    gi = c.Gina(); cfg, st_now = current(gi)
    if all(cfg.get(k) == before['config'].get(k) for k in ('mode', 'project', 'branch')):
        sys.exit('Инстанс и так читает %s@%s — возвращать нечего. Нужен источник, который был до этой ветки, — branch_setup.py create --name %s, затем rollback.' % (cfg.get('project'), cfg.get('branch'), cfg.get('branch')))
    st, r = put(gi, before['config'])
    refusal = c.owner_refusal(gi, st, r)
    if refusal:
        sys.exit('Возврат не выполнен.\n' + refusal + '\nПуть (2) — оператор возвращает сам:\n%s\n  Затем: python3 scripts/source_switch.py show'
                 % ui_steps(before['config'].get('project'), before['config'].get('branch'), 'Сохранить'))
    if st >= 300:
        sys.exit('возврат отклонён: HTTP %s %s' % (st, json.dumps(r, ensure_ascii=False)[:400]))
    if os.path.exists(os.path.join(c.STATE, 'switch.json')): os.remove(os.path.join(c.STATE, 'switch.json'))
    c.confirm('возврат источника промптов на %s@%s' % (before['config'].get('project'), before['config'].get('branch')), a.confirmed_by)
    s = wait(gi, before['config'].get('project') or '', before['config'].get('branch'), st_now.get('sha'))
    print('Источник возвращён на %s@%s: %s' % (before['config'].get('project'), before['config'].get('branch'), ('инстанс применил её, состояние %s' % s.get('state')) if s else 'применение не подтверждено за отведённое время — проверь show'))
    shots = sorted(f for f in os.listdir(c.STATE) if f.startswith('roles_before'))
    if shots:
        print('Инструкции ролей, которых в прежней ветке нет (заданные руками в интерфейсе), сами не вернутся: их тексты — в %s%s; вписывает оператор в интерфейсе.'
              % (', '.join(os.path.join(c.STATE, f) for f in shots), ' (от раннего снимка к позднему; бывшие до установки — в первом)' if len(shots) > 1 else ''))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('show'); sub.add_parser('preview').add_argument('--by-operator', default=''); sub.add_parser('inventory')
    for n in ('switch', 'rollback'):
        sp = sub.add_parser(n); sp.add_argument('--confirmed-by', default='')
        if n == 'switch': sp.add_argument('--by-operator', default='')
    a = ap.parse_args()
    {'show': cmd_show, 'inventory': cmd_inventory, 'preview': cmd_preview, 'switch': cmd_switch, 'rollback': cmd_rollback}[a.cmd](a)
