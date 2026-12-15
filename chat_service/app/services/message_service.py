import uuid
import json
import logging
import re
from datetime import datetime, timezone
from sqlalchemy import select, update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession
import redis.asyncio as aioredis

from app.models.conversation import Conversation, ConversationParticipant
from app.models.message import Message
from app.core.dependencies import TokenUser
from app.core.exceptions import NotFoundError, ForbiddenError, ValidationError
from app.services.conversation_service import _check_access, conversation_visibility
from app.services import ws_manager, auth_client
from app.config import settings

logger = logging.getLogger(__name__)

# UUID нулей — sender_id для системных сообщений (Message.sender_id NOT NULL).
SYSTEM_SENDER_ID = uuid.UUID("00000000-0000-0000-0000-000000000000")

_MSG_RATE_LIMIT = 60  # messages per minute per (user, conversation)


async def _check_message_rate(
    redis: aioredis.Redis,
    actor_id: uuid.UUID,
    conv_id: uuid.UUID,
) -> None:
    """Raise ForbiddenError if the user is sending too fast in this conversation."""
    key = f"msgrate:{actor_id}:{conv_id}"
    n = await redis.incr(key)
    if n == 1:
        await redis.expire(key, 60)
    if n > _MSG_RATE_LIMIT:
        raise ForbiddenError("Слишком много сообщений, подождите немного")


async def send_message(
    db: AsyncSession,
    conv_id: uuid.UUID,
    text: str,
    actor: TokenUser,
    redis: aioredis.Redis,
    msg_type: str = "text",
    metadata: dict | None = None,
    reply_to_id: uuid.UUID | None = None,
) -> Message:
    # Load conversation with participants
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.participants))
        .where(Conversation.id == conv_id, Conversation.is_archived == False)
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise NotFoundError("Conversation not found")

    _check_access(conv, actor, {p.user_id for p in conv.participants})

    # Блокировка мессенджера (правки 2026-06-11): заблокированный админом клиент
    # не может писать ни в один чат — «доступ ограничен».
    if actor.role == "client" and await auth_client.is_messenger_blocked(redis, actor.id):
        raise ForbiddenError("Доступ ограничен")

    await _check_message_rate(redis, actor.id, conv_id)

    # Reply-to (правки 2026-06-24): родитель должен существовать и принадлежать
    # этому же диалогу — иначе игнорируем (не считаем критичной ошибкой).
    if reply_to_id is not None:
        parent_result = await db.execute(
            select(Message.id).where(
                Message.id == reply_to_id,
                Message.conversation_id == conv_id,
                Message.is_archived == False,  # noqa: E712
            )
        )
        if parent_result.scalar_one_or_none() is None:
            reply_to_id = None

    # Staff (manager/admin) bypass the participant check in _check_access but are
    # not recorded in conversation_participants. Auto-enroll them on first message
    # so mark_read / unread badges and call participant lists work correctly.
    if actor.role in {"manager", "admin"}:
        already_in = any(p.user_id == actor.id for p in conv.participants)
        if not already_in:
            from datetime import datetime as _dt, timezone as _tz
            db.add(ConversationParticipant(
                conversation_id=conv_id,
                user_id=actor.id,
                user_role=actor.role,
                last_read_at=_dt.now(_tz.utc),
            ))
            await db.flush()
            await db.refresh(conv, ["participants"])

    msg = Message(
        conversation_id=conv_id,
        sender_id=actor.id,
        sender_role=actor.role,
        sender_name=actor.name,
        msg_type=msg_type,
        text=text,
        msg_metadata=metadata,
        reply_to_id=reply_to_id,
    )
    db.add(msg)

    # Update conversation updated_at
    from datetime import datetime, timezone
    from sqlalchemy import update as sa_update
    await db.execute(
        sa_update(Conversation)
        .where(Conversation.id == conv_id)
        .values(updated_at=datetime.now(timezone.utc))
    )

    await db.commit()
    await db.refresh(msg)

    # Publish to events:chat so notification_service can fan out to recipients.
    # Членство определяется snapshot-полями (client_id/driver_id), а не таблицей
    # participants (она наполняется лишь при ОТКРЫТИИ чата). Берём объединение,
    # иначе первое сообщение водителя в свежем заказ-чате не доходило бы до клиента,
    # ещё не открывавшего диалог. notification_service сам исключит отправителя.
    recipient_ids = {str(p.user_id) for p in conv.participants}
    if conv.client_id:
        recipient_ids.add(str(conv.client_id))
    if conv.driver_id:
        recipient_ids.add(str(conv.driver_id))
    participant_ids = list(recipient_ids)
    try:
        await redis.publish("events:chat", json.dumps({
            "event": "chat_message",
            "conv_id": str(conv_id),
            "sender_id": str(actor.id),
            "sender_name": actor.name,
            "body": text,
            "participant_ids": participant_ids,
        }))
    except Exception:
        logger.exception("Failed to publish chat event")

    return msg


async def post_system_message(
    db: AsyncSession,
    conv_id: uuid.UUID,
    text: str,
    redis: aioredis.Redis,
    metadata: dict | None = None,
    msg_type: str = "system",
    sender_name: str = "Система",
    notify_user_ids: list[uuid.UUID] | None = None,
) -> Message:
    """Вставить системное сообщение в диалог.
    Используется внутренними сервисами (call_service, future order_service)
    через /internal-эндпоинт с X-Internal-Secret. _check_access не вызывается —
    отправитель уже доверенный.

    Системные сообщения НЕ публикуются в events:chat (notification_service
    их не разносит как «новое сообщение»), но публикуются в chat:{conv_id}
    чтобы WS-клиенты увидели их мгновенно. Исключение — notify_user_ids: этим
    людям уходит обычное уведомление о сообщении (счёт клиенту, 15.12.2026).
    """
    # Проверка существования и не-архивности диалога
    result = await db.execute(
        select(Conversation).where(
            Conversation.id == conv_id, Conversation.is_archived == False  # noqa: E712
        )
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise NotFoundError("Conversation not found")

    msg = Message(
        conversation_id=conv_id,
        sender_id=SYSTEM_SENDER_ID,
        sender_role="system",
        sender_name=sender_name,
        msg_type=msg_type,
        text=text,
        msg_metadata=metadata,
    )
    db.add(msg)
    await db.execute(
        sa_update(Conversation)
        .where(Conversation.id == conv_id)
        .values(updated_at=datetime.now(timezone.utc))
    )
    await db.commit()
    await db.refresh(msg)

    # Мгновенная доставка в открытые WS — payload должен соответствовать
    # тому, что собирает websocket.py (см. _broadcast_payload).
    try:
        await redis.publish(f"chat:{conv_id}", json.dumps({
            "id": str(msg.id),
            "conversation_id": str(msg.conversation_id),
            "sender_id": str(msg.sender_id),
            "sender_role": msg.sender_role,
            "sender_name": msg.sender_name,
            "msg_type": msg.msg_type,
            "text": msg.text,
            "metadata": msg.msg_metadata,
            "created_at": msg.created_at.isoformat(),
        }))
    except Exception:
        logger.exception("Failed to publish system message to WS channel")

    if notify_user_ids:
        try:
            await redis.publish("events:chat", json.dumps({
                "event": "chat_message",
                "conv_id": str(conv_id),
                "sender_id": str(SYSTEM_SENDER_ID),
                "sender_name": sender_name,
                "body": text,
                "participant_ids": [str(uid) for uid in notify_user_ids],
            }))
        except Exception:
            logger.exception("Failed to publish chat event for system message")

    return msg


async def get_messages(
    db: AsyncSession,
    conv_id: uuid.UUID,
    actor: TokenUser,
    limit: int = 50,
    before_id: uuid.UUID | None = None,
) -> list[Message]:
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.participants))
        .where(Conversation.id == conv_id, Conversation.is_archived == False)
    )
    conv = result.scalar_one_or_none()
    if not conv:
        raise NotFoundError("Conversation not found")

    _check_access(conv, actor, {p.user_id for p in conv.participants})

    q = select(Message).where(
        Message.conversation_id == conv_id,
        Message.is_archived == False,
    )

    if before_id:
        # Cursor-based pagination: get messages before given message id
        ref_result = await db.execute(
            select(Message.created_at).where(Message.id == before_id)
        )
        ref_ts = ref_result.scalar_one_or_none()
        if ref_ts:
            q = q.where(Message.created_at < ref_ts)

    q = q.order_by(Message.created_at.desc()).limit(limit)
    msgs_result = await db.execute(q)
    msgs = msgs_result.scalars().all()
    return list(reversed(msgs))


_REPLY_PREVIEW_TEXT_LIMIT = 120


async def load_reply_previews(
    db: AsyncSession, messages: list[Message]
) -> dict[uuid.UUID, dict]:
    """Батч-загрузка родителей для reply_preview — без N+1 на список сообщений.

    Возвращает {message_id: {"id", "sender_name", "text"}} только для тех
    сообщений из `messages`, у которых заполнен reply_to_id.
    """
    parent_ids = {m.reply_to_id for m in messages if m.reply_to_id is not None}
    if not parent_ids:
        return {}
    result = await db.execute(
        select(Message.id, Message.sender_name, Message.text).where(
            Message.id.in_(parent_ids)
        )
    )
    parents = {
        row.id: {"id": row.id, "sender_name": row.sender_name, "text": row.text}
        for row in result.all()
    }
    previews: dict[uuid.UUID, dict] = {}
    for m in messages:
        if m.reply_to_id is None:
            continue
        parent = parents.get(m.reply_to_id)
        if not parent:
            continue
        text = parent["text"]
        if len(text) > _REPLY_PREVIEW_TEXT_LIMIT:
            text = text[:_REPLY_PREVIEW_TEXT_LIMIT].rstrip() + "…"
        previews[m.id] = {
            "id": parent["id"],
            "sender_name": parent["sender_name"],
            "text": text,
        }
    return previews


async def set_message_pinned(
    db: AsyncSession,
    conv_id: uuid.UUID,
    msg_id: uuid.UUID,
    actor: TokenUser,
    is_pinned: bool,
    redis: aioredis.Redis,
) -> Message:
    """Закрепить/открепить сообщение для ВСЕХ участников диалога.

    Доступ — любой участник, у кого есть доступ к диалогу (_check_access),
    не только отправитель/staff: закреп — общая функция чата, а не модерация.
    """
    from sqlalchemy.orm import selectinload
    conv_result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.participants))
        .where(Conversation.id == conv_id, Conversation.is_archived == False)  # noqa: E712
    )
    conv = conv_result.scalar_one_or_none()
    if not conv:
        raise NotFoundError("Conversation not found")
    _check_access(conv, actor, {p.user_id for p in conv.participants})

    msg_result = await db.execute(
        select(Message).where(
            Message.id == msg_id,
            Message.conversation_id == conv_id,
            Message.is_archived == False,  # noqa: E712
        )
    )
    msg = msg_result.scalar_one_or_none()
    if not msg:
        raise NotFoundError("Message not found")

    msg.is_pinned = is_pinned
    await db.commit()
    await db.refresh(msg)

    try:
        await redis.publish(f"chat:{conv_id}", json.dumps({
            "event": "message_pinned" if is_pinned else "message_unpinned",
            "conversation_id": str(conv_id),
            "message_id": str(msg_id),
        }))
    except Exception:
        logger.exception("Failed to publish pin event")

    return msg


async def get_pinned_messages(
    db: AsyncSession,
    conv_id: uuid.UUID,
    actor: TokenUser,
) -> list[Message]:
    from sqlalchemy.orm import selectinload
    conv_result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.participants))
        .where(Conversation.id == conv_id, Conversation.is_archived == False)  # noqa: E712
    )
    conv = conv_result.scalar_one_or_none()
    if not conv:
        raise NotFoundError("Conversation not found")
    _check_access(conv, actor, {p.user_id for p in conv.participants})

    result = await db.execute(
        select(Message)
        .where(
            Message.conversation_id == conv_id,
            Message.is_pinned == True,  # noqa: E712
            Message.is_archived == False,  # noqa: E712
        )
        .order_by(Message.created_at.desc())
    )
    return list(result.scalars().all())


async def delete_message(
    db: AsyncSession,
    msg_id: uuid.UUID,
    actor: TokenUser,
    redis: aioredis.Redis | None = None,
) -> None:
    result = await db.execute(
        select(Message).where(Message.id == msg_id, Message.is_archived == False)
    )
    msg = result.scalar_one_or_none()
    if not msg:
        raise NotFoundError("Message not found")

    # Only sender or manager/admin can delete
    if msg.sender_id != actor.id and actor.role not in {"admin", "manager"}:
        raise ForbiddenError("Cannot delete this message")

    msg.is_archived = True
    conv_id = msg.conversation_id
    await db.commit()

    # Realtime: убрать сообщение из открытых чатов других участников (правки 2026-07-21)
    if redis is not None:
        try:
            await redis.publish(f"chat:{conv_id}", json.dumps({
                "event": "message_deleted",
                "conversation_id": str(conv_id),
                "message_id": str(msg_id),
                "deleted_by": str(actor.id),
            }))
        except Exception:
            logger.warning("delete_message publish failed for conv %s", conv_id, exc_info=True)


# ─────────────────────────────────────────────────────────────────────────────
# Поиск по сообщениям (правки 2026-09-21)
# ─────────────────────────────────────────────────────────────────────────────

# Короче двух символов искать бессмысленно: выдача — вся переписка.
MIN_SEARCH_LEN = 2
MAX_SEARCH_RESULTS = 100
DEFAULT_SEARCH_LIMIT = 50

_LIKE_SPECIAL = re.compile(r"([%_\\])")


def escape_like(value: str) -> str:
    """Экранирует спецсимволы LIKE, чтобы «100%» искалось как текст."""
    return _LIKE_SPECIAL.sub(r"\\\1", value)


async def search_messages(
    db: AsyncSession,
    actor: TokenUser,
    query: str,
    conversation_id: uuid.UUID | None = None,
    limit: int = DEFAULT_SEARCH_LIMIT,
) -> list[dict]:
    """Ищет текст по всем диалогам, доступным этому человеку.

    Область поиска — ровно то же условие видимости, что и у списка чатов:
    ни приватная группа, ни личный чат чужими глазами не видны.
    """
    text = (query or "").strip()
    if len(text) < MIN_SEARCH_LEN:
        raise ValidationError(f"Запрос короче {MIN_SEARCH_LEN} символов")
    limit = max(1, min(limit, MAX_SEARCH_RESULTS))

    pattern = f"%{escape_like(text)}%"
    stmt = (
        select(Message, Conversation)
        .join(Conversation, Conversation.id == Message.conversation_id)
        .where(
            Message.is_archived == False,  # noqa: E712
            Conversation.is_archived == False,  # noqa: E712
            conversation_visibility(actor),
            Message.text.ilike(pattern, escape="\\"),
        )
        .order_by(Message.created_at.desc())
        .limit(limit)
    )
    if conversation_id is not None:
        stmt = stmt.where(Message.conversation_id == conversation_id)

    rows = (await db.execute(stmt)).all()
    return [
        {
            "id": msg.id,
            "conversation_id": msg.conversation_id,
            "conversation_kind": conv.kind.value if hasattr(conv.kind, "value") else conv.kind,
            "conversation_title": conv.title,
            "conversation_group_code": conv.group_code,
            "sender_id": msg.sender_id,
            "sender_name": msg.sender_name,
            "msg_type": msg.msg_type,
            "text": msg.text,
            "created_at": msg.created_at,
        }
        for msg, conv in rows
    ]
