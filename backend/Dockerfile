FROM grafana/k6:2.4.0 AS k6
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt requirements.lock ./
# Everything is installed from ready-made wheels, except nkeys: it is pure Python and only published as source (hash-checked here too)
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir --only-binary :all: --no-binary nkeys --require-hashes -r requirements.lock
COPY manage.py ./
COPY accounts accounts
COPY complaints complaints
COPY config config
COPY core core
COPY k6 k6
COPY --from=k6 /usr/bin/k6 /usr/local/bin/k6
RUN useradd -r -u 10001 app && mkdir -p /app/media && chown -R app /app/media
USER 10001
EXPOSE 8000
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
