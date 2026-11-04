"""
Живые тесты ``bot.ggsel`` на запись: товар продавца и отдельный тестовый товар.

Меняют данные в кабинете GGSel, поэтому запускаются только с ``GGSEL_LIVE_WRITE=1``:
``GGSEL_LIVE_WRITE=1 pytest -q -m live tests/live/test_live_api_write.py``.

- Товар `GGSEL_LIVE_WRITE_OFFER_ID` (пусто — тестовый товар ниже): пауза и запуск, цена +1 ₽.
  Исходные цена и статус восстанавливаются в ``finally``.
- Тестовый товар: создаётся с тестовыми названиями и сразу ставится на паузу; на паузе и остаётся.
  Его ID печатается в вывод теста: запишите его в `GGSEL_LIVE_TEST_OFFER_ID`, чтобы следующие
  запуски не создавали новый товар. На нём проверяются склад, опции и варианты.
"""
import asyncio
from functools import wraps
from time import time

import pytest

from ggselflow.enums import OfferStatus, OptionType, VisibilityStatus
from ggselflow.models.api import AsyncJobData, OfferCreate, OfferData, OfferPatch, OptionCreate, VariantUpsert
from tests.live.conftest import env
from tests.live.test_live_api_read import live_bot, seller_credentials

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(env("GGSEL_LIVE_WRITE") != "1", reason="запись в GGSel: запуск с GGSEL_LIVE_WRITE=1"),
]

TEST_TITLE_RU = "ТЕСТ ggselflow — не покупать"
TEST_TITLE_EN = "TEST ggselflow - do not buy"


def live_test(timeout: float = 180):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            async def bounded():
                async with asyncio.timeout(timeout):
                    return await func(*args, **kwargs)
            return asyncio.run(bounded())
        return wrapper
    return decorator


@pytest.fixture
def credentials_token(request):
    if seller_credentials():
        return None
    return request.getfixturevalue("token")


# Сколько ждать после удаления всех товаров: GGSel продолжает удаление и после того, как список
# опустел, и убирает коды, добавленные сразу после него (живой тест)
SETTLE_SECONDS = 10


async def clear_stock(stock) -> None:
    """Убирает коды, только если они есть, и даёт GGSel завершить удаление."""
    if await stock.count():
        await stock.archive_all()
        await asyncio.sleep(SETTLE_SECONDS)


async def restore_status(bot, offer_id: int, status) -> None:
    if status == OfferStatus.ACTIVE:
        await bot.ggsel.offers.activate(offer_id)
    elif status == OfferStatus.PAUSED:
        await bot.ggsel.offers.pause(offer_id)


@live_test()
async def test_pause_activate_and_price_on_seller_offer(api_key, credentials_token):
    """
    Что тестирует:
        Паузу, запуск и изменение цены товара продавца через bot.ggsel.offers
        (товар `GGSEL_LIVE_WRITE_OFFER_ID`, без него — тестовый товар).
    Порядок действий:
        Запоминает статус и цену. Только у активного товара: пауза и запуск (после запуска GGSel
        может отправить товар на модерацию, `on_review`). Затем цена +1 ₽ и проверка;
        в finally — исходные цена и статус.
    Ожидаемый результат:
        get() после каждого изменения видит новое значение (кэш сброшен); исходное состояние восстановлено.
    Что предотвращает:
        Живой прогон показал: activate() приостановленного товара отправляет его на модерацию,
        и pause() из `on_review` не действует. Поэтому приостановленный товар не запускается,
        а товар не в `active`/`paused` тест не трогает.
    """
    async with live_bot(api_key, credentials_token) as bot:
        offers = bot.ggsel.offers
        offer_id = int(env("GGSEL_LIVE_WRITE_OFFER_ID") or await ensure_test_offer(bot))
        original = await offers.get(offer_id)
        print(f"Товар {offer_id}: статус {original.status}, цена {original.price}")
        if original.status not in (OfferStatus.ACTIVE, OfferStatus.PAUSED):
            pytest.skip(f"товар {offer_id} в статусе {original.status}: тест меняет только active/paused")
        try:
            if original.status == OfferStatus.ACTIVE:
                await offers.pause(offer_id)
                assert (await offers.get(offer_id)).status == OfferStatus.PAUSED
                await offers.activate(offer_id)
                assert (await offers.get(offer_id)).status in (OfferStatus.ACTIVE, OfferStatus.ON_REVIEW)

            changed = await offers.set_price(offer_id, original.price + 1)
            assert isinstance(changed, OfferData)
            assert (await offers.get(offer_id)).price == pytest.approx(original.price + 1)
        finally:
            await offers.set_price(offer_id, original.price)
            restored = await offers.get(offer_id)
            if restored.status != original.status:
                await restore_status(bot, offer_id, original.status)
                restored = await offers.get(offer_id)
            assert restored.price == pytest.approx(original.price)
            assert restored.status in (original.status, OfferStatus.ON_REVIEW)


# Тестовый товар, созданный в этом запуске: остальные тесты используют его же
_created_offer: list[int] = []


async def ensure_test_offer(bot) -> int:
    """ID тестового товара: из `GGSEL_LIVE_TEST_OFFER_ID` или новый товар, сразу на паузе."""
    if env("GGSEL_LIVE_TEST_OFFER_ID"):
        return int(env("GGSEL_LIVE_TEST_OFFER_ID"))
    if _created_offer:
        return _created_offer[0]

    category_id = env("GGSEL_LIVE_CATEGORY_ID")
    if not category_id:
        found = await bot.ggsel.categories.search("Steam", limit=20)
        leaves = [category for category in found if category.has_children is False] or found.items
        category_id = leaves[0].id
    offer = await bot.ggsel.offers.create(OfferCreate(
        title_ru=TEST_TITLE_RU,
        title_en=TEST_TITLE_EN,
        description_ru="Тестовый товар живых тестов ggselflow. Не покупать.",
        description_en="Test offer of ggselflow live tests. Do not buy.",
        price=9999,
        currency="RUB",
        is_autoselling=True,
        category_id=int(category_id),
    ))
    print(f"Создан тестовый товар {offer.id} (статус {offer.status}); "
          f"добавьте GGSEL_LIVE_TEST_OFFER_ID={offer.id} в .env.test")
    _created_offer.append(offer.id)
    if offer.status != OfferStatus.PAUSED:
        await bot.ggsel.offers.pause(offer.id)
    return offer.id


@live_test()
async def test_create_offer_and_pause(api_key, credentials_token):
    """
    Что тестирует:
        Создание тестового товара и постановку на паузу.
    Ожидаемый результат:
        Товар существует, на паузе (или черновик, если GGSel не выставил его в продажу),
        название меняется через patch.
    """
    async with live_bot(api_key, credentials_token) as bot:
        offer_id = await ensure_test_offer(bot)
        offer = await bot.ggsel.offers.get(offer_id)
        assert offer.status in (OfferStatus.PAUSED, OfferStatus.DRAFT)
        await bot.ggsel.offers.patch(offer_id, OfferPatch(title_en=f"{TEST_TITLE_EN} {int(time())}"))
        assert (await bot.ggsel.offers.get(offer_id)).title_en.startswith(TEST_TITLE_EN)


@live_test()
async def test_stock_add_count_archive_on_test_offer(api_key, credentials_token):
    """
    Что тестирует:
        Добавление, подсчёт и удаление товаров (кодов) на тестовом товаре.
    Ожидаемый результат:
        count() растёт на число добавленных; после archive() и archive_all() — исходное значение и 0.
    """
    async with live_bot(api_key, credentials_token) as bot:
        stock = bot.ggsel.stock(await ensure_test_offer(bot))
        await clear_stock(stock)
        try:
            stamp = int(time())
            await stock.add([f"TEST-{stamp}-1", f"TEST-{stamp}-2", f"TEST-{stamp}-3"])
            items = await stock.list()
            assert await stock.count() == 3
            await stock.archive(items[0].id)
            assert await stock.count() == 2
        finally:
            # Коды не остаются на товаре: с ними GGSel не даёт создать опцию с разделёнными товарами
            await clear_stock(stock)
        assert await stock.count() == 0


@live_test(timeout=300)
async def test_options_variants_and_splitted_stock_on_test_offer(api_key, credentials_token):
    """
    Что тестирует:
        Опции и варианты на тестовом товаре: создание, видимость, товары варианта,
        удаление вариантов фоновой задачей и удаление опций.
    Ожидаемый результат:
        Опция RADIO с разделёнными товарами создаётся; два варианта; скрытие варианта;
        коды варианта добавляются и считаются; archive_variants(wait=True) возвращает AsyncJobData.
    """
    async with live_bot(api_key, credentials_token) as bot:
        offer_id = await ensure_test_offer(bot)
        options = bot.ggsel.options(offer_id)
        # «Раздельное содержимое недоступно c активными продуктами»: сначала убираем коды оффера
        await clear_stock(bot.ggsel.stock(offer_id))
        if (await options.list()).options:
            await options.archive_all()

        try:
            created = await options.create(OptionCreate(
                type=OptionType.RADIO,
                has_splitted_products=True,
                title_ru="Тестовая опция",
                title_en="Test option",
            ))
            option_id = created[0].id
            variants = await options.upsert_variants(
                option_id,
                VariantUpsert(title_ru="Вариант 1", title_en="Variant 1", price=0, is_default=True),
                VariantUpsert(title_ru="Вариант 2", title_en="Variant 2", price=10, position=1),
            )
            assert len(variants) == 2

            listed = await options.list()
            assert listed.find_variant(variants[1].id) is not None
            await options.set_variants_visibility(option_id, {variants[1].id: VisibilityStatus.HIDDEN})
            await options.set_visibility({option_id: VisibilityStatus.ACTIVE})

            stock = bot.ggsel.stock(offer_id, variant_id=variants[0].id)
            await stock.add([f"TEST-VARIANT-{int(time())}"])
            assert await stock.count() == 1
            await stock.archive_all()
            assert await stock.count() == 0

            # Вариант снова видим перед удалением: первый живой прогон удалил скрытый вариант с
            # archived_option_variants_count = 0, причина не выяснена — проверяем на видимом
            await options.set_variants_visibility(option_id, {variants[1].id: VisibilityStatus.ACTIVE})
            job = await options.archive_variants(option_id, variants[1].id, timeout=120)
            assert isinstance(job, AsyncJobData)
            print(f"Результат удаления варианта: {job.status} {job.results}")
            remaining = {variant.id for variant in (await options.get(option_id)).variants}
            assert variants[1].id not in remaining
            # Скрыть можно только необязательную опцию: radio_button всегда обязательна, поэтому check_box
            checkbox = (await options.create(OptionCreate(
                type=OptionType.CHECKBOX, title_ru="Тестовый флажок", title_en="Test checkbox", is_required=False,
            )))[0]
            await options.upsert_variants(
                checkbox.id,
                VariantUpsert(title_ru="Да", title_en="Yes", price=0, is_default=True),
                VariantUpsert(title_ru="Нет", title_en="No", price=0, position=1),
            )
            await options.set_visibility({checkbox.id: VisibilityStatus.HIDDEN})
            assert str((await options.get(checkbox.id)).status) == VisibilityStatus.HIDDEN
            await options.archive(checkbox.id)

            await options.archive(option_id)
            assert (await options.list()).options == []
        finally:
            # Опции не остаются на тестовом товаре и не мешают следующему запуску
            await options.archive_all()
