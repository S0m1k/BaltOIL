"""Кэш каталога топлива из order_service.

Хранит весь каталог, включая скрытые виды: их названия нужны журналу, отчётам и
рейсам по уже открытым заявкам. При недоступности order_service работает последний
известный каталог или хардкод-фолбэк из fuel_transaction.py.
"""
import logging
import time
from typing import NamedTuple

import httpx

from app.config import get_settings
from app.core.exceptions import ValidationError
from app.models.fuel_transaction import FUEL_TYPE_LABELS as _FALLBACK_LABELS

log = logging.getLogger(__name__)

# Секунды. Было 300: после добавления, переименования или скрытия вида склад ещё
# пять минут жил со старым каталогом (жалоба 16.12.2026).
_CACHE_TTL = 15


class FuelEntry(NamedTuple):
    label: str
    is_active: bool


# Состояние кэша — module-level (один экземпляр на процесс)
_cache: dict[str, FuelEntry] = {
    code: FuelEntry(label, True) for code, label in _FALLBACK_LABELS.items()
}
_cache_ts: float | None = None  # monotonic последнего обновления, None — не обновлялся


async def _fetch() -> list[dict]:
    """Каталог из order_service; при любой ошибке — исключение."""
    settings = get_settings()
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.get(
            f"{settings.order_service_url}/api/v1/internal/fuel-types",
            headers={"X-Internal-Secret": settings.internal_api_secret},
        )
    r.raise_for_status()
    return r.json()


async def _get_catalog(*, force: bool = False) -> dict[str, FuelEntry]:
    global _cache, _cache_ts

    now = time.monotonic()
    if not force and _cache_ts is not None and now - _cache_ts < _CACHE_TTL:
        return _cache
    try:
        fresh = {
            row["code"]: FuelEntry(row["label"], row.get("is_active", True))
            for row in await _fetch()
        }
    except Exception as exc:
        log.warning("fuel_catalog: order_service unavailable, using cached catalog: %r", exc)
        return _cache
    if fresh:
        _cache, _cache_ts = fresh, now
    return _cache


async def get_fuel_labels() -> dict[str, str]:
    """{code: название} по всему каталогу, включая скрытые виды."""
    return {code: entry.label for code, entry in (await _get_catalog()).items()}


async def get_fuel_codes() -> list[str]:
    """Отсортированные коды видов, доступных для выбора (без скрытых)."""
    return sorted(code for code, entry in (await _get_catalog()).items() if entry.is_active)


async def ensure_fuel_type(code: str, *, allow_hidden: bool = False) -> None:
    """Проверить код топлива; ValidationError, если использовать его нельзя.

    Прежде чем отказать, перечитываем каталог: вид могли добавить или показать
    секунду назад. allow_hidden — для операций по уже открытым заявкам и
    существующим остаткам: скрытие вида не должно их блокировать.
    """
    def _usable(entry: FuelEntry | None) -> bool:
        return entry is not None and (entry.is_active or allow_hidden)

    if _usable((await _get_catalog()).get(code)):
        return
    entry = (await _get_catalog(force=True)).get(code)
    if _usable(entry):
        return
    if entry is None:
        raise ValidationError(f"Неизвестный вид топлива: {code!r}")
    raise ValidationError(f"Вид топлива «{entry.label}» скрыт в справочнике топлива")
