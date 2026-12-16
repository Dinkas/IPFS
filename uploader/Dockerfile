FROM python:3.13-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY uploader ./uploader

EXPOSE 8000
CMD ["uvicorn", "uploader.main:app", "--host", "0.0.0.0", "--port", "8000"]
