FROM python:3.12-slim
LABEL io.modelcontextprotocol.server.name="io.github.Jasonatafricanow/facetide-mcp"
LABEL org.opencontainers.image.source="https://github.com/Jasonatafricanow/facetide-mcp"
LABEL org.opencontainers.image.licenses="MIT"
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
EXPOSE 8765 8768
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; r = urllib.request.urlopen('http://127.0.0.1:8765/api/bootstrap', timeout=3); assert r.status == 200"
# Default launches the web workbench on 0.0.0.0; override CMD with ["facetide-mcp"] for stdio MCP mode.
CMD ["facetide-web", "--no-browser", "--host", "0.0.0.0", "--port", "8765"]
