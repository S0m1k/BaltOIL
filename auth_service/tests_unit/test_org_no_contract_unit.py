"""14.12.2026, Ирина: «не все организации работали по договору… поставить галочку без договора»."""
import uuid
from types import SimpleNamespace

import pytest

from app.core.exceptions import ForbiddenError
from app.models.user import UserRole
from app.services import organization_service as svc


class _Db:
    def __init__(self, org):
        self.org = org
        self.commits = 0

    async def execute(self, _stmt):
        return SimpleNamespace(scalar_one_or_none=lambda: self.org)

    async def commit(self):
        self.commits += 1

    async def refresh(self, _obj):
        pass


def _org():
    return SimpleNamespace(id=uuid.uuid4(), no_contract=False, is_archived=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("role", [UserRole.ADMIN, UserRole.MANAGER])
async def test_staff_turns_no_contract_on_and_off(role):
    org = _org()
    db = _Db(org)
    actor = SimpleNamespace(role=role)
    assert (await svc.set_no_contract(db, org.id, actor, True)).no_contract is True
    assert (await svc.set_no_contract(db, org.id, actor, False)).no_contract is False
    assert db.commits == 2


@pytest.mark.asyncio
async def test_client_cannot_set_no_contract():
    org = _org()
    db = _Db(org)
    with pytest.raises(ForbiddenError):
        await svc.set_no_contract(db, org.id, SimpleNamespace(role=UserRole.CLIENT), True)
    assert org.no_contract is False and db.commits == 0
