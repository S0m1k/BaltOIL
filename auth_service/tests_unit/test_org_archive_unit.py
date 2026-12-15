"""13.12.2026, Ирина: «возможность архивирования организаций и ими не пользоваться».

Убрать в архив можно было и раньше, а вернуть — нельзя (и архива не было видно).
"""
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.core.exceptions import ForbiddenError
from app.models.user import UserRole
from app.services import organization_service as svc


class _Db:
    def __init__(self, org=None):
        self.org = org
        self.commits = 0
        self.sql = ""

    async def execute(self, stmt):
        self.sql = str(stmt.compile(compile_kwargs={"literal_binds": True}))
        return SimpleNamespace(
            scalar_one_or_none=lambda: self.org,
            scalars=lambda: SimpleNamespace(all=lambda: []),
        )

    async def commit(self):
        self.commits += 1

    async def refresh(self, obj):
        pass


def _archived():
    return SimpleNamespace(id=uuid.uuid4(), is_archived=True, archived_at=datetime.now(timezone.utc))


@pytest.mark.asyncio
async def test_staff_restores_organization():
    org = _archived()
    db = _Db(org)
    await svc.restore_organization(db, org.id, SimpleNamespace(role=UserRole.MANAGER))
    assert (org.is_archived, org.archived_at, db.commits) == (False, None, 1)


@pytest.mark.asyncio
async def test_client_cannot_restore_organization():
    org = _archived()
    db = _Db(org)
    with pytest.raises(ForbiddenError):
        await svc.restore_organization(db, org.id, SimpleNamespace(role=UserRole.CLIENT))
    assert org.is_archived is True and db.commits == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("archived, expected", [(False, "IS false"), (True, "IS true")])
async def test_list_shows_either_working_or_archived(archived, expected):
    db = _Db()
    await svc.list_all_organizations(db, archived=archived)
    assert f"organizations.is_archived {expected}" in db.sql
