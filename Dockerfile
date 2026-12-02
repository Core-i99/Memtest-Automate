FROM python:3.13-slim-trixie

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY *.py ./
COPY ilo4 ./ilo4
COPY web ./web
RUN mkdir captures && chown 1000:1000 captures

USER 1000:1000
CMD ["python", "-u", "web_server.py", "--start", "--bind", "0.0.0.0"]
