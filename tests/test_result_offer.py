"""
Новые контексты результата события (offer_ctx, options_ctx, review_ctx), check_unique_code и result.offer.
"""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest
from ggsel_py.schemas.general_objects import SuccessObject

from ggselflow.api.contexts import ContextCache, ContextName
from ggselflow.exceptions import ErrorCode, ValidationException
from ggselflow.models import OrderHandlerResult
from ggselflow.models.api import OfferPatch
from tests.helpers import async_test, invoice

OFFER = {"id": 7, "status": "active", "price": 10}


def offer_api():
    api = AsyncMock()
    api._ggselflow_token_manager = None
    api.api_v2.offers.get_offer.return_value = NS(data=OFFER)
    api.api_v2.offers.patch_offer.return_value = NS(data={**OFFER, "price": 12})
    api.api_v2.offers.batch_activate_offers.return_value = SuccessObject(success=True)
    api.api_v2.offers.batch_pause_offers.return_value = SuccessObject(success=True)
    api.api_v2.options.list_active_offer_options.return_value = NS(data=[{"id": 3, "variants": []}])
    api.api_v1.orders.order_info.return_value = NS(retval=0, content={
        "content_id": 1, "feedback": {"feedback": "Всё отлично", "feedback_type": "positive"},
    })
    api.api_v1.products.product_info.return_value = NS(retval=0, product={"id": 7, "name": "P", "price": 1})
    api.api_v1.orders.check_unique_code.return_value = NS(retval=0, content={"inv": 1})
    return api


def result_for(api, cache=None):
    result = OrderHandlerResult(result_api=invoice())
    result.bind(api, cache)
    return result


@async_test
async def test_new_contexts_use_product_id_and_shared_cache():
    """
    Что тестирует:
        offer_ctx, options_ctx и review_ctx результата события.
    Порядок действий:
        Два результата одного заказа читают три контекста; prefetch загружает их параллельно.
    Ожидаемый результат:
        Оффер и опции — по product_id события, отзыв — из order_info этого заказа;
        по одному запросу на ключ благодаря общему кэшу, список отзывов товара не запрашивается.
    Что предотвращает:
        Лишние запросы V2 при нескольких событиях одного товара.
    """
    api = offer_api()
    cache = ContextCache()
    first, second = result_for(api, cache), result_for(api, cache)
    await first.prefetch("offer", "options", "review")
    assert (await second.offer_ctx).price == 10
    assert (await second.options_ctx).options[0].id == 3
    review = await second.review_ctx
    assert (review.feedback, review.positive) == ("Всё отлично", True)
    api.api_v2.offers.get_offer.assert_awaited_once_with(id=7)
    api.api_v2.options.list_active_offer_options.assert_awaited_once_with(offer_id=7)
    api.api_v1.orders.order_info.assert_awaited_once_with(invoice_id=1)
    api.api_v1.reviews.user_reviews.assert_not_awaited()
    assert first.context_cache is cache


@pytest.mark.parametrize("feedback", [
    None,
    {"feedback": "", "feedback_type": None},
    {"feedback": "   "},
    {"feedback": "Удалённый отзыв", "feedback_type": "negative", "deleted": True},
])
@async_test
async def test_review_ctx_is_none_without_review_of_order(feedback):
    """
    Что тестирует:
        review_ctx заказа без отзыва.
    Порядок действий:
        order_info возвращает заказ без feedback, с пустым feedback и с удалённым отзывом.
    Ожидаемый результат:
        review_ctx — None.
    Что предотвращает:
        Пустой объект отзыва у заказа, на который покупатель отзыв не оставлял.
    """
    api = offer_api()
    api.api_v1.orders.order_info.return_value = NS(retval=0, content={"content_id": 1, "feedback": feedback})
    assert await result_for(api).review_ctx is None


@async_test
async def test_review_ctx_follows_order_and_invalidate():
    """
    Что тестирует:
        Отзыв заказа после invalidate("review").
    Порядок действий:
        Заказ без отзыва; покупатель оставляет отрицательный отзыв; invalidate("review").
    Ожидаемый результат:
        До сброса — None; после сброса заказ запрашивается заново и отзыв виден, только тип без текста.
    Что предотвращает:
        Устаревший отзыв из закэшированного заказа после явного сброса.
    """
    api = offer_api()
    api.api_v1.orders.order_info.side_effect = [
        NS(retval=0, content={"content_id": 1}),
        NS(retval=0, content={"content_id": 1, "feedback": {"feedback_type": "negative"}}),
    ]
    result = result_for(api, ContextCache())
    assert await result.review_ctx is None
    result.invalidate("review")
    review = await result.review_ctx
    assert review.positive is False and review.feedback is None
    assert api.api_v1.orders.order_info.await_count == 2


@async_test
async def test_prefetch_rejects_context_missing_on_result():
    """
    Что тестирует:
        prefetch имени контекста, которого нет у результата (balance).
    Порядок действий:
        Вызывает prefetch("balance").
    Ожидаемый результат:
        ValidationException до запросов.
    Что предотвращает:
        AttributeError вместо понятной ошибки.
    """
    with pytest.raises(ValidationException) as caught:
        await result_for(offer_api()).prefetch("balance")
    assert caught.value.context["contexts"] == ["balance"]


@async_test
async def test_check_unique_code_with_and_without_cache():
    """
    Что тестирует:
        Проверку произвольного кода из результата события.
    Порядок действий:
        Проверяет код с пробелами с кэшем и без; пустой код.
    Ожидаемый результат:
        Код передаётся без пробелов; результат не сохраняется как unique_code_ctx; пустой код — ошибка.
    Что предотвращает:
        Подмену unique_code_ctx заказа кодом, присланным в чат.
    """
    api = offer_api()
    cached = result_for(api, ContextCache())
    assert (await cached.check_unique_code(" CODE ")).inv == 1
    api.api_v1.orders.check_unique_code.assert_awaited_once_with(unique_code="CODE")
    assert ContextName.UNIQUE_CODE not in cached._contexts

    assert (await result_for(api).check_unique_code("OTHER")).inv == 1
    with pytest.raises(ValidationException) as caught:
        await cached.check_unique_code(" ")
    assert caught.value.code == ErrorCode.INVALID_UNIQUE_CODE


@async_test
async def test_offer_handle_changes_offer_and_resets_contexts():
    """
    Что тестирует:
        result.offer: patch, set_price, activate, pause, stock, options.
    Порядок действий:
        Загружает offer_ctx и product_ctx, меняет цену, ставит на паузу и выставляет в продажу.
    Ожидаемый результат:
        Запросы по ID товара события; после каждого изменения offer_ctx загружается заново.
    Что предотвращает:
        Устаревшие данные оффера в том же обработчике после изменения.
    """
    api = offer_api()
    cache = ContextCache()
    result = result_for(api, cache)
    await result.offer_ctx
    await result.product_ctx

    assert (await result.offer.set_price(12)).price == 12
    assert api.api_v2.offers.patch_offer.await_args.kwargs["body"] == {"price": 12.0}
    assert ContextName.OFFER not in result._contexts and ContextName.PRODUCT not in result._contexts
    await result.offer_ctx
    await result.offer.patch(OfferPatch(is_autoselling=True))
    await result.offer.pause()
    api.api_v2.offers.batch_pause_offers.assert_awaited_once_with(offer_ids=[7], locale="ru")
    await result.offer.activate()
    assert api.api_v2.offers.batch_activate_offers.await_args.kwargs["offer_ids"] == [7]
    await result.offer_ctx
    assert api.api_v2.offers.get_offer.await_count == 3

    stock = result.offer.stock(9)
    assert (stock.offer_id, stock.variant_id) == (7, 9)
    assert result.offer.options.offer_id == 7
    assert result.offer.offer_id == 7
