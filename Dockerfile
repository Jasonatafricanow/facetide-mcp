FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 facetide && useradd --uid 10001 --gid facetide --create-home facetide
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN python -m pip install --no-cache-dir . && python -m pip check
RUN mkdir -p /var/lib/facetide && chown facetide:facetide /var/lib/facetide
ENV FACETIDE_DB_PATH=/var/lib/facetide/facetide.sqlite3
USER facetide
EXPOSE 8765
# Default launches the local web workbench; override CMD with ["facetide-mcp"] for stdio MCP mode.
CMD ["facetide-web", "--no-browser", "--port", "8765"]
