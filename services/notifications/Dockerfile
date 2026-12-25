FROM python:3.12-bookworm
WORKDIR /app
COPY shared /app/shared
COPY shared/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY services/notifications /app/service
ENV PYTHONPATH=/app
CMD ["python","-m","service.main"]
