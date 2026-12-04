FROM python:3.13-slim-trixie

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY memtest ./memtest
RUN mkdir captures && chown 1000:1000 captures

USER 1000:1000
CMD ["python", "-u", "-m", "memtest", "serve", "--bind", "0.0.0.0"]
