#!/usr/bin/env python3
"""Шаг 4 мастера, раздел 4.8: первое поручение агентам — определить основные сценарии интерфейса и покрыть их автотестами.
Нужно, пока сценариев в репозитории автотестов нет: его завёл мастер или это пустой каркас команды.

  python3 scripts/gina_task.py show                         — текст поручения и куда агенты ответят (ничего не отправляет)
  python3 scripts/gina_task.py send --confirmed-by "<ответ оператора>"   — отправить; повтор второго дела не заводит
  python3 scripts/gina_task.py status                       — в каком оно состоянии и чем кончилось

Отправка — персональным токеном API из gina.env (право «Входящие задачи»). Агентам нужен адрес для вопросов и ответа, поэтому в поручение
вписывается канал, подключённый к инстансу. Токена или права нет — оператор сам вставляет текст из show в этот канал: выйдет то же самое.
"""
import argparse, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

TEXT = os.path.join(c.PACK, 'wizard', 'task-main-scenarios.md')
TITLE = 'Основные сценарии интерфейса: определить и покрыть автотестами'
STATE = 'gina_task.json'


def channel():
    """Канал общения инстанса: {'id', 'name'} или None. Каналов несколько — тот, что записан в журнале."""
    st, d, _ = c.core_get('/api/adapters/binding-usage')
    rows = [x for x in (d.get('items') or [] if st == 200 and isinstance(d, dict) else []) if x.get('direction') == 'conversation' and x.get('state') == 'active']
    named = [x for x in rows if x.get('display_name') and x['display_name'] in (c.settings().get('instance_channel') or '')]
    x = (named or rows or [None])[0]
    return {'id': x['binding_id'], 'name': x.get('display_name')} if x else None


def text():
    import mr_rollout as r
    return r.render(open(TEXT, encoding='utf-8').read()).strip()


def missing():
    """Без чего агенты поручение не выполнят."""
    import mr_rollout as r
    out = []; s = r.state()['items']
    if not r.live(): out.append('инстанс ещё не читает ветку POC — переключение, раздел 4.5')
    for i in ('base', 'project', 'gitlab', 'autotest-repo'):
        if not r.installed(s.get(i, {})): out.append('не установлен элемент %s' % i)
    new = c.load_state('autotests.json') or {}       # свой каркас команды мастер не прогонял: его прогоны прочитаны на шаге 3а
    if new.get('id') and (new.get('run') or {}).get('status') != 'success': out.append('быстрый набор автотестов ещё не прошёл — autotest_repo.py check')
    return out


def cmd_show(_):
    ch = channel()
    print(text()); print('\n---\nОтвет придёт: %s' % ('в канал «%s»' % ch['name'] if ch else 'канала общения у инстанса нет — итог будет виден только здесь (status) и в интерфейсе Gina'))
    for x in missing(): print('НЕ ГОТОВО: ' + x)


def cmd_send(a):
    if not a.confirmed_by.strip(): sys.exit('нужен дословный ответ оператора: --confirmed-by "…"')
    lack = missing()
    if lack: sys.exit('Отправлять рано:\n  ' + '\n  '.join(lack))
    ch = channel(); body = text()
    if ch: body += '\n\nПоручение отправлено не из чата. Вопросы, «понял так» и ответ — в канал «%s»: kind chat.send, binding_id %s, без reply_to.' % (ch['name'], ch['id'])
    key = 'wizard:main-scenarios:' + str((c.load_state('autotests.json') or {}).get('id') or c.settings().get('autotest_repos'))
    st, r = c.Gina(session=False).call('POST', '/api/intentions', {'title': TITLE, 'body': body, 'idempotency_key': key,
        'source': {'kind': 'system', 'source': 'wizard', 'external_id': key, **({'details': {'binding_id': ch['id']}} if ch else {})}})
    if st == 409 and isinstance(r, dict) and r.get('task_id'):
        c.save_state(STATE, {'id': r['task_id'], 'ts': c.now()}); print('Поручение уже отправлено раньше (текст был другим): %s. Второе не заведено — смотри status.' % r['task_id']); return
    if st == 0 or st >= 500:
        sys.exit('Ответа нет (HTTP %s): отправлено ли поручение, не известно. Повтори эту же команду — второго дела она не заведёт. Текст в канал не вставляй.' % st)
    if st not in (200, 201) or not isinstance(r, dict):
        sys.exit('Не отправлено: HTTP %s %s\nПопроси оператора вставить текст из `gina_task.py show` в канал агентов — выйдет то же самое.' % (st, str(r)[:200]))
    c.save_state(STATE, {'id': r['task_id'], 'ts': c.now()})
    if r.get('created'): c.confirm('отправить агентам поручение «%s»' % TITLE, a.confirmed_by)
    print('%s: %s. Ответ придёт %s.' % ('Отправлено' if r.get('created') else 'Уже было отправлено, второе не заведено', r['task_id'], 'в канал «%s»' % ch['name'] if ch else 'только в status: канала у инстанса нет'))


def cmd_status(_):
    s = c.load_state(STATE) or {}
    if not s.get('id'): print('поручение не отправлялось'); return
    st, r = c.Gina(session=False).call('GET', '/api/intentions/' + s['id'])
    if st != 200: sys.exit('поручение %s не читается: HTTP %s' % (s['id'], st))
    print('%s: состояние %s%s%s' % (s['id'], r.get('state'), ', дело %s' % r['assignment']['sc_id'][:8] if r.get('assignment') else ', в дело ещё не взято', ('\nИтог: ' + r['terminal_reason']) if r.get('terminal_reason') else ''))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('show'); sub.add_parser('status'); p = sub.add_parser('send'); p.add_argument('--confirmed-by', default='')
    a = ap.parse_args(); {'show': cmd_show, 'send': cmd_send, 'status': cmd_status}[a.cmd](a)
