"""
Токен Seller API V1: получение через `apilogin` и обновление до истечения срока.

Bot, созданный с `seller_id` и `api_secret`, сам получает токен V1 и обновляет его, когда до
`valid_thru` остаётся меньше :data:`REFRESH_BEFORE` секунд, а также после отказа в авторизации.
Bot с готовым `token` работает как раньше, без обновления.
"""
from asyncio import Lock
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from time import time
from typing import Any

from ggselflow.api.calls import call_ggsel_api
from ggselflow.enums import Operation
from ggselflow.exceptions import AuthenticationException, ErrorCode
from ggselflow.logger.loggers import GLogger

logger = GLogger(__name__)

# За сколько секунд до `valid_thru` токен считается устаревшим
REFRESH_BEFORE = 300
# Срок токена, если `valid_thru` не удалось разобрать: токен всё равно обновится после отказа в авторизации
FALLBACK_TOKEN_TTL = 1800
# Пояс дат GGSel без явного смещения: московское время (UTC+3 без перехода на летнее время с 2014 года).
# Фиксированное смещение, а не ZoneInfo: на Windows без пакета tzdata ZoneInfo("Europe/Moscow") недоступен
GGSEL_TIMEZONE = timezone(timedelta(hours=3), "MSK")
# Атрибут GgselApiMaster, в котором хранится его TokenManager
_MANAGER_ATTRIBUTE = "_ggselflow_token_manager"


def sign_request(api_secret: str, timestamp: str) -> str:
    """Подпись `apilogin`: SHA256(секретный ключ + timestamp в миллисекундах)."""
    return sha256((api_secret + timestamp).encode()).hexdigest()


def parse_valid_thru(value: Any) -> float | None:
    """Переводит `valid_thru` ответа `apilogin` в Unix-время; неразбираемое значение — ``None``."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=GGSEL_TIMEZONE)
    return value.timestamp()


def token_manager_of(api: Any) -> "TokenManager | None":
    """TokenManager, привязанный к `GgselApiMaster`, либо ``None``."""
    return getattr(api, _MANAGER_ATTRIBUTE, None) if api is not None else None


class TokenManager:
    """Хранит срок токена V1 одного `GgselApiMaster` и обновляет токен через `apilogin`."""

    def __init__(
            self,
            api: Any,
            seller_id: int,
            api_secret: str,
            clock: Callable[[], float] = time,
    ):
        self._api = api
        self.seller_id = seller_id
        self._api_secret = api_secret
        self._clock = clock
        self._valid_thru: float | None = None
        self._lock = Lock()

    def attach(self) -> "TokenManager":
        """Привязывает менеджер к API: дальше call_ggsel_api(api=...) обновляет токен сам."""
        setattr(self._api, _MANAGER_ATTRIBUTE, self)
        return self

    @property
    def is_fresh(self) -> bool:
        return self._valid_thru is not None and self._clock() < self._valid_thru - REFRESH_BEFORE

    async def ensure(self) -> None:
        """Получает токен, если его нет или он устаревает; одновременные вызовы делят один запрос."""
        if self.is_fresh:
            return
        async with self._lock:
            if not self.is_fresh:
                await self._login()

    def expire(self) -> None:
        """Помечает токен устаревшим: следующий запрос сначала получит новый."""
        self._valid_thru = None

    async def _login(self) -> None:
        timestamp = str(int(self._clock() * 1000))
        response = await call_ggsel_api(
            Operation.API_LOGIN,
            self._api.api_v1.api_login.api_login(
                self.seller_id,
                timestamp,
                sign_request(self._api_secret, timestamp),
            ),
        )
        token = getattr(response, "token", None)
        if not isinstance(token, str) or not token:
            raise AuthenticationException(
                "GGSel не выдал токен V1.",
                code=ErrorCode.TOKEN_NOT_ISSUED,
                context={"operation": Operation.API_LOGIN},
            )

        self._api.api_v1.set_token(token)
        valid_thru = parse_valid_thru(getattr(response, "valid_thru", None))
        # Срок без запаса на обновление (неразбираемый или в другом поясе) привёл бы к apilogin перед каждым запросом
        if valid_thru is None or valid_thru - REFRESH_BEFORE <= self._clock():
            logger.warning("Срок токена V1 не разобран или уже истекает, используется запасной срок")
            valid_thru = self._clock() + FALLBACK_TOKEN_TTL
        self._valid_thru = valid_thru
        logger.info("Получен токен V1 GGSel")
