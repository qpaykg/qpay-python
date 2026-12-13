# qpaykg для Python

Синхронный серверный клиент тестовых счетов QPay в Кыргызстане. Python 3.11+, стандартная библиотека, типизированные результаты. Зависимостей времени выполнения нет.

**Только учебный режим `test`, валюта KGS.** Связи с банком, движения денег и вебхуков нет. В течение 30 минут гость сам открывает страницу счёта и подтверждает учебный платёж. SDK не переходит по ссылке и не может подтвердить платёж.

## Быстрый старт из пустой папки

Понадобятся Git, Python 3.11+ с `venv` и `pip`, Bash и браузер на этой же машине. Установите версию по тегу GitHub, не из PyPI:

```bash
mkdir qpay-python-demo && cd qpay-python-demo
python3 -m venv .venv
source .venv/bin/activate
python -m pip install 'qpaykg @ git+https://github.com/qpaykg/qpay-python.git@v1.0.1'
```

Владелец выпускает и отзывает ключ в кабинете интеграций QPay. Введите его без эха в том же терминале (без трассировки команд). Для обычного запуска оставьте адрес по умолчанию:

```bash
unset QPAY_BASE_URL
read -r -s -p 'Ключ QPay: ' QPAY_API_KEY; printf '\n'
export QPAY_API_KEY
```

Сохраните следующий пример как `demo.py` в новой папке. Это также [examples/demo.py](examples/demo.py) в репозитории. Нужна приватная папка, не каталог веб-сервера.

```python
import os
from pathlib import Path

from qpaykg import QPayClient, QPayError

# В приложении загрузите эти значения из БД, не генерируйте их при повторе.
ORDER = dict(order_id="demo-python-001", amount="125.50", description="Учебный заказ")


def create(client):
    try:
        return client.create_checkout(**ORDER)
    except QPayError as e:
        if e.kind not in ("network", "timeout") or e.status not in (None, 200):
            raise
        return client.create_checkout(**ORDER)  # Один повтор с теми же условиями.


def wait_for_guest(url):
    file = Path("qpay-guest.html")
    link = f'<meta charset="utf-8"><a rel="noreferrer" href="{url}">Открыть счёт</a>'
    fd = os.open(file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(link)
        input("Откройте qpay-guest.html, подтвердите на странице и нажмите Enter. ")
    finally:
        file.unlink()


def main():
    client = QPayClient()
    first = create(client)
    if first["status"] == "pending":
        wait_for_guest(first["checkoutUrl"])

    current = client.get_checkout(ORDER["order_id"])
    if (current["orderId"] != ORDER["order_id"] or current["amount"] != ORDER["amount"]
            or current["description"] != ORDER["description"]
            or current["checkoutUrl"] != first["checkoutUrl"]
            or current["expiresAt"] != first["expiresAt"]
            or (first["status"] == "expired" and current["status"] != "expired")
            or (first["receipt"] is not None and first["receipt"] != current["receipt"])):
        raise SystemExit("Сверка не пройдена.")
    if current["status"] == "confirmed" and current["receipt"]:
        # Здесь сохраните id и confirmedAt квитанции один раз для этого заказа.
        print("Учебное подтверждение проверено.")
    else:
        print("Срок истёк." if current["status"] == "expired" else "Ожидается подтверждение.")


if __name__ == "__main__":
    try:
        main()
    except QPayError as e:
        raise SystemExit(f"QPay: {e.kind} {e.status or '—'}") from None
    except (OSError, EOFError):
        raise SystemExit("Проверьте файл примера и доступ к терминалу.") from None
```

```bash
python demo.py
```

Если счёт ожидает подтверждения, откройте **файл** `qpay-guest.html` в браузере, перейдите по ссылке, подтвердите учебный платёж и вернитесь в терминал. Нажмите Enter: пример удалит файл и запросит статус с сервера. Enter сам по себе ничего не подтверждает. Если счёт уже подтверждён или истёк, пример сразу выполнит сверку.

Файл создаётся без перезаписи, с правами `0600` на Unix. При аварийной остановке удалите оставшийся файл перед повторным запуском. После работы выполните `unset QPAY_API_KEY`. Не отправляйте ключ в браузер, не записывайте ключ, заголовки, ссылку гостя, ответы целиком или квитанции в логи. В приложении отдавайте `checkoutUrl` только гостю соответствующего заказа.

## Встраивание в сервер

```python
from qpaykg import QPayClient

client = QPayClient(timeout=10)
first = client.create_checkout(order_id="shop-42", amount="15", description="Урок")
# Позже, после действия гостя:
current = client.get_checkout(first["orderId"])
```

- `QPayClient(api_key=None, *, base_url=None, timeout=10)`: по умолчанию ключ берётся из `QPAY_API_KEY` (обязателен), адрес — из `QPAY_BASE_URL` либо `https://builder.qpay.kg`. Явные значения имеют приоритет. Таймаут — положительное число секунд, по умолчанию 10; действует и на чтение тела.
- Безопасный адрес API — `https://builder.qpay.kg` без пути, данных пользователя, запроса и фрагмента. Можно поставить завершающий `/`. Для локального сервера с **фиктивным ключом** можно явно задать, например, `QPAY_BASE_URL=http://127.0.0.1:8080` (разрешены HTTP/HTTPS на `127.x.x.x`, `[::1]` и `localhost`). Не берите адрес из пользовательского запроса.
- `create_checkout(order_id, amount, description)` выполняет `PUT /v1/orders/{orderId}/checkout` с JSON из двух полей: `amount`, `description`. `get_checkout(order_id)` выполняет GET по тому же пути без тела. Оба запроса используют `Authorization: Bearer …`, без cookie и переходов по редиректам.
- `order_id` — строго `^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$`. Сумма — **строка**, больше нуля, до 12 цифр в целой части без ведущих нулей, кроме самого `0`. После необязательной точки — одна или две цифры. `"15"` станет `"15.00"`, `"0.1"` — `"0.10"`. Не передавайте `float` или `int`. Описание — непустая строка, не только пробелы, до 500 символов Unicode. Пробелы по краям сохраняются.

Оба метода возвращают типизированный словарь `Checkout`. Имена полей **как в JSON API**: `orderId`, `description`, `amount`, `currency: 'KGS'`, `mode: 'test'`, `checkoutUrl`, `expiresAt` (ISO 8601 UTC), `delivery: None`, `status` и `receipt`:

| `status` | `receipt` | Что делать |
| --- | --- | --- |
| `pending` | `None` | Передать ссылку гостю, позже снова сделать GET. |
| `confirmed` | `{"id": …, "confirmedAt": …}` | Сверить и учесть единственную квитанцию. Время — ISO 8601 UTC. |
| `expired` | `None` | Этот счёт больше не подтверждается. |

Клиент принимает только HTTP 200 с JSON по контракту (до 64 КиБ), проверяет заказ, поля, даты, статус и квитанцию, а на PUT также сумму и описание. Ссылка должна начинаться с нормализованного адреса настроенного API, затем `/c/<токен>`: один сегмент из латинских букв, цифр, `_` и `-`, без дополнительных параметров. При локальном API это локальный адрес и порт; ссылка на production не принимается. Для аннотаций из `qpaykg` доступны `Checkout`, `ConfirmedCheckout`, `UnconfirmedCheckout`, `Receipt` и `QPayErrorKind`.

## Повтор после обрыва и сверка

1. До первого PUT сохраните владельца, `order_id`, сумму с двумя знаками и точное описание. Если ответ потерян, сервер уже мог создать счёт. Повторите **тот же PUT** для того же владельца, как в `create` выше. Сам SDK не делает повторов. Если второй ответ тоже потерян, можно позже снова запустить пример с прежними значениями или запросить GET.
2. Уникальна пара `(владелец, order_id)`. Повтор возвращает тот же счёт и текущий статус даже после подтверждения или истечения срока. Нового срока не будет. Изменение условий даёт 409. Новый `order_id` нужен только для намеренно нового заказа.
3. Для сверки используйте серверный GET и данные своего заказа, а не сообщение браузера. Клиент не хранит заказы: сравните сумму и описание с БД. Учитывайте только `confirmed` с квитанцией. В одной транзакции привяжите `receipt["id"]` и `receipt["confirmedAt"]` к паре `(владелец, order_id)` и отметьте учебный заказ один раз. При повторе сравните оба поля с сохранёнными: совпадение не требует действия, расхождение или чужой ID квитанции — повод остановить обработку.

### Ошибки

`QPayError` содержит `kind` и `status` (HTTP-код или `None`, если его нет). `validation` — локальная проверка, `timeout` — истёк таймаут, `network` — сбой соединения, `http` — ошибка API с JSON `{"error": строка}`, `protocol` — неожиданный статус, редирект, повреждённый или несогласованный ответ. Текст сервера не переносится в исключение.

| HTTP | Действие |
| --- | --- |
| 400 | Проверить входные данные. |
| 401 | Проверить ключ и владельца. |
| 404 | GET не нашёл заказ этого владельца. Проверить сохранённый ID. |
| 409 | Не менять условия при повторе. Сверить исходный заказ. |
| 429 | Отложить запрос; не повторять в тесном цикле. |

Ошибка, в том числе `protocol` при HTTP 200, не является подтверждением.

## Автономные тесты

В корне репозитория, без установки пакетов и без ключа:

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Тесты поднимают локальный HTTP-сервер на случайном порту и не открывают ссылки гостя.
