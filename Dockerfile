# syntax=docker/dockerfile:1.7

# ----------------------
# Общий базовый слой
# ----------------------
FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    POETRY_VIRTUALENVS_CREATE=false \
    POETRY_NO_INTERACTION=1

# Poetry ставится отдельным слоем, он меняется редко
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install poetry==2.5.3

WORKDIR /app

# Копируем и pyproject.toml, и poetry.lock: резолв зависимостей пропускается
COPY pyproject.toml poetry.lock ./

RUN --mount=type=cache,target=/root/.cache/pypoetry \
    --mount=type=cache,target=/root/.cache/pip \
    poetry install --no-root --only main

# ----------------------
# Этап разработки
# ----------------------
FROM base AS dev

RUN --mount=type=cache,target=/root/.cache/pypoetry \
    --mount=type=cache,target=/root/.cache/pip \
    poetry install --no-root

COPY . .

CMD ["sh", "-c", "python manage.py migrate && python manage.py runserver 0.0.0.0:8000"]

# ----------------------
# Этап продакшена
# ----------------------
FROM base AS prod

COPY . .

RUN python manage.py collectstatic --noinput

CMD ["sh", "-c", "python manage.py migrate && uvicorn app.asgi:application --host 0.0.0.0 --port 8000 --workers 2"]
