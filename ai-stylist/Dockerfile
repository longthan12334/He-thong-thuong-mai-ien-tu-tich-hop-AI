FROM python:3.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    FASHION_MALL_DB_PATH=/app/data/fashion_mall.db \
    STYLIST_ADMIN_ENABLED=false
COPY serving/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && useradd --system --uid 10001 --create-home stylist
COPY core/ core/
COPY retrieval/ retrieval/
COPY agent/ agent/
COPY eval/prose_quality.py eval/prose_quality.py
COPY serving/__init__.py serving/stylist_api.py serving/cloud_bridge.py serving/
COPY serving/web/ serving/web/
USER stylist
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=4 \
    CMD python -c "import json, urllib.request; r=json.load(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)); assert r['status']=='ok' and r['catalogCount'] > 0"
CMD ["python", "serving/stylist_api.py", "--host", "0.0.0.0", "--port", "8000"]
