#!/usr/bin/env python3
"""Журнал мастера установки: state/wizard.json. Секретов в журнале нет.

  python3 scripts/wizard_state.py show                      — где остановились (читать ПЕРВЫМ делом в любой новой сессии)
  python3 scripts/wizard_state.py step <1-8> start|done|partial ["пояснение"]
  python3 scripts/wizard_state.py position "<что делаю прямо сейчас и чего жду от оператора>"
  python3 scripts/wizard_state.py set <ключ> <значение>     — несекретная настройка
  python3 scripts/wizard_state.py feature <признак> on|off "<основание>"   — gitlab | jira | code_conventions | product_ui | autotest_repo
  python3 scripts/wizard_state.py decision <шаг> "<решение оператора своими словами>"
  python3 scripts/wizard_state.py consent "<на что согласие>" "<дословный ответ оператора>"
                                    — согласие на действие, у которого нет своей команды с --confirmed-by: исследование шага 3,
                                      открытие интерфейса, вход под тестовой учётной записью, тестовое уведомление, расписание на машине
  python3 scripts/wizard_state.py human                     — где агентам понадобится человек при нынешних ответах и что это снимает
  python3 scripts/wizard_state.py consents                  — весь журнал согласий и решений (показать оператору в итоге)
  python3 scripts/wizard_state.py kubectl                   — начало команды kubectl с kubeconfig и пространством инстанса
  python3 scripts/wizard_state.py complete                  — мастер пройден, дальше обычная работа
  python3 scripts/wizard_state.py update-done               — после обновления пакета: инструкции перечитаны, проверки из блока «ПАКЕТ ОБНОВЛЁН» выполнены

Настройки (ключи set):
  проект:       project_name, product_summary, code_base (путь группы или репозитория), code_host (адрес хостинга кода),
                tracker (что и где: «Jira, проект KEY» / «нет»), tracker_project (ключ проекта в трекере),
                ui_urls (адреса интерфейса продукта через запятую), product_namespaces (пространства стендов через запятую),
                mm_channel, human_reviewer, project_owner, branch_rule, agent_transitions
  люди и время: timezone (часовой пояс команды, например «UTC+7, Новосибирск»), owner_contact (куда писать владельцу проекта),
                reviewers_by_repo («api: petrova; web: не назначен»), ui_access (как агенты получают вход в интерфейс продукта)
                work_hours (рабочие дни и часы команды), out_of_scope (что к проекту не относится), docs_location (где документация),
                knowledge_contact (кто в команде ответит на вопросы о проекте, на которые оператор не знает ответа),
                merge_by (кто вливает проверенное изменение: agents | human), work_ends (подробности словами команды: кто выкладывает, чего ждать),
                autotest_repos (где лежат автотесты: «группа/репозиторий», несколько — через запятую, в каталоге репозитория — «группа/репозиторий#каталог»; none — их нет),
                autotest_gitlab (короткий адрес второго подключения к GitLab, если автотесты лежат не в том GitLab, что код),
                spec_place (где лежат спецификации, если не в `specs/`), stand_rule (как изменение попадает на стенд до влития, могут ли агенты сами)
  методология:  methodology_project, default_branch, poc_branch
  сторож:       watch_interval_minutes, daily_summary_utc_hour
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

KEYS = ['project_name', 'product_summary', 'code_base', 'code_host', 'tracker', 'tracker_project', 'ui_urls', 'product_namespaces',
        'mm_channel', 'human_reviewer', 'project_owner', 'branch_rule', 'agent_transitions',
        'timezone', 'owner_contact', 'reviewers_by_repo', 'ui_access', 'instance_channel',
        'out_of_scope', 'work_hours', 'docs_location', 'knowledge_contact', 'work_ends', 'merge_by', 'spec_place', 'stand_rule', 'autotest_repos', 'autotest_gitlab',
        'methodology_project', 'default_branch', 'poc_branch', 'watch_interval_minutes', 'daily_summary_utc_hour']
FEATURES = ['gitlab', 'jira', 'code_conventions', 'product_ui', 'autotest_repo']


def track_version(w):
    """Замечает, что файлы пакета заменены другой версией с прошлого запуска. Возвращает True, если журнал изменён."""
    cur = c.pack_version()
    if 'pack_version' not in w and not (w.get('steps') or w.get('settings') or w.get('confirmations') or w.get('decisions')):
        w['pack_version'] = cur; w['pack_version_started'] = cur        # пустой журнал прежнего формата: считаем начатым на этой версии
        return False
    last = w.get('pack_version')
    if last == cur:
        return False
    frm = last or 'без отметки'
    w['pending_update'] = {'ts': c.now(), 'from': (w.get('pending_update') or {}).get('from') or frm, 'to': cur}
    w.setdefault('pack_versions', []).append({'ts': c.now(), 'from': last or '', 'to': cur})
    w.setdefault('pack_version_started', last or '')
    w['pack_version'] = cur
    w.setdefault('decisions', []).append({'ts': c.now(), 'step': '—', 'text': 'пакет обновлён: версия %s → %s' % (frm, cur)})
    return True


def update_block(w):
    u = w.get('pending_update')
    if not u:
        return
    info = c.load_state('update.json', {}) or {}
    cur_step = next((n for n in c.STEPS if (w['steps'].get(n) or {}).get('status') == 'start'), None)
    print('=' * 78)
    print('ПАКЕТ ОБНОВЛЁН: версия %s → %s. Установка не сбрасывается — продолжай с того же шага, но сначала:' % (u['from'], u['to']))
    print('  1. Перечитай HANDOFF.md целиком%s. Инструкции, которые ты помнишь из прежней версии, могли устареть — верь файлам.'
          % ((' и файл шага %s' % cur_step) if cur_step else ''))
    print('  2. Прочитай в CHANGES.md записи новее прежней версии: там сказано, что изменилось и что из-за этого сделать.')
    print('  3. python3 scripts/access_check.py — состав доступов и их проверка могли измениться.')
    print('  4. python3 scripts/validate_methodology.py; если шаг 4 уже начат — python3 scripts/mr_rollout.py plan. Строки «в ветке уже есть, '
          'содержимое другое» значат, что в новой версии изменились или добавились его тексты: каждый такой элемент, начиная с base, — после согласия '
          'оператора (open <элемент> --replace-confirmed-by "…"), обычным циклом. Не заменяй молча.')
    if info.get('to') == u['to'] and info.get('edited_in_place'):
        print('  5. Файлы поставки, которые правились на месте и заменены новыми: %s. Прежние копии — в %s. Перенеси нужные правки '
              '(для watcher/watch.py — заново пройди подгонку шага 5 по сохранённой копии) и скажи оператору.' % (', '.join(info['edited_in_place']), info.get('backup')))
    elif info.get('to') == u['to'] and info.get('backup') and not info.get('edited_known'):
        print('  5. Прежняя версия была без списка файлов, поэтому копии всех заменённых файлов лежат в %s. Если до обновления ты правил '
              'watcher/watch.py (шаг 5) — сравни с копией и перенеси правки.' % info['backup'])
    print('  Согласия прошлой сессии на невыполненные действия недействительны — спроси заново. Оператору скажи одной фразой, что пакет обновлён и что это меняет для него.')
    print('  Когда сделано: python3 scripts/wizard_state.py update-done')
    print('=' * 78)


def show(w):
    update_block(w)
    part = [n for n in c.STEPS if (w['steps'].get(n) or {}).get('status') == 'partial']
    print('МАСТЕР УСТАНОВКИ: %s' % (('ПРОЙДЕН%s — режим обычной работы (см. HANDOFF.md, «После установки»)' % (', НО УСТАНОВКА ЧАСТИЧНАЯ (шаги %s)' % ', '.join(part) if part else '')) if w.get('completed') else 'не завершён'))
    v0 = w.get('pack_version_started')
    print('Версия пакета: %s%s' % (c.pack_version() or 'не отмечена', (' (установка начата на версии %s)' % (v0 or 'без отметки')) if v0 != c.pack_version() else ''))
    for n, title in c.STEPS.items():
        s = w['steps'].get(n) or {}
        print('  шаг %s (%s): %s%s' % (n, title, {'start': 'идёт', 'done': 'пройден', 'partial': 'пройден частично'}.get(s.get('status'), 'не начат'),
                                     (' — ' + s['note']) if s.get('note') else ''))
    if w.get('position'):
        pts = w.get('position_ts') or ''
        print('Остановились на%s: %s' % ((' (отметка от %s UTC)' % pts[:16].replace('T', ' ')) if pts else '', w['position']))
        newer = newer_than(w, pts)
        if newer:
            print('  ВНИМАНИЕ: после этой отметки менялось: %s.\n  Отметка могла устареть — верь файлам и журналу ниже, а не ей; ничего не повторяй, пока не сверишь.' % '; '.join(newer))
    if w.get('settings'):
        print('Настройки:'); [print('  %s = %s' % kv) for kv in sorted(w['settings'].items()) if kv[0] != 'features']
        for name, f in sorted((w['settings'].get('features') or {}).items()):
            print('  признак %s: %s — %s' % (name, 'включён' if f.get('on') else 'выключен', f.get('reason', '')))
    if w.get('decisions'):
        print('Решения оператора:'); [print('  [шаг %s, %s] %s' % (d['step'], d['ts'][:16], d['text'])) for d in w['decisions']]
    if w.get('confirmations'):
        print('Согласия на действия (%s; весь журнал — consents):' % ('последние 8 из %d' % len(w['confirmations']) if len(w['confirmations']) > 8 else 'всего %d' % len(w['confirmations'])))
        [print('  [%s] %s ← «%s»' % (x['ts'][:16], x['action'], x['text'])) for x in w['confirmations'][-8:]]
    r = c.load_state('rollout.json')
    if r:
        print('Накат методологии: python3 scripts/mr_rollout.py status')


def newer_than(w, pts):
    """Что изменилось после отметки «остановились на»: признаки, решения, согласия, факты о проекте, составленные навыки, накат."""
    if not pts:
        return []
    import time
    out = []
    try:
        mark = time.mktime(time.strptime(pts[:19], '%Y-%m-%dT%H:%M:%S')) - time.timezone
    except ValueError:
        return []
    def later(ts):
        return bool(ts) and ts[:19] > pts[:19]
    if any(later(f.get('ts')) for f in (w['settings'].get('features') or {}).values()): out.append('признаки')
    if any(later(d.get('ts')) for d in w.get('decisions') or []): out.append('решения оператора')
    if any(later(x.get('ts')) for x in w.get('confirmations') or []): out.append('согласия')
    watch = [('факты о проекте (state/project)', os.path.join(c.STATE, 'project')), ('накат методологии (state/rollout.json)', os.path.join(c.STATE, 'rollout.json')),
             ('подключения (state/adapters.json)', os.path.join(c.STATE, 'adapters.json'))]
    for n in ('project', 'code-conventions', 'product-ui', 'autotest-repo'):
        watch.append(('навык %s' % n, os.path.join(c.PACK, 'methodology', 'project', 'skills', n, 'SKILL.md')))
    for label, path in watch:
        paths = [os.path.join(d, f) for d, _, fs in os.walk(path) for f in fs] if os.path.isdir(path) else [path]
        if any(os.path.exists(p) and os.path.getmtime(p) > mark + 1 for p in paths): out.append(label)
    return out


def human(w):
    """Каждая строка — место, где дело остановится на человеке, и ответ, который эту остановку снимает."""
    s = w['settings']; on = lambda f: bool(((s.get('features') or {}).get(f) or {}).get('on'))
    stop, free = [], []
    if not on('gitlab'):
        stop.append('любое изменение продукта: править код агентам нечем — нужно подключение к хостингу кода')
    elif s.get('merge_by') == 'agents':
        if s.get('work_ends'):
            stop.append('влитие и выкладка, если этого требуют условия команды: %s' % s['work_ends'])
        free.append('влитие%s: агенты вливают сами; то, что видно только после влития, проверят сразу после него; человеку передадут, если проверить нечем и тогда или влить не даёт хостинг' % (', кроме условий команды выше' if s.get('work_ends') else ''))
        m = (c.load_state(os.path.join('project', 'facts.json')) or {}).get('merge') or {}
        seen = 'прокси' in str(m.get('source', '')).split(',')[0]      # читано под учётной записью агентов
        no = [x['path'] for x in m.get('data') or [] if seen and x['can_merge'] is False]
        unk = [x['path'] for x in m.get('data') or [] if seen and x['can_merge'] is None and x['why'] != 'репозиторий пуст']
        if not seen:
            stop.append('возможно, влитие: право учётной записи агентов не проверено. Проверка: project_probe.py merge')
        if no:
            stop.append('влитие в %s: учётной записи агентов не дадут. Снимает: роль Maintainer или разрешение вливать для Developer' % ', '.join(no))
        if unk:
            stop.append('возможно, влитие в %s: права учётной записи агентов отсюда не видны, покажет первое дело' % ', '.join(unk))
    else:
        who = s.get('human_reviewer') or s.get('reviewers_by_repo')
        stop.append('каждое изменение: влить его — %s. Снимает: set merge_by agents' % (who or 'человек, но кто — НЕ НАЗВАНО, и агент скажет об этом заказчику в каждом деле'))
    if s.get('ui_urls'):
        (free if s.get('ui_access') else stop).append('проверка в интерфейсе: %s' % ('вход есть' if s.get('ui_access') else 'входа у агентов нет, экраны за входом проверяет человек. Снимает: тестовая учётная запись, set ui_access'))
        if not s.get('stand_rule'):
            stop.append('проверка на стенде до влития: не сказано, как изменение туда попадает; агенты пробуют только у себя. Снимает: set stand_rule')
    if on('autotest_repo'):
        if s.get('merge_by') == 'agents':
            free.append('регресс: после каждого изменения автотесты запускают и разбирают сами агенты')
        else:
            stop.append('автотесты после влития: прогнать их на стенде и влить агенты смогут, когда человек напишет в ту же ветку разговора, что влил продукт. Снимает: set merge_by agents')
    else:
        stop.append('проверка, не сломалось ли прежнее: автотестов нет, агенты смотрят только то, что задело изменение. Снимает: репозиторий автотестов (wizard/3a-autotests.md)')
    if on('jira') and not s.get('agent_transitions'):
        stop.append('статус задачи в трекере меняет человек. Снимает: set agent_transitions')
    print('Где агентам понадобится человек:')
    for x in stop: print('  - ' + x)
    print('  - вопрос, без которого непонятно, что делать; необратимое действие; доступ, которого у агентов нет')
    if free:
        print('Где не понадобится:')
        for x in free: print('  - ' + x)
    if s.get('ui_urls') and s.get('stand_rule'):
        print('Проверка на стенде до влития — со слов команды; понадобится ли там человек, реши по тексту:\n  - ' + s['stand_rule'])


def consents(w):
    print('Согласия оператора на действия (записываются после того, как действие выполнено):')
    for x in w.get('confirmations', []):
        print('  [%s] %s ← «%s»' % (x['ts'][:16].replace('T', ' '), x['action'], x['text']))
    if not w.get('confirmations'):
        print('  нет')
    print('Отказы и решения оператора:')
    for d in w.get('decisions', []):
        print('  [%s, шаг %s] %s' % (d['ts'][:16].replace('T', ' '), d['step'], d['text']))
    if not w.get('decisions'):
        print('  нет')


def main():
    a = sys.argv[1:]
    w = c.wizard()
    if track_version(w):
        c.save_state(c.WIZARD, w)
    if not a or a[0] == 'show':
        return show(w)
    if a[0] == 'update-done':
        u = w.pop('pending_update', None)
        if not u:
            print('обновлений пакета, ждущих разбора, нет'); return
        w['decisions'].append({'ts': c.now(), 'step': '—', 'text': 'после обновления пакета до %s инструкции перечитаны, доступы и методология перепроверены' % u['to']})
        c.save_state(c.WIZARD, w); print('записано'); return
    if w.get('pending_update') and a[0] not in ('consents', 'kubectl'):
        print('ВНИМАНИЕ: пакет обновлён (%s → %s), разбор обновления не завершён — выполни python3 scripts/wizard_state.py show и действуй по блоку «ПАКЕТ ОБНОВЛЁН».'
              % (w['pending_update']['from'], w['pending_update']['to']))
    if a[0] == 'consents':
        return consents(w)
    if a[0] == 'human':
        return human(w)
    if a[0] == 'kubectl':
        print(c.kubectl_prefix()); return
    if a[0] == 'step' and len(a) >= 3 and a[1] in c.STEPS and a[2] in ('start', 'done', 'partial'):
        w['steps'][a[1]] = {'status': a[2], 'ts': c.now(), 'note': a[3] if len(a) > 3 else ''}
        if a[2] != 'start': w['position'] = ''; w['position_ts'] = ''
    elif a[0] == 'position' and len(a) == 2:
        w['position'] = a[1]; w['position_ts'] = c.now()
    elif a[0] == 'consent' and len(a) == 3 and a[1].strip() and a[2].strip():
        w['confirmations'].append({'ts': c.now(), 'action': a[1], 'text': a[2]})
    elif a[0] == 'set' and len(a) == 3 and a[1] in KEYS:
        w['settings'][a[1]] = a[2]
    elif a[0] == 'feature' and len(a) == 4 and a[1] in FEATURES and a[2] in ('on', 'off'):
        w['settings'].setdefault('features', {})[a[1]] = {'on': a[2] == 'on', 'reason': a[3], 'ts': c.now()}
    elif a[0] == 'decision' and len(a) == 3:
        w['decisions'].append({'ts': c.now(), 'step': a[1], 'text': a[2]})
    elif a[0] == 'complete':
        part = ['шаг %s (%s): %s' % (n, t, (w['steps'].get(n) or {}).get('note') or 'пройден частично') for n, t in c.STEPS.items() if (w['steps'].get(n) or {}).get('status') == 'partial']
        todo = ['шаг %s (%s)' % (n, t) for n, t in c.STEPS.items() if (w['steps'].get(n) or {}).get('status') not in ('done', 'partial')]
        if todo:
            sys.exit('мастер не пройден: не закрыты %s. Закрой каждый: step <N> done либо step <N> partial "<что не сделано>"' % ', '.join(todo))
        w['completed'] = True; w['position'] = ''
        if part:
            print('МАСТЕР ПРОЙДЕН, НО УСТАНОВКА ЧАСТИЧНАЯ. Скажи оператору именно так и назови, что осталось:')
            for x in part: print('  ' + x)
    else:
        sys.exit(__doc__)
    c.save_state(c.WIZARD, w); print('записано')


if __name__ == '__main__':
    main()
