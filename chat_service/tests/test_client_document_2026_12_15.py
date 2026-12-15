"""Счёт клиенту от имени компании: виден как документ и приходит с уведомлением."""
import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.services import message_service


class _Db:
    def __init__(self, conv):
        self._conv, self.added = conv, []

    async def execute(self, _q):
        return SimpleNamespace(scalar_one_or_none=lambda: self._conv)

    def add(self, obj):
        self.added.append(obj)

    async def commit(self):
        pass

    async def refresh(self, obj):
        obj.id, obj.created_at = uuid.uuid4(), datetime.now(timezone.utc)


class _Redis:
    def __init__(self):
        self.published = []

    async def publish(self, channel, payload):
        self.published.append((channel, json.loads(payload)))


@pytest.mark.asyncio
async def test_client_document_notifies_only_the_client():
    client_id, conv = uuid.uuid4(), SimpleNamespace(id=uuid.uuid4())
    redis = _Redis()

    msg = await message_service.post_system_message(
        _Db(conv), conv.id, "Счёт", redis, metadata={"doc_type": "invoice"},
        msg_type="document", sender_name="СЗТК", notify_user_ids=[client_id])

    assert (msg.msg_type, msg.sender_name) == ("document", "СЗТК")
    channels = dict(redis.published)
    assert channels[f"chat:{conv.id}"]["msg_type"] == "document"
    assert channels["events:chat"]["participant_ids"] == [str(client_id)]


@pytest.mark.asyncio
async def test_ordinary_system_message_still_sends_no_notification():
    conv, redis = SimpleNamespace(id=uuid.uuid4()), _Redis()
    msg = await message_service.post_system_message(_Db(conv), conv.id, "Звонок", redis)
    assert msg.msg_type == "system"
    assert [c for c, _ in redis.published] == [f"chat:{conv.id}"]
