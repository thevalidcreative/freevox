FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
ENV FREEVOX_DATA=/data FREEVOX_MODELS=/models
VOLUME ["/data", "/models"]
EXPOSE 8000
# The first start downloads the models into /models; later starts skip that.
CMD ["sh", "-c", "python -m app.models && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
