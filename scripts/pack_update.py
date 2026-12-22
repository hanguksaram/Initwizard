#!/usr/bin/env python3
"""Обновление пакета на месте — в том числе посреди установки.

Запускается ИЗ НОВОЙ версии пакета и кладёт её файлы в каталог, где идёт (или уже прошла) установка:

  python3 <новая версия>/scripts/pack_update.py apply --to <каталог установки> [--dry-run]

Что переживает обновление: журнал мастера и всё состояние (state/), составленные навыки проекта, настройки и данные сторожа,
секреты (они вне каталога). Каталог установки остаётся на месте — на его путь ссылается расписание сторожа.
Файл поставки, который правили на месте (например, watcher/watch.py на шаге 5), заменяется новым; прежняя копия
сохраняется в state/update-backup/<время>/ — правки переносятся вручную.

  python3 scripts/pack_update.py check              — какие файлы поставки в ЭТОМ каталоге изменены на месте
  python3 scripts/pack_update.py manifest [--check] — для сопровождающего пакета: пересобрать (проверить) MANIFEST.sha256

После обновления: новая сессия агента в каталоге установки и «прочитай HANDOFF.md» — журнал покажет блок «ПАКЕТ ОБНОВЛЁН».
"""
import argparse, hashlib, json, os, shutil, subprocess, sys, time

PACK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = 'MANIFEST.sha256'
# То, что создаёт мастер: в поставку не входит и обновлением не трогается ни при каких условиях.
KEEP = ('state/', 'watcher/runs/', 'watcher/config.json', 'watcher/state.json', 'watcher/outbox.json', 'watcher/cron.log',
        'watcher/watch.reference.py', '.git/') + tuple(
    # составленные навыки проекта; files/ — прежнее место (до версии 2026.12.22): оттуда мастер берёт уже собранные сведения
    'methodology/%s/skills/%s/SKILL.md' % (d, n) for d in ('project', 'files') for n in ('project', 'code-conventions', 'product-ui', 'autotest-repo'))


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 16), b''):
            h.update(chunk)
    return h.hexdigest()


def kept(rel):
    return any(rel == k or (k.endswith('/') and rel.startswith(k)) for k in KEEP) or rel.endswith('.env') or '__pycache__/' in rel or rel.endswith('.pyc')


def read_manifest(root):
    p = os.path.join(root, MANIFEST)
    if not os.path.exists(p):
        return None
    out = {}
    for line in open(p, encoding='utf-8'):
        line = line.rstrip('\n')
        if line and not line.startswith('#'):
            h, rel = line.split('  ', 1); out[rel] = h
    return out


def version(root):
    p = os.path.join(root, 'VERSION')
    return open(p, encoding='utf-8').read().strip() if os.path.exists(p) else ''


def shipped(root):
    """Файлы поставки по git (у сопровождающего) — без MANIFEST и без того, что создаёт мастер."""
    r = subprocess.run(['git', '-C', root, 'ls-files', '--cached', '--others', '--exclude-standard'], capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit('manifest собирается только в клоне репозитория пакета (git): %s' % r.stderr.strip()[:200])
    return sorted(f for f in r.stdout.split('\n') if f and f != MANIFEST and not kept(f) and os.path.isfile(os.path.join(root, f)))


def build_manifest(root):
    return ''.join('%s  %s\n' % (sha(os.path.join(root, f)), f) for f in shipped(root))


def cmd_manifest(a):
    text = '# Файлы поставки версии %s и их отпечатки. По нему обновление отличает правку на месте от смены версии.\n' % version(PACK) + build_manifest(PACK)
    p = os.path.join(PACK, MANIFEST)
    old = open(p, encoding='utf-8').read() if os.path.exists(p) else ''
    if a.check:
        if old != text:
            sys.exit('MANIFEST.sha256 устарел: выполни  python3 scripts/pack_update.py manifest  (и проверь VERSION и CHANGES.md)')
        print('MANIFEST.sha256 соответствует файлам, версия %s' % version(PACK)); return
    open(p, 'w', encoding='utf-8').write(text)
    print('MANIFEST.sha256 %s: файлов %d, версия %s' % ('обновлён' if old != text else 'без изменений', text.count('\n') - 1, version(PACK)))


def local_changes(root):
    """(изменены на месте, удалены) относительно манифеста этого каталога; None — манифеста нет."""
    m = read_manifest(root)
    if m is None:
        return None
    changed = sorted(f for f, h in m.items() if os.path.exists(os.path.join(root, f)) and sha(os.path.join(root, f)) != h)
    gone = sorted(f for f in m if not os.path.exists(os.path.join(root, f)))
    return changed, gone


def cmd_check(_):
    r = local_changes(PACK)
    if r is None:
        sys.exit('В этом каталоге нет MANIFEST.sha256: версия пакета старше отметок версий, отличить правки на месте нельзя.')
    changed, gone = r
    print('Версия пакета: %s' % (version(PACK) or 'не отмечена'))
    print('Файлы поставки, изменённые на месте: %s' % (', '.join(changed) or 'нет'))
    if gone:
        print('Файлы поставки, которых нет на месте: %s' % ', '.join(gone))
    if changed:
        print('При обновлении они будут заменены новыми; прежние копии сохранятся в state/update-backup/ — правки переносятся вручную.')


def cmd_apply(a):
    src, dst = PACK, os.path.abspath(os.path.expanduser(a.to))
    new = read_manifest(src)
    if new is None:
        sys.exit('в новой версии (%s) нет MANIFEST.sha256 — это не готовая поставка пакета' % src)
    if not (os.path.isfile(os.path.join(dst, 'HANDOFF.md')) and os.path.isfile(os.path.join(dst, 'scripts', 'wizard_state.py'))):
        sys.exit('%s не похож на каталог пакета (нет HANDOFF.md и scripts/wizard_state.py). Укажи каталог, где идёт установка.' % dst)
    if os.path.realpath(src) == os.path.realpath(dst):
        sys.exit('новая версия и каталог установки — один и тот же каталог. Запускай скрипт из распакованной НОВОЙ версии: '
                 'python3 <новая версия>/scripts/pack_update.py apply --to <каталог установки>')
    bad = [f for f in new if not os.path.isfile(os.path.join(src, f)) or sha(os.path.join(src, f)) != new[f]]
    if bad:
        sys.exit('новая версия повреждена или распакована не полностью: не сходятся %s' % ', '.join(bad[:5]))
    old = read_manifest(dst); v_old, v_new = version(dst), version(src)
    add, same, replace, edited, stale = [], [], [], [], []
    for f in sorted(new):
        if kept(f):
            continue
        t = os.path.join(dst, f)
        if not os.path.exists(t): add.append(f)
        elif sha(t) == new[f]: same.append(f)
        else:
            replace.append(f)
            if old is not None and f in old and sha(t) != old[f]: edited.append(f)
    for f in sorted(old or {}):
        if f not in new and not kept(f) and os.path.isfile(os.path.join(dst, f)):
            stale.append(f)
            if sha(os.path.join(dst, f)) != old[f]: edited.append(f)
    print('Обновление пакета в %s: версия %s → %s' % (dst, v_old or 'не отмечена (старше отметок версий)', v_new))
    print('  новых файлов: %d; заменяется: %d; без изменений: %d; убирается (нет в новой версии): %d' % (len(add), len(replace), len(same), len(stale)))
    if old is None and replace:
        print('  В каталоге установки нет списка файлов прежней версии, поэтому отличить правку на месте от смены версии нельзя: '
              'копии ВСЕХ заменяемых файлов будут сохранены.')
    if edited:
        print('  ИЗМЕНЕНЫ НА МЕСТЕ и будут заменены (копии сохранятся, правки переносятся вручную): %s' % ', '.join(edited))
    print('  не трогается: журнал и состояние (state/), составленные навыки проекта, настройки и данные сторожа, секреты')
    if not (add or replace or stale):
        print('Каталог установки уже на версии %s — делать нечего.' % v_new); return
    if a.dry_run:
        print('Пробный прогон: ничего не изменено.'); return
    ts = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime()); backup = os.path.join(dst, 'state', 'update-backup', ts)
    for f in replace + stale:
        os.makedirs(os.path.dirname(os.path.join(backup, f)), exist_ok=True); shutil.copy2(os.path.join(dst, f), os.path.join(backup, f))
    for f in add + replace:
        os.makedirs(os.path.dirname(os.path.join(dst, f)) or dst, exist_ok=True); shutil.copy2(os.path.join(src, f), os.path.join(dst, f))
    for f in stale:
        os.remove(os.path.join(dst, f)); d = os.path.dirname(f)
        while d and not os.listdir(os.path.join(dst, d)):    # опустевшие каталоги прежней версии только сбивают с толку
            os.rmdir(os.path.join(dst, d)); d = os.path.dirname(d)
    shutil.copy2(os.path.join(src, MANIFEST), os.path.join(dst, MANIFEST))
    os.makedirs(os.path.join(dst, 'state'), exist_ok=True)
    json.dump({'ts': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()), 'from': v_old, 'to': v_new, 'added': add, 'replaced': replace, 'removed': stale,
               'edited_in_place': edited, 'edited_known': old is not None, 'backup': os.path.relpath(backup, dst) if (replace or stale) else ''},
              open(os.path.join(dst, 'state', 'update.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('Готово. Прежние копии заменённых файлов: %s' % (os.path.relpath(backup, dst) if (replace or stale) else 'не понадобились'))
    print('Дальше: откройте НОВУЮ сессию агента в каталоге %s и скажите «прочитай HANDOFF.md». Агент увидит в журнале блок «ПАКЕТ ОБНОВЛЁН» '
          'и продолжит с того же шага. Старую сессию не продолжайте: в ней агент помнит прежние инструкции.' % dst)
    print('Распакованную новую версию (%s) после этого можно удалить.' % src)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('apply'); p.add_argument('--to', required=True); p.add_argument('--dry-run', action='store_true')
    sub.add_parser('check')
    sub.add_parser('manifest').add_argument('--check', action='store_true')
    a = ap.parse_args()
    {'apply': cmd_apply, 'check': cmd_check, 'manifest': cmd_manifest}[a.cmd](a)
