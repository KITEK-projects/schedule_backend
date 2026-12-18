import json
from datetime import date

from django.core.cache import cache
from django.test import Client as DjangoClient
from django.test import TestCase, override_settings

from schedule.models import Client, Lesson, ScheduleDay


@override_settings(
    AI_SCHEDULE_API_TOKEN="test-token",
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        }
    },
)
class PredictLocationAPITest(TestCase):
    def setUp(self):
        cache.clear()
        self.http = DjangoClient()
        self.url = "/api/schedule/ai/locations"
        self.client = Client.objects.create(client_name="ИСР-42")
        self.schedule_day = ScheduleDay.objects.create(
            client=self.client,
            date=date(2026, 12, 12),
        )

    def create_lesson(self, title="A", number=1, location="100"):
        return Lesson.objects.create(
            schedule=self.schedule_day,
            number=number,
            title=title,
            type="lecture",
            partner="Преподаватель",
            location=location,
        )

    @staticmethod
    def make_payload(
        client_name="ИСР-42",
        schedule_date="2026-12-12",
        lessons=None,
    ):
        if lessons is None:
            lessons = [
                {
                    "number": 1,
                    "items": [{"location": "21", "confidence": 88}],
                }
            ]
        return [
            {
                "client_name": client_name,
                "client_confidence": 96,
                "schedule": {
                    "date": schedule_date,
                    "lessons": lessons,
                },
            }
        ]

    def post(self, payload, token="test-token"):
        headers = {}
        if token is not None:
            headers["HTTP_X_API_TOKEN"] = token
        return self.http.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **headers,
        )

    def test_updates_locations_and_returns_them_in_schedule(self):
        first = self.create_lesson(title="A", location="100")
        second = self.create_lesson(title="B", location="101")
        old_last_update = self.client.last_update
        payload = self.make_payload(
            lessons=[
                {
                    "number": 1,
                    "items": [
                        {"location": " 21 ", "confidence": -1000},
                        {"location": "59", "confidence": 1000},
                    ],
                }
            ]
        )

        response = self.post(payload)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"updated_count": 2, "rejected_count": 0, "errors": []},
        )
        first.refresh_from_db()
        second.refresh_from_db()
        self.client.refresh_from_db()
        self.assertEqual(first.predict_location, "21")
        self.assertEqual(second.predict_location, "59")
        self.assertEqual(first.location, "100")
        self.assertEqual(second.location, "101")
        self.assertGreater(self.client.last_update, old_last_update)

        schedule_response = self.http.get(
            "/api/schedule",
            {"client_name": self.client.client_name},
            HTTP_X_CLIENT_TIME="2026-12-12",
        )
        self.assertEqual(schedule_response.status_code, 200)
        items = schedule_response.json()["schedules"][0]["lessons"][0]["items"]
        self.assertEqual(
            [item["predict_location"] for item in items],
            ["21", "59"],
        )

    def test_rejects_missing_and_invalid_token(self):
        lesson = self.create_lesson()

        for token in (None, "wrong-token"):
            with self.subTest(token=token):
                response = self.post(self.make_payload(), token=token)
                self.assertEqual(response.status_code, 401)

        lesson.refresh_from_db()
        self.assertIsNone(lesson.predict_location)

    @override_settings(AI_SCHEDULE_API_TOKEN=None)
    def test_returns_503_when_token_is_not_configured(self):
        response = self.post(self.make_payload())
        self.assertEqual(response.status_code, 503)

    def test_partial_update_collects_all_errors_without_creating_records(self):
        lesson = self.create_lesson()
        payload = self.make_payload(
            lessons=[
                {
                    "number": 1,
                    "items": [
                        {"location": "21", "confidence": 88},
                        {"location": "59", "confidence": 88},
                    ],
                }
            ]
        )
        payload.extend(
            [
                *self.make_payload(schedule_date="2026-12-13"),
                *self.make_payload(
                    lessons=[
                        {
                            "number": 99,
                            "items": [{"location": "60", "confidence": 88}],
                        }
                    ]
                ),
                *self.make_payload(client_name="НЕИЗВЕСТНАЯ-ГРУППА"),
            ]
        )

        response = self.post(payload)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["updated_count"], 1)
        self.assertEqual(data["rejected_count"], 4)
        self.assertEqual(
            [error["code"] for error in data["errors"]],
            [
                "lesson_item_not_found",
                "schedule_day_not_found",
                "lesson_not_found",
                "client_not_found",
            ],
        )
        self.assertEqual(
            [error["item_index"] for error in data["errors"]],
            [1, 0, 0, 0],
        )
        lesson.refresh_from_db()
        self.assertEqual(lesson.predict_location, "21")
        self.assertEqual(Client.objects.count(), 1)
        self.assertEqual(ScheduleDay.objects.count(), 1)
        self.assertEqual(Lesson.objects.count(), 1)

    def test_invalid_input_returns_422_without_updates(self):
        lesson = self.create_lesson()
        invalid_payloads = [
            self.make_payload(schedule_date="2026-12"),
            self.make_payload(
                lessons=[
                    {
                        "number": 1,
                        "items": [{"location": " ", "confidence": 88}],
                    }
                ]
            ),
            self.make_payload(
                lessons=[
                    {
                        "number": 0,
                        "items": [{"location": "21", "confidence": 88}],
                    }
                ]
            ),
        ]

        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.post(payload)
                self.assertEqual(response.status_code, 422)

        lesson.refresh_from_db()
        self.assertIsNone(lesson.predict_location)
