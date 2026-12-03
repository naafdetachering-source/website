FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 FLASK_DEBUG=0
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 --create-home naaf && mkdir -p /data/private && chown -R naaf:naaf /data/private
COPY --chown=naaf:naaf . .
USER naaf
EXPOSE 8000
CMD ["gunicorn","--bind","0.0.0.0:8000","--workers","2","--timeout","90","app:app"]
