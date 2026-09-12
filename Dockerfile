FROM python:3.10-slim

RUN apt-get update && apt-get install -y --no-install-recommends build-essential curl postgresql-client cron \
    && rm -rf /var/lib/apt/lists/*

# One application root. The image and the compose bind mount use the same path,
# so edited and executed code are the same tree.
WORKDIR /code
COPY requirements.txt /code/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY . /code
RUN mkdir -p /code/logs && chmod +x /code/cron-django-entrypoint.sh

EXPOSE 5005
ENTRYPOINT ["/code/cron-django-entrypoint.sh"]
CMD ["gunicorn", "--config", "gunicorn-cfg.py", "core.wsgi"]
