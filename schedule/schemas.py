from datetime import date
from typing import Annotated, List, Optional

from ninja import Field, Schema
from pydantic import StringConstraints


ClientName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
]
PredictedLocation = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)
]


class ClientListSchema(Schema):
    groups: List[str]
    teachers: List[str]


class LessonItemSchema(Schema):
    title: str
    type: str
    partner: str
    location: Optional[str] = None
    predict_location: Optional[str] = None


class LessonSchema(Schema):
    number: int
    time: str
    items: List[LessonItemSchema]


class ScheduleDaySchema(Schema):
    date: str
    week_day: int
    lessons: List[LessonSchema]


class ClientSchema(Schema):
    client_name: str
    last_update: str
    schedules: List[ScheduleDaySchema] = Field(default_factory=list)


class PredictLocationItemSchema(Schema):
    location: PredictedLocation
    confidence: int


class PredictLessonSchema(Schema):
    number: int = Field(gt=0)
    items: List[PredictLocationItemSchema]


class PredictScheduleSchema(Schema):
    date: date
    lessons: List[PredictLessonSchema]


class PredictClientScheduleSchema(Schema):
    client_name: ClientName
    client_confidence: int
    schedule: PredictScheduleSchema


class PredictLocationErrorSchema(Schema):
    client_name: str
    date: str
    lesson_number: int
    item_index: int
    code: str
    message: str


class PredictLocationResponseSchema(Schema):
    updated_count: int
    rejected_count: int
    errors: List[PredictLocationErrorSchema]

