import asyncio
from functools import wraps
from types import SimpleNamespace
from unittest.mock import AsyncMock


def async_test(func):
    @wraps(func)
    def wrapper(*args, **kwargs):
        async def bounded():
            async with asyncio.timeout(3):
                return await func(*args, **kwargs)
        return asyncio.run(bounded())
    return wrapper


def api_mock():
    return SimpleNamespace(
        api_v1=SimpleNamespace(
            chats=SimpleNamespace(
                list_chats=AsyncMock(), list_messages=AsyncMock(),
                create_message_without_file=AsyncMock(return_value=SimpleNamespace(status_code=200)),
            ),
            orders=SimpleNamespace(
                last_sales=AsyncMock(), order_info=AsyncMock(), check_unique_code=AsyncMock(),
            ),
            products=SimpleNamespace(product_info=AsyncMock()),
        ),
        api_v2=SimpleNamespace(),
    )


def chat(id_i=1, last_message="first", email="buyer@example.test"):
    return dict(id_i=id_i, email=email, product=7, last_message=last_message)


def message(id=1, text="hello"):
    return dict(id=id, message=text, buyer=1, seller=0, date_written="2026-01-01", is_img=0)


def invoice(invoice_id=1, date="first"):
    return dict(invoice_id=invoice_id, date=date, product=dict(
        id=7, name="Product", price_rub=1, price_usd=1, price_eur=1, price_uah=None,
    ))


async def spin_until(predicate):
    while not predicate():
        await asyncio.sleep(0)


def snapshots(*responses):
    """Возвращает ответы API по очереди, затем повторяет последний: так ведёт себя неизменный снимок."""
    pending = list(responses)

    def respond(*args, **kwargs):
        return pending.pop(0) if len(pending) > 1 else pending[0]
    return respond
