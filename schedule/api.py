import secrets
from datetime import datetime
from typing import Optional

from django.conf import settings
from django.http import HttpRequest
from django.utils import timezone
from django.views.decorators.cache import cache_page
from ninja import Header, Router
from ninja.errors import HttpError

from schedule.services import get_schedule_for_client, set_predicted_locations

from .models import Client
from .schemas import (
    ClientListSchema,
    ClientSchema,
    PredictClientScheduleSchema,
    PredictLocationResponseSchema,
)

router = Router()


def is_admin(user):
    return user.is_staff


@router.post(
    "/ai/locations",
    response=PredictLocationResponseSchema,
    summary="Загрузка кабинетов, распознанных ИИ",
)
def upload_predicted_locations(
    request: HttpRequest,
    payload: list[PredictClientScheduleSchema],
    x_api_token: Optional[str] = Header(default=None, alias="X-API-TOKEN"),
):
    configured_token = settings.AI_SCHEDULE_API_TOKEN
    if not configured_token:
        raise HttpError(503, "Загрузка кабинетов от ИИ не настроена")
    if not x_api_token or not secrets.compare_digest(x_api_token, configured_token):
        raise HttpError(401, "Неверный API-токен")

    return set_predicted_locations(payload)


@cache_page(timeout=60 * 15, key_prefix="clients")
@router.get("/clients", response=ClientListSchema, summary="Получение клиентов")
def get_clients(request: HttpRequest):
    """Получение списка клиентов (группы и учителя)"""
    groups = Client.objects.filter(is_teacher=False).order_by("client_name")
    teachers = Client.objects.filter(is_teacher=True).order_by("client_name")
    return ClientListSchema(
        groups=[group.client_name for group in groups],
        teachers=[teacher.client_name for teacher in teachers],
    )


@cache_page(timeout=60 * 15, key_prefix="schedule")
@router.get("", response=ClientSchema, summary="Получение расписания")
def get_schedule(
    request: HttpRequest,
    client_name: str,
    x_client_time: Optional[str] = Header(default=None, alias="X-CLIENT-TIME"),
):
    "Получение списка расписания по клиенту и времени"

    if x_client_time:
        try:
            client_time = datetime.fromisoformat(x_client_time).date()
        except ValueError:
            raise HttpError(
                400, "Некорректный формат 'X-CLIENT-TIME', ожидается ISO 8601"
            )
    else:
        client_time = timezone.localdate()

    return get_schedule_for_client(client_name, client_time)
