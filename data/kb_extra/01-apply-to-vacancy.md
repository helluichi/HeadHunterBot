# Откликнуться на вакансию (API HH.ru) — главный метод

## Главное

Чтобы отправить отклик на вакансию, используется **один** метод:

```
POST https://api.hh.ru/negotiations
```

Это единственный правильный способ создать отклик. Других путей в API HH.ru нет.
Не используйте `/vacancies/{id}/applications`, `/applicants/.../responses`,
`/responses` — таких методов **не существует**.

## Параметры запроса

Передаются в теле как `application/x-www-form-urlencoded` (не JSON!):

| Параметр | Обязателен | Описание |
|---|---|---|
| `vacancy_id` | да | ID вакансии |
| `resume_id` | да | ID резюме соискателя |
| `message` | нет | Сопроводительное письмо |

## Заголовки

```
Authorization: Bearer ACCESS_TOKEN
HH-User-Agent: MyApp/1.0 (my@email.example)
Content-Type: application/x-www-form-urlencoded
```

`ACCESS_TOKEN` — OAuth-токен **пользователя** (не приложения): у токена
приложения нет доступа к резюме и откликам.

## Пример

```python
import httpx

response = httpx.post(
    "https://api.hh.ru/negotiations",
    headers={
        "Authorization": f"Bearer {access_token}",
        "HH-User-Agent": "MyApp/1.0 (my@email.example)",
    },
    data={
        "vacancy_id": vacancy_id,
        "resume_id": resume_id,
        "message": "Здравствуйте! Хочу откликнуться на вакансию.",
    },
    timeout=30,
)

if response.status_code == 201:
    print("Отклик отправлен:", response.json())
else:
    print("Ошибка:", response.status_code, response.json())
```

## Ответы

| Код | Значение |
|---|---|
| `201 Created` | Отклик создан; в теле — объект отклика |
| `400 Bad Request` | Неверные или отсутствующие параметры |
| `403 Forbidden` | Нет прав (вакансия недоступна этому резюме) |
| `409 Conflict` | Отклик этим резюме на эту вакансию уже существует |

## Частые ошибки

* `bad_authorization` — токен не передан или просрочен;
* `vacancy_id is required` / `resume_id is required` — не переданы обязательные параметры;
* `already_applied` — отклик уже отправлен;
* `resume_not_found` — резюме не принадлежит текущему пользователю;
* `limit_exceeded` — превышен лимит откликов.

## Как получить токен

1. Зарегистрировать приложение: https://dev.hh.ru/admin
2. Открыть в браузере страницу авторизации:
   `https://hh.ru/oauth/authorize?response_type=code&client_id=CLIENT_ID&redirect_uri=REDIRECT_URI`
3. Получить `code` из адреса после редиректа.
4. Обменять код на токен:

```
POST https://api.hh.ru/token
Content-Type: application/x-www-form-urlencoded

grant_type=authorization_code&client_id=CLIENT_ID&client_secret=SECRET&code=CODE
```

Ответ содержит `access_token`, `refresh_token`, `expires_in`.

## Сопутствующие методы

```
GET    /negotiations                  список откликов
GET    /negotiations?status=active    активные отклики
GET    /negotiations/{nid}            один отклик
GET    /negotiations/{nid}/messages   сообщения в отклике
POST   /negotiations/{nid}/messages   отправить сообщение (уже ПОСЛЕ отклика)
```

`POST /negotiations/{nid}/messages` — это **переписка внутри уже созданного
отклика**, а не отправка отклика. Не путать.

## Итог

Отправка отклика = `POST /negotiations` с `vacancy_id` и `resume_id`.
Всё остальное — работа с откликом после его создания.
