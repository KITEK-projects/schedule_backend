from typing import Iterable

from django.db.models import QuerySet
from django.utils import timezone
from firebase_admin import exceptions, messaging

from notification.models import FCMToken
from schedule.models import Client

BATCH_SIZE = 500  # ограничение FCM API

# Токены с этими ошибками можно безвозвратно удалять. Остальные ошибки
# (квота, сеть, внутренняя ошибка Firebase) временные, токен при них валиден.
INVALID_TOKEN_ERRORS = (
    messaging.UnregisteredError,
    messaging.SenderIdMismatchError,
    exceptions.InvalidArgumentError,
)


def send_notifications_by_clients(clients: QuerySet[Client]) -> tuple[int, int]:
    """Отправляет push всем токенам переданных клиентов."""
    tokens = FCMToken.objects.filter(client__in=clients).select_related("client")
    return send_notifications(tokens)


def send_notifications(tokens: Iterable[FCMToken]) -> tuple[int, int]:
    """
    Отправляет push указанным токенам.

    Возвращает (количество клиентов, которым доставлено хотя бы одно сообщение,
    количество успешно отправленных сообщений).
    """
    messages: list[messaging.Message] = []
    token_map: list[tuple[str, int]] = []
    notified_client_ids: set[int] = set()
    sent_count = 0

    for token in tokens:
        client = token.client
        messages.append(
            messaging.Message(
                notification=messaging.Notification(
                    title=f"📅 Новое расписание для {client.client_name}",
                    body="Посмотри его в приложении",
                ),
                token=token.token,
            )
        )
        token_map.append((token.token, client.id))

        if len(messages) >= BATCH_SIZE:
            batch_sent, batch_clients = _send_batch(messages, token_map)
            sent_count += batch_sent
            notified_client_ids |= batch_clients
            messages.clear()
            token_map.clear()

    if messages:
        batch_sent, batch_clients = _send_batch(messages, token_map)
        sent_count += batch_sent
        notified_client_ids |= batch_clients

    return len(notified_client_ids), sent_count


def _send_batch(
    messages: list[messaging.Message], token_map: list[tuple[str, int]]
) -> tuple[int, set[int]]:
    try:
        response = messaging.send_each(messages)
        print(
            f"✅ Отправлено {response.success_count}, ❌ ошибок {response.failure_count}"
        )
    except Exception as e:
        print(f"🔥 Ошибка при отправке батча: {e}")
        return 0, set()

    bad_tokens: list[str] = []
    good_tokens: list[str] = []
    notified_client_ids: set[int] = set()

    for (token, client_id), resp in zip(token_map, response.responses):
        if resp.success:
            good_tokens.append(token)
            notified_client_ids.add(client_id)
        elif isinstance(resp.exception, INVALID_TOKEN_ERRORS):
            bad_tokens.append(token)
        else:
            print(f"⚠️ Не удалось отправить уведомление: {resp.exception}")

    if bad_tokens:
        deleted_count, _ = FCMToken.objects.filter(token__in=bad_tokens).delete()
        print(f"🗑️ Удалено {deleted_count} невалидных токенов")

    if good_tokens:
        FCMToken.objects.filter(token__in=good_tokens).update(
            last_used_at=timezone.now()
        )

    return response.success_count, notified_client_ids
