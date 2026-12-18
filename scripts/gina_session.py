#!/usr/bin/env python3
"""Сессия владельца инстанса Gina: вход через SSO тем же путём, каким входит интерфейс, без браузера.

Зачем. Предпросмотр ветки методологии и переключение источника промптов ядро разрешает только человеку,
вошедшему в интерфейс (роль администратора платформы либо доступ к этому инстансу). Отдельного «токена
владельца», который можно выпустить и положить в файл, у Gina нет; персональному токену API эти вызовы закрыты
при любых правах. Поэтому мастер входит под учётной записью оператора — только с его согласия.

  python3 scripts/gina_session.py config                              — как инстанс проверяет вход (без входа)
  python3 scripts/gina_session.py check                               — войти и показать: кто вошёл, разрешён ли предпросмотр (ничего не меняет)
  python3 scripts/gina_session.py allow --confirmed-by "<ответ>"      — записать согласие оператора на вход; с этого момента скрипты входят сами
  python3 scripts/gina_session.py forbid                              — отозвать согласие

Логин и пароль — только в файле ~/.gina-poc/gina-ui.env (GINA_UI_USER, GINA_UI_PASSWORD, права 600); вписывает оператор.
Ключ сессии живёт несколько минут, хранится только в памяти процесса и нигде не печатается.
"""
import base64, hashlib, html, http.cookiejar, json, os, re, secrets, sys, time, urllib.error, urllib.parse, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as c

UI_ENV = 'gina-ui.env'
_cache = {}


class SessionError(Exception):
    """Вход не удался. Текст годится для показа оператору; секретов в нём нет."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b'=').decode()


def _open(opener, url, data=None, timeout=30):
    """(код, заголовки, текст); перенаправления не выполняются — они нужны нам как ответ."""
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode() if data is not None else None,
                                 headers={'User-Agent': 'gina-poc-wizard', 'Accept': 'text/html,application/json'})
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.headers, r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read().decode('utf-8', 'replace')
    except Exception as e:
        raise SessionError('нет связи с %s: %s' % (urllib.parse.urlsplit(url).netloc, type(e).__name__))


def auth_config(base):
    st, d = c.http('GET', base + '/api/auth/config', timeout=20)
    if st != 200 or not isinstance(d, dict):
        raise SessionError('инстанс не отдал настройки входа (/api/auth/config → %s)' % (st or 'нет связи'))
    return d


def credentials():
    e = c.load_env(UI_ENV)
    return (e.get('GINA_UI_USER') or '').strip(), e.get('GINA_UI_PASSWORD') or ''


def available():
    u, p = credentials()
    return bool(u and p)


def login(base, user, password):
    """Вход по коду авторизации с PKCE — как у интерфейса. Возвращает {'access_token', 'refresh_token', 'exp', …} либо None,
    если инстанс вход не проверяет (тогда ключ не нужен вовсе)."""
    cfg = auth_config(base)
    if cfg.get('mode') != 'oidc':
        return None
    verifier = _b64(secrets.token_bytes(48)); state = _b64(secrets.token_bytes(24)); redirect = base + '/ui/'
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), _NoRedirect())
    q = {'response_type': 'code', 'client_id': cfg['client_id'], 'redirect_uri': redirect,
         'scope': ' '.join(cfg.get('scopes') or ['openid', 'profile', 'email']), 'state': state, 'nonce': _b64(secrets.token_bytes(24)),
         'code_challenge_method': 'S256', 'code_challenge': _b64(hashlib.sha256(verifier.encode()).digest())}
    st, hd, page = _open(opener, cfg['authorization_endpoint'] + '?' + urllib.parse.urlencode(q))
    if st != 200:
        raise SessionError('страница входа не открылась (HTTP %s)' % st)
    m = re.search(r'<form[^>]*id="kc-form-login"[^>]*action="([^"]+)"', page) or re.search(r'<form[^>]*action="([^"]+)"[^>]*id="kc-form-login"', page)
    if not m or 'name="password"' not in page:
        raise SessionError('на странице входа нет формы «логин и пароль»: вход идёт через внешнего провайдера или в несколько шагов — '
                           'мастер так войти не умеет')
    st, hd, body = _open(opener, html.unescape(m.group(1)), {'username': user, 'password': password, 'credentialId': ''})
    loc = hd.get('Location') or ''
    if st == 200:
        if 'name="password"' in body:
            raise SessionError('логин или пароль не приняты')
        raise SessionError('после пароля вход требует ещё одного шага (второй фактор, смена пароля, согласие) — мастер так войти не умеет')
    if st not in (302, 303) or not loc.startswith(redirect):
        raise SessionError('вход не завершился (HTTP %s): требуется шаг, которого мастер не умеет' % st)
    back = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(loc).query))
    if back.get('state') != state or not back.get('code'):
        raise SessionError('сервис входа вернул неожиданный ответ%s' % ((': ' + back['error']) if back.get('error') else ''))
    st, _, raw = _open(opener, cfg['token_endpoint'], {'grant_type': 'authorization_code', 'client_id': cfg['client_id'], 'code': back['code'],
                                                        'redirect_uri': redirect, 'code_verifier': verifier})
    try:
        tok = json.loads(raw)
    except ValueError:
        tok = {}
    if st != 200 or not tok.get('access_token'):
        raise SessionError('сервис входа не выдал ключ сессии (HTTP %s%s)' % (st, (': ' + str(tok.get('error'))) if tok.get('error') else ''))
    tok['exp'] = time.time() + int(tok.get('expires_in') or 60); tok['_cfg'] = cfg
    return tok


def _refresh(tok):
    cfg = tok['_cfg']
    opener = urllib.request.build_opener(_NoRedirect())
    st, _, raw = _open(opener, cfg['token_endpoint'], {'grant_type': 'refresh_token', 'client_id': cfg['client_id'], 'refresh_token': tok['refresh_token']})
    try:
        new = json.loads(raw)
    except ValueError:
        new = {}
    if st != 200 or not new.get('access_token'):
        return None
    new.setdefault('refresh_token', tok['refresh_token']); new['exp'] = time.time() + int(new.get('expires_in') or 60); new['_cfg'] = cfg
    return new


def bearer(base):
    """Действующий ключ сессии для заголовка Authorization. '' — инстанс вход не проверяет. SessionError — войти не удалось."""
    tok = _cache.get(base)
    if tok is not None and tok.get('exp', 0) - 20 > time.time():
        return tok['access_token']
    if tok and tok.get('refresh_token'):
        new = _refresh(tok)
        if new:
            _cache[base] = new; return new['access_token']
    user, password = credentials()
    if not (user and password):
        raise SessionError('файл %s не заполнен (GINA_UI_USER, GINA_UI_PASSWORD)' % os.path.join(c.SECRETS, UI_ENV))
    tok = login(base, user, password)
    if tok is None:
        _cache[base] = {'access_token': '', 'exp': time.time() + 3600}; return ''
    _cache[base] = tok
    return tok['access_token']


def cmd_config():
    base = c.load_env('gina.env', must=True)['GINA_URL'].rstrip('/')
    cfg = auth_config(base)
    if cfg.get('mode') != 'oidc':
        print('Инстанс вход не проверяет (режим «%s»): предпросмотр и переключение доступны без входа.' % cfg.get('mode')); return
    print('Инстанс проверяет вход через SSO: %s' % cfg.get('issuer'))
    print('Предпросмотр ветки и переключение источника промптов разрешены только вошедшему человеку с доступом к инстансу; персональному токену API — нет.')


def probe(base):
    """Вход и проверка, что этой учётной записи разрешён предпросмотр. Возвращает (кто вошёл, текст результата) либо бросает SessionError."""
    b = bearer(base)
    h = {'Authorization': 'Bearer ' + b} if b else {}
    st, me = c.http('GET', base + '/api/auth/me', h, timeout=30)
    who = (me.get('username') or me.get('display_name') or me.get('subject')) if st == 200 and isinstance(me, dict) else None
    st, ps = c.http('GET', base + '/api/prompt-source', h, timeout=30)
    if st != 200 or not isinstance(ps, dict):
        raise SessionError('вход выполнен%s, но доступа к этому инстансу у учётной записи нет: чтение источника промптов → HTTP %s%s'
                           % ((' как ' + str(who)) if who else '', st, (' (%s)' % ps.get('code')) if isinstance(ps, dict) and ps.get('code') else ''))
    cfg = ps.get('config') or {}
    if not (cfg.get('project') and cfg.get('branch')):
        return who, 'вход выполнен; предпросмотр не проверялся: у инстанса не задан источник промптов в Git'
    st, pv = c.http('POST', base + '/api/prompt-source/preview', h, {'instance_id': cfg.get('instance_id'), 'project': cfg['project'], 'branch': cfg['branch']}, timeout=180)
    if st != 200 or not isinstance(pv, dict):
        raise SessionError('вход выполнен%s, но предпросмотр этой учётной записи не разрешён: HTTP %s%s'
                           % ((' как ' + str(who)) if who else '', st, (' (%s)' % pv.get('code')) if isinstance(pv, dict) and pv.get('code') else ''))
    return who, 'предпросмотр разрешён (проверено на ветке, которую инстанс читает сейчас: %s@%s; ничего не применено)' % (cfg['project'], cfg['branch'])


def cmd_check():
    base = c.load_env('gina.env', must=True)['GINA_URL'].rstrip('/')
    try:
        who, note = probe(base)
    except SessionError as e:
        sys.exit('ВХОД НЕ ГОДИТСЯ: %s' % e)
    print('Вход выполнен%s: %s.' % ((' как ' + str(who)) if who else '', note))
    if not c.session_allowed():
        print('Согласие оператора на вход ещё не записано: скрипты наката входить не будут, пока не выполнено  gina_session.py allow --confirmed-by "<ответ>".')


def cmd_allow(confirmed_by):
    if not (confirmed_by or '').strip():
        sys.exit('нужен дословный ответ оператора на вопрос «входить в Gina под вашей учётной записью для предпросмотра веток и переключения инстанса?»: --confirmed-by "..."')
    if not available():
        sys.exit('файл %s не заполнен. Логин и пароль (GINA_UI_USER, GINA_UI_PASSWORD) оператор вписывает сам; права файла 600. Согласие не записано.'
                 % os.path.join(c.SECRETS, UI_ENV))
    base = c.load_env('gina.env', must=True)['GINA_URL'].rstrip('/')
    try:
        who, note = probe(base)
    except SessionError as e:
        sys.exit('ВХОД НЕ ГОДИТСЯ: %s.\nСогласие не записано. Другой путь: оператор делает предпросмотр и переключение сам в интерфейсе (%s).' % (e, c.UI_ENGINES))
    c.save_state('session.json', {'allowed': True, 'ts': c.now(), 'user': who})
    c.confirm('вход в интерфейс Gina под учётной записью оператора%s — для предпросмотра веток и переключения инстанса' % ((' (%s)' % who) if who else ''), confirmed_by)
    print('Записано. Вход выполнен%s: %s.' % ((' как ' + str(who)) if who else '', note))
    print('Дальше скрипты входят сами, когда ядро требует вошедшего человека. Каждое влитие и переключение по-прежнему спрашивается отдельно.')
    print('Отозвать: python3 scripts/gina_session.py forbid — и предложи оператору удалить файл %s.' % os.path.join(c.SECRETS, UI_ENV))


def cmd_forbid():
    c.save_state('session.json', {'allowed': False, 'ts': c.now()})
    c.note_decision(1, 'вход под учётной записью оператора отозван')
    print('Записано: мастер под учётной записью оператора больше не входит. Файл %s оператор удаляет сам.' % os.path.join(c.SECRETS, UI_ENV))


if __name__ == '__main__':
    a = sys.argv[1:]
    if a == ['check']: cmd_check()
    elif a == ['config']: cmd_config()
    elif a[:1] == ['allow'] and len(a) == 3 and a[1] == '--confirmed-by': cmd_allow(a[2])
    elif a == ['allow']: cmd_allow('')
    elif a == ['forbid']: cmd_forbid()
    else: sys.exit(__doc__)
