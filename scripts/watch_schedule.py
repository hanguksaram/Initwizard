#!/usr/bin/env python3
"""Расписание сторожа инстанса в планировщике этой машины (cron).

  python3 scripts/watch_schedule.py show                                   — строка расписания для интервала из журнала (ничего не меняет)
  python3 scripts/watch_schedule.py install --confirmed-by "<ответ оператора>"   — добавить строку в crontab пользователя
  python3 scripts/watch_schedule.py remove --confirmed-by "<ответ оператора>"    — убрать её
  python3 scripts/watch_schedule.py status                                 — установлено ли и срабатывало ли само

Интервал — настройка watch_interval_minutes журнала мастера. Планировщик запускает только сбор данных (watch.py --source cron);
разбор выжимки агентом ставится в среде агента отдельно и не обязан идти с той же частотой.
"""
import argparse, os, shutil, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

MARK = '# gina-poc-watcher'


def expr(minutes):
    """Выражение cron для интервала. Возвращает (выражение, фактический интервал в минутах)."""
    m = max(1, int(minutes))
    if m < 60:
        m = max(d for d in (1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30) if d <= m)
        return ('* * * * *' if m == 1 else '*/%d * * * *' % m), m
    h = max(d for d in (1, 2, 3, 4, 6, 8, 12, 24) if d <= max(1, m // 60))
    return ('0 * * * *' if h == 1 else '0 0 * * *' if h == 24 else '0 */%d * * *' % h), h * 60


def line():
    minutes = c.settings().get('watch_interval_minutes') or 60
    e, real = expr(minutes)
    kubectl = shutil.which('kubectl')
    path = ':'.join(dict.fromkeys(([os.path.dirname(kubectl)] if kubectl else []) + ['/usr/local/bin', '/usr/bin', '/bin']))
    return ('%s cd %s && PATH=%s GINA_POC_SECRETS_DIR=%s %s watcher/watch.py --source cron >> watcher/cron.log 2>&1 %s'
            % (e, c.PACK, path, c.SECRETS, sys.executable, MARK)), int(minutes), real


def crontab(args, stdin=None):
    try:
        r = subprocess.run(['crontab'] + args, input=stdin, capture_output=True, text=True, timeout=30)
        return r.returncode, r.stdout, (r.stderr or '').strip()
    except FileNotFoundError:
        return 127, '', 'программы crontab на этой машине нет'


def plan(**kw):
    p = c.load_state('watcher.json', {}) or {}; p.update(kw); c.save_state('watcher.json', p); return p


def cmd_show(_):
    l, asked, real = line()
    print('Строка для планировщика машины:\n  %s' % l)
    if real != asked:
        print('Интервал %s мин cron ровно не выразить — взят ближайший меньший: %s мин.' % (asked, real))
    plan(planned_schedule=l, interval_minutes=real)
    kind = (c.load_env('notify.env').get('NOTIFY_KIND') or 'none').lower()
    print('Она запускает только сбор данных. Разбор выжимки агентом — отдельное расписание в среде агента; при сборе чаще раза в час '
          'разбирать каждую выжимку не нужно: разбор достаточно делать раз в час.')
    print('Канал тревог задан: о срочном сторож сообщит сам.' if kind != 'none' else
          'Канал тревог НЕ задан: о сбое оператор узнает только из разбора. Скажи ему это прямо; частый сбор без канала тревог и без разбора по расписанию смысла не имеет.')


def cmd_install(a):
    if not (a.confirmed_by or '').strip():
        sys.exit('нужен дословный ответ оператора на вопрос об установке расписания на этой машине: --confirmed-by "..."')
    l, asked, real = line()
    rc, cur, err = crontab(['-l'])
    if rc == 127 or (rc != 0 and 'no crontab' not in err.lower()):
        plan(schedule=None, schedule_note='планировщик машины недоступен: %s' % err[:160])
        sys.exit('Планировщик этой машины недоступен: %s\nНичего не установлено, согласие в журнал не записано. Варианты для оператора: разрешить crontab этому пользователю; '
                 'поставить ту же строку в другой планировщик машины (systemd timer, планировщик задач) — тогда запиши, что выбрано; либо запускать сбор из сессии агента, '
                 'зная, что он работает, только пока сессия открыта. В любом из этих случаев шаг 8 закрывается как partial.' % err[:200])
    kept = [x for x in (cur if rc == 0 else '').split('\n') if x.strip() and MARK not in x]
    rc2, _, err2 = crontab(['-'], '\n'.join(kept + [l]) + '\n')
    if rc2 != 0:
        plan(schedule=None, schedule_note='crontab отказал: %s' % err2[:160])
        sys.exit('crontab не принял расписание: %s. Ничего не установлено.' % err2[:200])
    plan(schedule=l, interval_minutes=real, schedule_installed_at=c.now(), schedule_note='')
    c.confirm('установка расписания сторожа инстанса в crontab этой машины (раз в %s мин)' % real, a.confirmed_by)
    print('Расписание установлено: раз в %s мин. Первое срабатывание проверь командой status после ближайшего срока.' % real)
    print('Приостановить: python3 scripts/watch_schedule.py remove --confirmed-by "…" (или закомментировать строку с пометкой %s в crontab -e).' % MARK)


def cmd_remove(a):
    if not (a.confirmed_by or '').strip():
        sys.exit('нужен дословный ответ оператора: --confirmed-by "..."')
    rc, cur, err = crontab(['-l'])
    if rc != 0:
        sys.exit('crontab не читается: %s' % err[:200])
    kept = [x for x in cur.split('\n') if x.strip() and MARK not in x]
    rc2, _, err2 = crontab(['-'], '\n'.join(kept) + ('\n' if kept else ''))
    if rc2 != 0:
        sys.exit('crontab не принял изменение: %s' % err2[:200])
    plan(schedule=None, schedule_note='расписание снято %s' % c.now()[:16])
    c.confirm('снятие расписания сторожа инстанса с этой машины', a.confirmed_by); print('Расписание снято. Сбор данных по расписанию больше не идёт.')


def cmd_status(_):
    p = c.load_state('watcher.json', {}) or {}
    rc, cur, _ = crontab(['-l'])
    present = rc == 0 and any(MARK in x and not x.lstrip().startswith('#') for x in cur.split('\n'))
    sp = os.path.join(c.PACK, 'watcher', 'state.json')
    last = (__import__('json').load(open(sp)) if os.path.exists(sp) else {}).get('last_cron_run') or ''
    print('В crontab этой машины: %s' % ('строка сторожа есть' if present else 'строки сторожа НЕТ'))
    if p.get('schedule_note'):
        print('Пометка: %s' % p['schedule_note'])
    inst = p.get('schedule_installed_at') or ''
    if not present:
        print('Расписание в планировщике этой машины НЕ установлено. Говори оператору именно так.'); sys.exit(1)
    if not last or (inst and last[:19] <= inst[:19]):
        print('Самостоятельных срабатываний после установки ещё не было — говори оператору «расписание установлено, первое срабатывание не подтверждено».')
        sys.exit(0)
    print('Последнее срабатывание по расписанию: %s UTC.' % last[:16].replace('T', ' '))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(); sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('show'); sub.add_parser('status')
    for n in ('install', 'remove'):
        sub.add_parser(n).add_argument('--confirmed-by', default='')
    a = ap.parse_args()
    {'show': cmd_show, 'install': cmd_install, 'remove': cmd_remove, 'status': cmd_status}[a.cmd](a)
