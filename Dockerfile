FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
    SC_DATA_ROOT=/data SC_RUN_ROOT=/runs SC_OLLAMA_URL=http://ollama:11434
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 10001 --create-home analyst \
    && mkdir /data /runs /downloads && chown analyst:analyst /runs /downloads
COPY sc_analyst ./sc_analyst
COPY LICENSE THIRD_PARTY.md ./
USER analyst
EXPOSE 8000
CMD ["uvicorn", "sc_analyst.api:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
