FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -m twiggy && mkdir /state && chown twiggy /state
COPY storage.py app.py commerce.py genie.py index.html ./
COPY data ./data
ENV PORT=8000 DB=/state/twiggy.db
USER twiggy
EXPOSE 8000
CMD ["sh","-c","exec uvicorn app:api --host 0.0.0.0 --port \"$PORT\""]
