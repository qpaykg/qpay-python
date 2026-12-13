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
