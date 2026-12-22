# Jira: задачи

Какой проект, какие статусы и какие переходы разрешены агентам — в навыке `project`.

API: `http://gina-evd:8080/jira/rest/api/2/…` — обычный API Jira. Ключ подставляет платформа.

Задача — первоисточник просьбы. Читай её целиком: описание, все комментарии, вложения, связи. Поздний комментарий заказчика отменяет раннее описание; комментарии технической учётной записи агентов — не постановка.

```bash
J=http://gina-evd:8080/jira/rest/api/2
curl -s "$J/issue/<КЛЮЧ>?fields=summary,description,status,issuetype,reporter,issuelinks,subtasks,attachment,comment" \
 | jq '{key, s: .fields.summary, status: .fields.status.name, reporter: .fields.reporter.name, links: [.fields.issuelinks[]? | (.outwardIssue.key // .inwardIssue.key)], d: .fields.description, comments: [.fields.comment.comments[] | {a: .author.name, t: .created, b: .body}]}'
curl -s "$J/issue/<КЛЮЧ>/transitions" | jq '.transitions[] | {id, name, to: .to.name}'
curl -s -X POST "$J/issue/<КЛЮЧ>/comment" -H 'Content-Type: application/json' -d "$(jq -n --arg b '<текст>' '{body: $b}')" | jq '{id}'
```

- Просьба называет ключ задачи — вопрос, «понял так» и ответ заказчику продублируй комментарием в ней; открыл merge request — оставь ссылку.
- Статус меняй только разрешённым переходом: «в работу» — когда начал делать, «на проверку людям» — когда изменение передано человеку. После смены перечитай статус. Не разрешено или перехода нет — оставь комментарий.
- Закрывать задачу, менять исполнителя, приоритет и описание нельзя.
