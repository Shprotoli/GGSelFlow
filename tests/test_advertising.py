"""Сквозные проверки Advertising V2 на транспорте без сети."""
from datetime import date
from decimal import Decimal
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from ggsel_py import ApiLimiter

from ggselflow import Bot, ContextName
from ggselflow.api.facade import GGSel
from ggselflow.enums import Operation
from ggselflow.exceptions import ErrorCode, ExternalServiceException, ResponseValidationException, ValidationException
from tests.helpers import async_test

_httpx_request = httpx.AsyncClient.request
DAY = "2026-10-01"
COSTS = dict(currency="USD", daily_total="0.80", period_total="2.40", days=3)
TEMPLATE = dict(id=3, name="Sale", status="active", items_count=1)
ITEMS = [dict(offer_id=7, bid=0.4)]
BID = dict(offer_id=7, sum=0.4, date=DAY, is_own=True, seller=dict(id=9, name="Store"))
META = dict(page=1, limit=1, total_count=None, total_pages=1, has_next_page=False, has_previous_page=False)


@async_test
async def test_advertising_transport(monkeypatch):
    ApiLimiter.configure(3, 500)
    bot = Bot("key", seller_id=1, api_secret="mock")
    ads = bot.ggsel.advertising
    invalidate = Mock()
    monkeypatch.setattr(bot.subscribe.context_cache, "invalidate", invalidate)
    failed = [dict(offer_id=7, errors=["rejected"])]
    replies = iter([
        (200, dict(data=COSTS)),
        (200, dict(data=[BID], pagination=dict(META, polling_required=True))),
        (201, dict(success=True)),
        (201, dict(data=TEMPLATE)),
        (200, dict(data=[TEMPLATE], pagination=META)),
        (200, dict(data=dict(TEMPLATE, items=ITEMS))),
        (200, dict(data=dict(TEMPLATE, name="New"))),
        (200, dict(data=[dict(offer_id=7, bid="0.40", kind="saved", offer_title="Sale", offer_status="active")],
                   pagination=META)),
        (200, dict(data=dict(added_offer_ids=[7], skipped=[dict(offer_id=8, code="DUP", message="skip")]))),
        (200, dict(data=dict(updated_offer_ids=[7], errors_by_offer=[dict(offer_id=8, message="error")]))),
        (200, dict(data=dict(removed_offer_ids=[7]))),
        (200, dict(success=True)),
        (422, dict(success=False, failed=failed)),
        (422, dict(data=dict(COSTS, extra="private"), errors=[dict(code="INSUFFICIENT_BALANCE")])),
        (503, dict(errors=[])),
    ])
    requests = []

    def handle(request):
        requests.append(request)
        status, body = next(replies)
        return httpx.Response(status, json=body)

    pool = bot.subscribe.api.client._httpx_client
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle), event_hooks=pool.event_hooks) as fake:
            monkeypatch.setattr(fake, "request", _httpx_request.__get__(fake))
            monkeypatch.setattr(bot.subscribe.api.api_v2.client, "_httpx_client", fake)
            costs = await ads.calculate_bid_costs(DAY, "2026-10-03", offer_ids=[7, 8], daily_total=0.4)
            assert costs.period_total == Decimal("2.40") and costs.days == 3
            page = await ads.list_bids(date=DAY, category_id=5, locale="en")
            assert page.polling_required and page.limit == 1 and page.total_count is None
            assert page.items[0].seller.id == 9 and page.items[0].date == date.fromisoformat(DAY)
            await ads.create_bids(DAY, DAY, template_id=3)
            invalidate.assert_called_once_with(ContextName.BALANCE, None)
            assert (await ads.create_template("Sale", ITEMS)).id == 3
            assert [t.id async for t in ads.iter_templates()] == [3]
            assert (await ads.get_template(3)).items[0].bid == Decimal("0.4")
            assert (await ads.rename_template(3, "New")).name == "New"
            assert [i.bid async for i in ads.iter_template_items(3, kind="saved")] == [Decimal("0.40")]
            assert (await ads.add_template_offers(3, [7, 8])).skipped[0].code == "DUP"
            assert (await ads.update_template_bids(3, ITEMS)).errors_by_offer[0].offer_id == 8
            assert (await ads.remove_template_offers(3, [7])).removed_offer_ids == [7]
            await ads.delete_templates([3])
            with pytest.raises(ExternalServiceException) as rejected:
                await ads.create_bids(DAY, DAY, offer_ids=[7], sum=0.4)
            assert rejected.value.context["failed"] == failed
            assert rejected.value.context["operation"] == Operation.CREATE_BIDS
            with pytest.raises(ExternalServiceException) as balance:
                await ads.calculate_bid_costs(DAY, DAY, template_id=3)
            assert balance.value.context["bid_costs"] == COSTS
            assert balance.value.context["error_codes"] == "INSUFFICIENT_BALANCE"
            with pytest.raises(ExternalServiceException) as unavailable:
                await ads.create_bids(DAY, DAY, template_id=3)
            assert unavailable.value.context["status_code"] == 503
            with pytest.raises(ValidationException) as invalid:
                await ads.create_bids(DAY, DAY, offer_ids=[7], template_id=3)
            assert invalid.value.code == ErrorCode.INVALID_REQUEST_PARAMETER
    finally:
        await pool.aclose()
        ApiLimiter.configure()
    assert len(requests) == 15
    for request in requests:
        assert request.url.path.startswith("/api_sellers/v2/advertising/")
        assert request.headers["Authorization"] == "key" and "token" not in request.url.params
    assert requests[1].headers["locale"] == "en"
    assert requests[11].method == "DELETE" and requests[11].content == b'{"ids": [3]}'


@async_test
async def test_navigation_and_unconfirmed_responses(api):
    raw = api.api_v2.advertising = AsyncMock()
    ads = GGSel(api).advertising
    raw.list_bids.side_effect = [
        dict(data=[BID], pagination=dict(META, has_next_page=True)),
        dict(data=[dict(BID, offer_id=8)], pagination=dict(META, page=2, total_pages=5)),
        dict(data=[{}], pagination=META),
        dict(data=[], pagination={"page": "bad"}),
    ]
    assert [b.offer_id async for b in ads.iter_bids(date=DAY)] == [7, 8]
    assert raw.list_bids.call_args.kwargs["page"] == 2
    raw.list_templates.return_value = dict(data=[], pagination=dict(page=1, total_pages=2))
    assert (await ads.list_templates()).has_next
    with pytest.raises(ResponseValidationException):
        await ads.list_bids()
    with pytest.raises(ResponseValidationException):
        await ads.list_bids()
    raw.create_bids.return_value = {}
    with pytest.raises(ResponseValidationException):
        await ads.create_bids(DAY, DAY, template_id=3)
    raw.calculate_bid_costs.return_value = dict(data=COSTS, errors=[dict(code="INSUFFICIENT_BALANCE")])
    with pytest.raises(ExternalServiceException):
        await ads.calculate_bid_costs(DAY, DAY, template_id=3)


@async_test
async def test_advertising_adaptive_rate_limit(monkeypatch):
    """Запросы рекламы делят паузу с другими разделами даже при смене настроек Bot."""
    from ggselflow import event_dispatcher
    from ggselflow.bot import _shared_limits

    rate = Mock(rate=5, max_rate=10)
    cooldown = Mock()
    cooldown.remaining.return_value = 0
    monkeypatch.setattr(ApiLimiter, "_rate", rate, raising=False)
    monkeypatch.setattr(ApiLimiter, "_cooldown", cooldown, raising=False)
    monkeypatch.setattr(ApiLimiter, "configure", Mock())
    monkeypatch.setattr(event_dispatcher, "_last_request_at", 0)
    monkeypatch.setattr(event_dispatcher, "_legacy_resume_at", 0)
    request = httpx.Request("GET", "https://example.test/api_sellers/v2/advertising/bids")
    with _shared_limits(2, 4):
        assert rate.rate == 4 and ApiLimiter._cooldown is cooldown
        await event_dispatcher._pace_request(request)
        cooldown.remaining.assert_called_once_with()
        await event_dispatcher._check_http_status(httpx.Response(429, request=request))
        assert event_dispatcher._legacy_resume_at == 0
