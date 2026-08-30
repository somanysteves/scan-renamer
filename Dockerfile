# Everything Claude needs to read a scanned document, in one image.
#
# poppler-utils is the load-bearing one: Claude Code's Read tool shells out to
# pdftoppm to render PDF pages as images. Without it, image-only scans (which is
# what the Epson produces) come back unreadable.
FROM node:22-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
        poppler-utils \
        qpdf \
        python3 \
        ca-certificates \
        git \
        ripgrep \
    && rm -rf /var/lib/apt/lists/*

RUN npm install -g @anthropic-ai/claude-code && npm cache clean --force

# Run as the host user so renamed files keep sane ownership on the bind mount.
ARG UID=1000
ARG GID=1000
RUN groupmod -g ${GID} node 2>/dev/null || true; \
    usermod -u ${UID} -g ${GID} node 2>/dev/null || true

# Claude Code keeps its own config/credentials here, bind-mounted from the host.
# ANTHROPIC_API_KEY takes precedence when set; this is the fallback, and the
# startup banner says which of the two is actually in use.
ENV CLAUDE_CONFIG_DIR=/claude-config
ENV SCAN_DIR=/scans
ENV STATE_DIR=/state
ENV PYTHONUNBUFFERED=1

COPY rename_scans.py undo.py blankpages.py claude_cli.py migrate_existing.py backfill.py /app/
RUN chmod +x /app/rename_scans.py /app/undo.py /app/blankpages.py

USER node
WORKDIR /app

# Fails once the watcher halts on a credential failure, or once it stops
# completing passes. Without it a container whose credentials had died looked
# exactly like a container with nothing to do.
HEALTHCHECK --interval=60s --timeout=20s --start-period=180s --retries=2 \
    CMD python3 /app/rename_scans.py --healthcheck || exit 1

ENTRYPOINT ["python3", "/app/rename_scans.py"]
CMD ["--watch"]
