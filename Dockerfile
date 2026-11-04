ARG PYTHON_VERSION=3.12

# --- ggsel_py: исходники из GitHub ------------------------------------------------------------
# Локальная копия вместо GitHub: docker build --build-context ggsel_py=D:/ggsel_py .
# (этап `ggsel_py` заменяется папкой целиком: в ней должны быть ggsel_py/ и requirements.txt)
FROM python:${PYTHON_VERSION}-slim AS ggsel_py_download
ARG GGSEL_PY_REPO=Shprotoli/py-GgselApi
# Ветка, тег или SHA коммита
ARG GGSEL_PY_REF=main
COPY docker/fetch_ggsel_py.py /tmp/fetch_ggsel_py.py
RUN python /tmp/fetch_ggsel_py.py "$GGSEL_PY_REPO" "$GGSEL_PY_REF" /src

FROM scratch AS ggsel_py
COPY --from=ggsel_py_download /src/ /

# --- base: Python 3.12, зависимости, ggsel_py и ggselflow -----------------------------------
FROM python:${PYTHON_VERSION}-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app:/opt/ggsel_py
WORKDIR /app

COPY requirements.txt ./requirements.txt
COPY --from=ggsel_py /requirements.txt /tmp/ggsel_py-requirements.txt
RUN pip install -r requirements.txt -r /tmp/ggsel_py-requirements.txt

COPY --from=ggsel_py /ggsel_py /opt/ggsel_py/ggsel_py
RUN rm -rf /opt/ggsel_py/ggsel_py/tests
COPY ggselflow ./ggselflow

# --- test: офлайн-тесты внутри образа (docker build --target test .) -----------------------
FROM base AS test
COPY requirements-dev.txt pytest.ini ./
RUN pip install -r requirements-dev.txt
COPY tests ./tests
RUN python -m pytest -q && rm -rf .cache

# --- runtime: проверочный бот (по умолчанию) ------------------------------------------------
FROM base AS runtime
COPY docker/app.py ./app.py
RUN useradd --system --no-create-home --uid 10001 ggsel \
    && python app.py --check
USER ggsel

# Файл обновляется после каждого успешного запроса баланса (HEARTBEAT_SECONDS)
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 \
    CMD ["python", "app.py", "--health"]

CMD ["python", "app.py"]
