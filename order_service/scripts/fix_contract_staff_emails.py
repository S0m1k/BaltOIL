"""Убрать личную почту сотрудников из реквизитов покупателя в выпущенных договорах.

Разовый запуск (повторный безопасен), из /opt/baltoil:
  docker compose exec -T order_service python scripts/fix_contract_staff_emails.py          # только показать
  docker compose exec -T order_service python scripts/fix_contract_staff_emails.py --yes    # исправить

Меняется только строка e-mail покупателя: номер, дата и остальные реквизиты берутся
из снимка договора. Вместо почты сотрудника — «Email для счетов» организации, иначе
почта клиента-владельца, иначе строки нет. Прежние PDF и снимки сохраняются в
MEDIA_ROOT/contracts_backup/<время>/. Писем никому не отправляет.
"""
import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.config import settings  # noqa: E402
from app.core.media import resolve_media_path  # noqa: E402
from app.database import AsyncSessionLocal, engine  # noqa: E402
from app.models.contract import Contract  # noqa: E402
from app.services import contract_service as cs  # noqa: E402


def _norm(email: str | None) -> str:
    return (email or "").strip().lower()


class Auth:
    """Кто сотрудник и какая почта у покупателя — из auth_service."""

    def __init__(self, client: httpx.AsyncClient):
        self.client = client
        self.staff_emails: set[str] = set()
        self.roles: dict[str, str] = {}

    async def _get(self, path: str, **params):
        r = await self.client.get(path, params=params)
        r.raise_for_status()
        return r.json()

    async def load(self, client_ids: list[str]) -> None:
        self.staff_emails = {_norm(e) for e in await self._get("/users/admin-recipients")}
        for i in range(0, len(client_ids), 50):
            for u in await self._get("/users/contacts", ids=",".join(client_ids[i:i + 50])):
                self.roles[u["id"]] = u["role"]

    def is_suspect(self, c: Contract) -> bool:
        """Почта действующего менеджера/админа либо договор оформлен на сотрудника
        (так находим и уволенных: их адресов в списке действующих нет)."""
        email = _norm((c.buyer_snapshot or {}).get("email"))
        role = self.roles.get(str(c.client_id))
        return bool(email) and (email in self.staff_emails or role not in (None, "client"))

    async def buyer_email(self, c: Contract) -> str | None:
        if c.organization_id:
            target = await self._get(f"/organizations/{c.organization_id}/contract-target")
            if target.get("billing_email"):
                return target["billing_email"]
        if self.roles.get(str(c.client_id)) != "client":
            return None
        return (await self._get(f"/users/{c.client_id}/email-target")).get("email")


async def _reissue(db, c: Contract, email: str | None, backup_dir: Path) -> None:
    backup_dir.mkdir(parents=True, exist_ok=True)
    (backup_dir / f"{c.id}.json").write_text(json.dumps(
        {"contract_number": c.contract_number, "file_path": c.file_path,
         "buyer_snapshot": c.buyer_snapshot}, ensure_ascii=False, indent=2), encoding="utf-8")

    buyer = {**c.buyer_snapshot, "email": email}
    if c.file_path:
        path = resolve_media_path(cs.MEDIA_ROOT, c.file_path)
        ctx = cs._build_contract_ctx(
            c.seller_snapshot, buyer, c.contract_number, c.signed_at, c.effective_until,
            seller_row=c.seller,
        )
        pdf = await asyncio.to_thread(cs._render_pdf, "contract.html", ctx)
        old = path.read_bytes() if path.exists() else None
        if old is not None:
            (backup_dir / f"{c.id}.pdf").write_bytes(old)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(pdf)
        try:
            c.buyer_snapshot = buyer
            await db.commit()
        except Exception:
            # Файл и запись не должны разойтись
            if old is not None:
                path.write_bytes(old)
            raise
    else:
        c.buyer_snapshot = buyer
        await db.commit()


async def run(apply: bool) -> int:
    base = settings.auth_service_url.rstrip("/") + "/api/v1/internal"
    headers = {"X-Internal-Secret": settings.internal_api_secret}
    backup_dir = cs.MEDIA_ROOT / "contracts_backup" / datetime.now().strftime("%Y%m%d_%H%M%S")
    found = done = kept = failed = 0
    async with httpx.AsyncClient(base_url=base, headers=headers, timeout=15.0) as client, \
            AsyncSessionLocal() as db:
        rows = (await db.execute(select(Contract.id, Contract.client_id)
                                 .order_by(Contract.created_at))).all()
        auth = Auth(client)
        await auth.load(sorted({str(r.client_id) for r in rows}))
        for row in rows:
            c = await db.get(Contract, row.id)
            if not auth.is_suspect(c):
                continue
            old = c.buyer_snapshot.get("email")
            label = f"№ {c.contract_number} {c.buyer_snapshot.get('name') or ''}"
            try:
                new = await auth.buyer_email(c)
                if _norm(new) == _norm(old):
                    kept += 1
                    if _norm(old) in auth.staff_emails:
                        print(f"ПРОПУЩЕН {label}: {old} указан в карточке как почта для счетов")
                    continue
                found += 1
                print(f"{'ИСПРАВЛЯЮ' if apply else 'НАЙДЕН'} {label}: {old} -> {new or 'без почты'}")
                if apply:
                    await _reissue(db, c, new, backup_dir)
                    done += 1
            except Exception as exc:
                await db.rollback()
                failed += 1
                print(f"ОШИБКА {label}: {exc!r}")
    await engine.dispose()
    print(f"\nВсего договоров: {len(rows)}, к исправлению: {found}, исправлено: {done}, "
          f"оставлено: {kept}, ошибок: {failed}")
    if done:
        print(f"Копии прежних договоров: {backup_dir}")
    if found and not apply:
        print("Ничего не изменено. Чтобы исправить — запустите с --yes")
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Убрать почту сотрудников из договоров")
    parser.add_argument("--yes", action="store_true", help="исправить (без флага — только показать)")
    sys.exit(asyncio.run(run(parser.parse_args().yes)))
