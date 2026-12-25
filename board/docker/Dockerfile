# syntax=docker/dockerfile:1.7
# The program and nothing else: it needs no package beside Python.
#   docker build -f board/docker/Dockerfile -t boardkeeper board
FROM python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=UTC
WORKDIR /app
COPY boardkeeper ./boardkeeper
# Compiled now, because nothing can be written later. Without the list of time zones it would not know when it is morning.
RUN python -m compileall -q boardkeeper \
 && python -c "from zoneinfo import ZoneInfo; ZoneInfo('America/New_York'); import boardkeeper.__main__" \
 && chmod -R a-w /app
USER 65532:65532
EXPOSE 8000
# BOARD_PLAN, BOARD_FILE, BOARD_TOKEN and HA_TOKEN have no default on purpose.
ENTRYPOINT ["python", "-m", "boardkeeper"]
