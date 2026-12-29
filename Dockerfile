# Builds the dataset from the saved raw pages in a clean environment.
#   docker build -t riot-patch-pipeline .
#   docker run --rm riot-patch-pipeline                         # build, print coverage and checks
#   docker run --rm -v "${PWD}/data:/app/data" riot-patch-pipeline   # ...and keep patches.duckdb
FROM python:3.12-slim

# uv installs exactly the versions in uv.lock, using this image's Python
RUN pip install --no-cache-dir uv
ENV UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /app

# Dependencies first: this layer is cached until pyproject.toml or uv.lock change
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev

COPY pipeline ./pipeline
COPY sql ./sql
COPY data/raw ./data/raw
COPY data/reference ./data/reference

CMD ["sh", "-c", "python -m pipeline load && python -m pipeline check"]
