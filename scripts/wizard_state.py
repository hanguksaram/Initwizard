#!/usr/bin/env python3
"""Журнал мастера установки: state/wizard.json. Секретов в журнале нет.

  python3 scripts/wizard_state.py show                      — где остановились (читать ПЕРВЫМ делом в любой новой сессии)
  python3 scripts/wizard_state.py step <1-8> start|done|partial ["пояснение"]
  python3 scripts/wizard_state.py position "<что делаю прямо сейчас и чего жду от оператора>"
  python3 scripts/wizard_state.py set <ключ> <значение>     — несекретная настройка
  python3 scripts/wizard_state.py feature <признак> on|off "<основание>"   — gitlab | jira | code_conventions | product_ui
  python3 scripts/wizard_state.py decision <шаг> "<решение оператора своими словами>"
  python3 scripts/wizard_state.py consent "<на что согласие>" "<дословный ответ оператора>"
                                    — согласие на действие, у которого нет своей команды с --confirmed-by: исследование шага 3,
                                      открытие интерфейса, вход под тестовой учётной записью, тестовое уведомление, расписание на машине
  python3 scripts/wizard_state.py consents                  — весь журнал согласий и решений (показать оператору в итоге)
  python3 scripts/wizard_state.py kubectl                   — начало команды kubectl с kubeconfig и пространством инстанса
  python3 scripts/wizard_state.py complete                  — мастер пройден, дальше обычная работа

Настройки (ключи set):
  проект:       project_name, product_summary, code_base (путь группы или репозитория), code_host (адрес хостинга кода),
                tracker (что и где: «Jira, проект KEY» / «нет»), tracker_project (ключ проекта в трекере),
                ui_urls (адреса интерфейса продукта через запятую), product_namespaces (пространства стендов через запятую),
                mm_channel, human_reviewer, project_owner, branch_rule, agent_transitions
  люди и время: timezone (часовой пояс команды, например «UTC+7, Новосибирск»), owner_contact (куда писать владельцу проекта),
                reviewers_by_repo («api: petrova; web: не назначен»), ui_access (как агенты получают вход в интерфейс продукта)
                work_hours (рабочие дни и часы команды), out_of_scope (что к проекту не относится), docs_location (где документация),
                knowledge_contact (кто в команде ответит на вопросы о проекте, на которые оператор не знает ответа)
  методология:  methodology_project, default_branch, poc_branch
  сторож:       watch_interval_minutes, daily_summary_utc_hour
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

KEYS = ['project_name', 'product_summary', 'code_base', 'code_host', 'tracker', 'tracker_project', 'ui_urls', 'product_namespaces',
        'mm_channel', 'human_reviewer', 'project_owner', 'branch_rule', 'agent_transitions',
        'timezone', 'owner_contact', 'reviewers_by_repo', 'ui_access', 'instance_channel',
        'out_of_scope', 'work_hours', 'docs_location', 'knowledge_contact',
        'methodology_project', 'default_branch', 'poc_branch', 'watch_interval_minutes', 'daily_summary_utc_hour']
FEATURES = ['gitlab', 'jira', 'code_conventions', 'product_ui']


def show(w):
    part = [n for n in c.STEPS if (w['steps'].get(n) or {}).get('status') == 'partial']
    print('МАСТЕР УСТАНОВКИ: %s' % (('ПРОЙДЕН%s — режим обычной работы (см. HANDOFF.md, «После установки»)' % (', НО УСТАНОВКА ЧАСТИЧНАЯ (шаги %s)' % ', '.join(part) if part else '')) if w.get('completed') else 'не завершён'))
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
    for n in ('project', 'code-conventions', 'product-ui'):
        watch.append(('навык %s' % n, os.path.join(c.PACK, 'methodology', 'files', 'skills', n, 'SKILL.md')))
    for label, path in watch:
        paths = [os.path.join(d, f) for d, _, fs in os.walk(path) for f in fs] if os.path.isdir(path) else [path]
        if any(os.path.exists(p) and os.path.getmtime(p) > mark + 1 for p in paths): out.append(label)
    return out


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
    if not a or a[0] == 'show':
        return show(w)
    if a[0] == 'consents':
        return consents(w)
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
