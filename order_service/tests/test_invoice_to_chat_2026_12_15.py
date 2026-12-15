"""Счёт в чат клиента (15.12.2026).

До этого на проде не ушёл ни один счёт из 127: путь к chat_service был с лишним
/api/v1 (404). За ним прятался второй баг: диалог выбирался как первый в списке
чатов сотрудника, то есть счёт мог уйти ЧУЖОМУ клиенту.
"""
import uuid
from types import SimpleNamespace

import httpx
import pytest

from app.core.dependencies import TokenUser
from app.models.document import DocumentStatus, DocumentType
from app.services import document_service

CONV_ID = str(uuid.uuid4())
CLIENT_ID = uuid.uuid4()


class _Db:
    async def flush(self):
        pass


def _order():
    return SimpleNamespace(id=uuid.uuid4(), client_id=CLIENT_ID, order_number="ю7")


def _invoice():
    return SimpleNamespace(
        id=uuid.uuid4(), status=DocumentStatus.READY, doc_type=DocumentType.INVOICE,
        doc_number="0150", buyer_snapshot={}, display_name=None,
    )


@pytest.fixture
def chat(monkeypatch):
    """Подставной chat_service: знает только настоящие маршруты, остальное — 404."""
    calls: list[httpx.Request] = []
    routes = {
        "/conversations/ensure-client-manager": (200, {"id": CONV_ID}),
        f"/conversations/{CONV_ID}/messages": (201, {"conversation_id": CONV_ID}),
        "/internal/conversations/client-document": (201, {"conversation_id": CONV_ID}),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        status, body = routes.get(request.url.path, (404, {"detail": "Not Found"}))
        return httpx.Response(status, json=body)

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        document_service.httpx, "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    return calls


@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["manager", "admin"])
async def test_staff_sends_to_chat_of_this_orders_client(chat, role):
    doc = _invoice()
    actor = TokenUser(id=uuid.uuid4(), role=role, token="jwt")

    result = await document_service.send_document_to_chat(_Db(), _order(), doc, actor)

    assert [c.url.path for c in chat] == [
        "/conversations/ensure-client-manager", f"/conversations/{CONV_ID}/messages",
    ]
    assert str(CLIENT_ID) in chat[0].content.decode()
    assert all(c.headers["authorization"] == "Bearer jwt" for c in chat)
    assert result["conv_id"] == CONV_ID and doc.status == DocumentStatus.SENT


@pytest.mark.asyncio
async def test_clients_own_order_is_sent_on_behalf_of_company(chat):
    doc = _invoice()
    actor = TokenUser(id=CLIENT_ID, role="client", token="jwt")

    await document_service.send_document_to_chat(_Db(), _order(), doc, actor)

    assert [c.url.path for c in chat] == ["/internal/conversations/client-document"]
    assert str(CLIENT_ID) in chat[0].content.decode()
    assert "x-internal-secret" in chat[0].headers and "authorization" not in chat[0].headers
    assert doc.status == DocumentStatus.SENT


@pytest.mark.asyncio
async def test_failed_send_keeps_document_ready(chat, monkeypatch):
    monkeypatch.setattr(document_service.settings, "chat_service_url", "http://chat/broken")
    doc = _invoice()
    with pytest.raises(httpx.HTTPStatusError):
        await document_service.send_document_to_chat(
            _Db(), _order(), doc, TokenUser(id=uuid.uuid4(), role="admin", token="jwt"))
    assert doc.status == DocumentStatus.READY
