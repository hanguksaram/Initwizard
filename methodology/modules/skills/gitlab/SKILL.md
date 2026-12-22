# GitLab: код, изменения, проверка

В этом проекте «изменение» — merge request, «автоматическая проверка проекта» — пайплайн. Какие репозитории, ветки и люди — в навыке `project`.

API: `http://gina-evd:8080/gitlab/api/v4/…` — обычный API GitLab. Клон и пуш: `http://gina-evd:8080/gitlab/<путь репозитория>.git`. Ключ подставляет платформа.

```bash
G=http://gina-evd:8080/gitlab/api/v4
curl -s "$G/projects/<группа%2Fрепозиторий>" | jq '{id, path_with_namespace, default_branch, web_url}'   # репозиторий — по точному пути, не поиском
curl -s "$G/projects/<id>/merge_requests?state=opened&per_page=50" | jq '.[] | {iid, title, source_branch}'  # что сейчас меняют другие
```

## Предложить изменение

1. Клонируй только нужный репозиторий, в рабочую папку; история не нужна — с `--depth 50`. Автор коммитов — учётная запись платформы: `curl -s "$G/user" | jq '{name, commit_email}'`.
2. Ветку дела заводит analyst, первый коммит в ней — спецификация. Имя ветки требует ключ задачи, а его нет, — не выдумывай: спроси, к какой задаче отнести работу. Сообщение коммита — как в последних принятых; образца нет — `<КЛЮЧ>: <что сделано>`, без задачи — `<что сделано>`.
3. Перед пушем: `git diff --check`, в диффе нет лишних файлов, отладки и секретов.
4. Merge request открывает тот, кто первым отправил работу после analyst-а, сразу после пуша:

```bash
curl -s -X POST "$G/projects/<id>/merge_requests" -H 'Content-Type: application/json' \
  -d "$(jq -n --arg s '<ветка>' --arg t '<целевая ветка>' --arg title '<заголовок>' --arg d "$(cat описание.md)" '{source_branch: $s, target_branch: $t, title: $title, description: $d}')" | jq '{iid, state}'
```

В описание добавь, зачем изменение: просьба или ключ задачи. Один merge request на дело в каждую целевую ветку каждого репозитория; следующая часть работы идёт в ту же ветку, описание дополняй.

Ветку и номер merge request назови в итоге: по ним дело найдут события из GitLab.
Ссылки для людей: `<адрес GitLab из навыка project>/<путь репозитория>/-/merge_requests/<iid>`, файл в ветке — `…/-/blob/<ветка>/<файл>`. Адрес `gina-evd` человеку не откроется.

## Прочитать проверку

```bash
curl -s "$G/projects/<id>/pipelines?ref=<ветка>&per_page=3" | jq '.[] | {id, status, sha: .sha[0:8]}'
curl -s "$G/projects/<id>/pipelines/<номер>/jobs?per_page=50" | jq '.[] | {id, name, status, failure_reason, allow_failure}'
curl -s "$G/projects/<id>/jobs/<id шага>/trace" | tail -60
```

- Пустой список — проверки нет; это не «зелёная». Шаг ждёт исполнителя (`stuck_pending…`) — это среда, а не твоя правка. Пайплайн зелёный, а шаг с `allow_failure` упал — назови его. Пайплайн в статусе `scheduled` или `manual` не жди.
- Числа тестов: `curl -s "$G/projects/<id>/pipelines/<номер>/test_report_summary" | jq '.total'`. В `skipped` вместе пропущенные и ожидаемо упавшие. Ни одного нужного теста — прогона не было, даже если он зелёный.
- Файл из артефактов: `$G/projects/<id>/jobs/<id шага>/artifacts/<путь к файлу>` — по одному; архив целиком через этот адрес не скачается.
- «То же падает и без меня» — сравни журналы шага в своей и в целевой ветке: упасть должно то же самое, а не просто тот же шаг.

Запустить проверку самому, с переменными, — например автотесты на стенде (какие переменные — в навыке `project`):

```bash
curl -s -X POST "$G/projects/<id>/pipeline" -H 'Content-Type: application/json' \
  -d '{"ref": "<ветка>", "variables": [{"key": "<ИМЯ>", "value": "<значение>"}]}' | jq '{id, sha, status, message}'
```

Идёт дольше 10 минут — попроси платформу разбудить дело и закончи заход:

```bash
curl -s -X POST http://gina-evd:8080/api/memory -H 'Content-Type: application/json' -d "$(jq -n \
  --arg sc '<SC_ID>' --argjson pid <id репозитория> --arg ref '<ветка>' --arg sha "$(git rev-parse HEAD)" --argjson p <номер пайплайна или null> --arg note '<что ждём>' \
  '{data: {kind: "build-watch", sc_id: $sc, project_id: $pid, ref: $ref, sha: $sha, pipeline: $p, note: $note}}')" | jq '{id}'
```

`sha` — все 40 знаков, иначе заявка молча пропадёт; запускал сам — `ref` и `sha` из ответа на запуск. Перезапустил один шаг — сначала дождись, что пайплайн снова `running`.
`ИСХОД: ЖДУ — пайплайн <номер>, заявка <id>`. После побудки прочитай пайплайн сам. В навыке `project` сказано, что побудки по сборке нет, — заявку не подавай: сдай сделанное и напиши, что пайплайн ещё идёт.

## Вердикт

reviewer и tester пишут его комментарием: `POST $G/projects/<id>/merge_requests/<iid>/notes` с телом `{"body": "…"}`.

## Влить

Только если это разрешено агентам в навыке `project` или прямо велел человек. Прямо в основную ветку и в теги не пушь никогда.

```bash
curl -s "$G/projects/<id>/merge_requests/<iid>" | jq '{state, sha, detailed_merge_status, has_conflicts}'
curl -s -X PUT "$G/projects/<id>/merge_requests/<iid>/merge" -H 'Content-Type: application/json' -d '{"sha": "<проверенный коммит>"}' | jq '{state, merge_commit_sha, message}'
```

- `state` стал `merged` — прочитай пайплайн целевой ветки: упал из-за этой правки — верни на доработку.
- Целевая ветка ушла вперёд без конфликта — вливай как есть. GitLab требует обновить (`need_rebase`) — `PUT …/merge_requests/<iid>/rebase`, дождись пайплайна и влей новый коммит; заново ничего не проверяй. Конфликт: tester возвращает, разбирает автор изменения: в продукте — developer, в автотестах — autotest-developer.
- Конфликта нет, а GitLab не вливает (401, 403, 404, 405, нужно одобрение) — не возвращай: передай человеку и скажи об этом в ответе заказчику.

## Передать человеку

`PUT $G/projects/<id>/merge_requests/<iid>` с телом `{"reviewer_ids": [<id>]}`; id — `curl -s "$G/users?username=<логин>"`. Кому: названному в просьбе; иначе владельцу файлов (CODEOWNERS); иначе ревьюеру из навыка `project`. Никого нет или GitLab отказал — не подбирай: скажи об этом в ответе заказчику и попроси закрепить ревьюера.
