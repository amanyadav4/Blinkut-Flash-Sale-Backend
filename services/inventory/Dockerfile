FROM python:3.12-bookworm
WORKDIR /app
COPY shared /app/shared
COPY shared/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt
COPY services/inventory /app/service
ENV PYTHONPATH=/app
CMD ["uvicorn","service.main:app","--host","0.0.0.0","--port","8000"]
