from dataclasses import dataclass
from datetime import date, datetime
from typing import List

from django.db import transaction
from django.db.models import QuerySet
from django.utils.timezone import localtime, now
from ninja.errors import HttpError

from notification.notification import send_notifications_by_clients
from schedule.models import Bell, Client, Lesson, ScheduleDay, ScheduleFile
from schedule.parsers import html_parse
from schedule.redis import clear_all_cache
from schedule.schemas import (
    ClientSchema,
    LessonItemSchema,
    LessonSchema,
    PredictClientScheduleSchema,
    PredictLessonSchema,
    PredictLocationErrorSchema,
    PredictLocationResponseSchema,
    ScheduleDaySchema,
)
from schedule.urls import is_lower_course


def get_schedule_for_client(client_name: str, client_time: date) -> ClientSchema:
    schedule_bells = BellService()
    scheduleDays: QuerySet[ScheduleDay] = ScheduleDay.objects.filter(
        client__client_name=client_name
    )
    client = Client.objects.filter(client_name=client_name).first()

    if client is None:
        raise HttpError(404, "Client not found")

    last_update_local = localtime(client.last_update).isoformat()

    data = ClientSchema(
        client_name=client.client_name,
        last_update=last_update_local,
        schedules=[],
    )

    for scheduleDay in scheduleDays:
        if scheduleDay.date < client_time:
            continue

        date = scheduleDay.format_date
        week_day = scheduleDay.week_day
        lessons: List[LessonSchema] = []

        for lesson in scheduleDay.lessons.all():
            # Ищем существующий урок с таким номером
            local_lesson = next(
                (obj for obj in lessons if obj.number == lesson.number), None
            )
            # Если урока нет - создаем новый и добавляем в список
            if local_lesson is None:
                local_lesson = LessonSchema(
                    number=lesson.number,
                    time=schedule_bells.get_bell_text(
                        lesson_number=lesson.number,
                        weekday=week_day,
                        client_name=(
                            lesson.partner if client.is_teacher else client.client_name
                        ),
                    ),
                    items=[],
                )
                lessons.append(local_lesson)

            # Добавляем информацию об уроке
            local_lesson.items.append(
                LessonItemSchema(
                    title=lesson.title,
                    type=lesson.type,
                    partner=lesson.partner,
                    location=lesson.location or "",
                    predict_location=lesson.predict_location,
                )
            )

        data.schedules.append(
            ScheduleDaySchema(
                date=date,
                week_day=week_day,
                lessons=sorted(lessons, key=lambda x: x.number),
            )
        )

    if len(data.schedules) == 0:
        data.schedules.append(
            ScheduleDaySchema(
                date=client_time.strftime("%Y-%m-%d"),
                week_day=client_time.weekday(),
                lessons=[],
            )
        )

    return data


def set_predicted_locations(
    payload: list[PredictClientScheduleSchema],
) -> PredictLocationResponseSchema:
    """Дополняет существующие пары кабинетами, распознанными ИИ."""
    errors: list[PredictLocationErrorSchema] = []
    lessons_to_update: dict[int, Lesson] = {}
    changed_client_ids: set[int] = set()

    def reject_item(
        client_data: PredictClientScheduleSchema,
        lesson_data: PredictLessonSchema,
        item_index: int,
        code: str,
        message: str,
    ) -> None:
        errors.append(
            PredictLocationErrorSchema(
                client_name=client_data.client_name,
                date=client_data.schedule.date.isoformat(),
                lesson_number=lesson_data.number,
                item_index=item_index,
                code=code,
                message=message,
            )
        )

    def reject_lesson(
        client_data: PredictClientScheduleSchema,
        lesson_data: PredictLessonSchema,
        code: str,
        message: str,
    ) -> None:
        for item_index in range(len(lesson_data.items)):
            reject_item(client_data, lesson_data, item_index, code, message)

    with transaction.atomic():
        for client_data in payload:
            client = Client.objects.filter(
                client_name=client_data.client_name
            ).first()

            if client is None:
                for lesson_data in client_data.schedule.lessons:
                    reject_lesson(
                        client_data,
                        lesson_data,
                        "client_not_found",
                        "Клиент не найден",
                    )
                continue

            schedule_day = ScheduleDay.objects.filter(
                client=client,
                date=client_data.schedule.date,
            ).first()

            if schedule_day is None:
                for lesson_data in client_data.schedule.lessons:
                    reject_lesson(
                        client_data,
                        lesson_data,
                        "schedule_day_not_found",
                        "День расписания не найден",
                    )
                continue

            for lesson_data in client_data.schedule.lessons:
                lessons = list(
                    schedule_day.lessons.filter(number=lesson_data.number)
                )

                if not lessons:
                    reject_lesson(
                        client_data,
                        lesson_data,
                        "lesson_not_found",
                        "Пара с указанным номером не найдена",
                    )
                    continue

                for item_index, item in enumerate(lesson_data.items):
                    if item_index >= len(lessons):
                        reject_item(
                            client_data,
                            lesson_data,
                            item_index,
                            "lesson_item_not_found",
                            "Элемент пары не найден",
                        )
                        continue

                    lesson = lessons[item_index]
                    lesson.predict_location = item.location
                    lessons_to_update[lesson.id] = lesson
                    changed_client_ids.add(client.id)

        if lessons_to_update:
            Lesson.objects.bulk_update(
                list(lessons_to_update.values()), ["predict_location"]
            )
            Client.objects.filter(id__in=changed_client_ids).update(last_update=now())

    if lessons_to_update:
        clear_all_cache()

    return PredictLocationResponseSchema(
        updated_count=len(lessons_to_update),
        rejected_count=len(errors),
        errors=errors,
    )


def _lessons_snapshot(lessons_qs) -> set[tuple]:
    """Снимок уроков в виде множества кортежей для сравнения."""
    return {
        (l.number, l.title, l.type, l.partner, l.location)
        for l in lessons_qs
    }


def _build_new_snapshot(lessons: list[dict]) -> set[tuple]:
    return {
        (
            l["number"],
            l["title"],
            l["type"],
            l["partner"],
            l.get("location", ""),
        )
        for l in lessons
    }


@dataclass
class ScheduleUpdateResult:
    has_changes: bool = False
    updated_clients: int = 0
    notified_clients: int = 0
    notifications_sent: int = 0


def set_schedule(
    content, uploaded_file, is_send_notifications: bool
) -> ScheduleUpdateResult:
    parsed_data = html_parse(content)
    file_clients: dict[int, Client] = {}
    changed_clients: dict[int, Client] = {}
    has_changes = False

    with transaction.atomic():
        for item in parsed_data:
            client, _ = Client.objects.get_or_create(
                client_name=item["client_name"],
                is_teacher=item["is_teacher"],
            )
            file_clients[client.id] = client

            client_changed = False

            for schedule in item["schedules"]:
                schedule_date = datetime.fromisoformat(schedule["date"]).date()
                new_snapshot = _build_new_snapshot(schedule["lessons"])

                schedule_day, created = ScheduleDay.objects.get_or_create(
                    date=schedule_date,
                    client=client,
                )

                if not created:
                    old_snapshot = _lessons_snapshot(schedule_day.lessons.all())
                    day_changed = old_snapshot != new_snapshot
                else:
                    # Новый день — это тоже изменение, даже если пар в нём нет:
                    # он появится в ответе API.
                    day_changed = True

                if day_changed:
                    schedule_day.lessons.all().delete()
                    Lesson.objects.bulk_create([
                        Lesson(
                            schedule=schedule_day,
                            number=l["number"],
                            title=l["title"],
                            type=l["type"],
                            partner=l["partner"],
                            location=l.get("location", ""),
                        )
                        for l in schedule["lessons"]
                    ])
                    client_changed = True
                    has_changes = True

            if client_changed:
                changed_clients[client.id] = client

        # Если в файле есть хоть одно изменение, обновляем время у всех клиентов
        # из этого файла, чтобы приложения запросили свежее расписание.
        if has_changes:
            Client.objects.filter(id__in=file_clients).update(last_update=now())

        ScheduleFile.objects.create(
            file_name=uploaded_file.name,
            schedule_file=uploaded_file,
        )

    result = ScheduleUpdateResult(
        has_changes=has_changes,
        updated_clients=len(changed_clients),
    )

    # Уведомления отправляем только после коммита и очистки кэша, иначе клиент
    # может получить push раньше, чем новое расписание станет доступно в API.
    if has_changes:
        clear_all_cache()

        if is_send_notifications and changed_clients:
            clients_to_notify = Client.objects.filter(id__in=changed_clients)
            result.notified_clients, result.notifications_sent = (
                send_notifications_by_clients(clients_to_notify)
            )

    return result


class BellService:
    @staticmethod
    def get_schedule_code(weekday: int, is_lower_course_weekday: bool) -> str:
        """
        Определяет код расписания на основе входных данных.
        Weekday: 0=Mon, ..., 5=Sat, 6=Sun
        """
        prefix = "lower" if is_lower_course_weekday else "upper"

        if weekday == 0:
            suffix = "mon"
        elif weekday == 5:
            suffix = "sat"
        else:
            suffix = "std"

        return f"{prefix}_{suffix}"

    @staticmethod
    def get_bell_text(lesson_number: int, weekday: int, client_name: str) -> str:
        is_lower = is_lower_course(client_name)

        code = BellService.get_schedule_code(weekday, is_lower)

        try:
            bell = Bell.objects.get(
                schedule_type__code=code,
                lesson_number=lesson_number
            )
            return bell.display_text
        except Bell.DoesNotExist:
            return "Нет времени"
