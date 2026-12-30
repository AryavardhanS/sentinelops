FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY sentinelops ./sentinelops
RUN pip install --no-cache-dir . && useradd --create-home app && mkdir /app/data && chown -R app:app /app/data
USER app
EXPOSE 8000
CMD ["sentinelops","serve","--host","0.0.0.0","--port","8000"]
