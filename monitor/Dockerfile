FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py docker_proxy.py .
COPY static/ ./static/

EXPOSE 8082

CMD ["python3", "server.py"]
