# syntax=docker/dockerfile:1.7
# Connected Panel runtime: the default read-only ASGI gateway plus the built Svelte client.
# Build from the repository root so the Dockerfile-specific allowlist applies:
#   docker build -f panel/docker/Dockerfile -t panel:"$(cat panel/VERSION)" .
# Usage and boundaries: panel/docker/README.md.

ARG NODE_IMAGE=node:24.22.2-bookworm-slim@sha256:01d566e8d94d8c619591d78652babfccd3c6992a3dffa9ed5ab39e11cf6c70e9
ARG PYTHON_IMAGE=python:3.12.13-slim-bookworm@sha256:4766d8b510c428e595d74b9cc5bbb2fae8e26316fffb4adc89908d79aacd58a2
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0

FROM ${UV_IMAGE} AS uv

# Client: Node pinned by panel/client/.node-version, packages by package-lock.json.
FROM ${NODE_IMAGE} AS client
WORKDIR /src/panel/client
COPY panel/VERSION /src/panel/VERSION
COPY panel/client/package.json panel/client/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY panel/client/index.html panel/client/icon-sprite.ts panel/client/css-names.ts panel/client/svelte-runtime.ts panel/client/vite.config.ts panel/client/tsconfig.json ./
COPY panel/client/src ./src
RUN npm run build \
 && test -f dist/index.html && test -f dist/version.json && test -d dist/assets \
 && npm run build:controls && test "$(cat dist-controls/.room-controls)" = 1

# Gateway environment: production dependencies from panel/gateway/uv.lock, plus
# the ASGI server pinned in panel/runtime/requirements.txt.
FROM ${PYTHON_IMAGE} AS gateway
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/panel/venv
WORKDIR /src/panel/gateway
COPY panel/gateway/pyproject.toml panel/gateway/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --python /usr/local/bin/python3.12
COPY panel/runtime/requirements.txt /src/panel/runtime/requirements.txt
RUN uv pip install --python /opt/panel/venv/bin/python -r /src/panel/runtime/requirements.txt

FROM ${PYTHON_IMAGE}
ENV PATH=/opt/panel/venv/bin:$PATH \
    PYTHONPATH=/app/panel/gateway \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=UTC \
    PANEL_DIST_DIR=/app/dist
COPY --from=gateway /opt/panel/venv /opt/panel/venv
# Only the modules the connected runtime imports; the fixture server stays out.
COPY panel/gateway/panel_gateway/__init__.py \
     panel/gateway/panel_gateway/art_frame.py \
     panel/gateway/panel_gateway/countdown_style.py \
     panel/gateway/panel_gateway/entry_locks.py \
     panel/gateway/panel_gateway/art_reference.py \
     panel/gateway/panel_gateway/board_frame.py \
     panel/gateway/panel_gateway/board_ideas.py \
     panel/gateway/panel_gateway/board_drawings.json \
     panel/gateway/panel_gateway/climate_actions.py \
     panel/gateway/panel_gateway/climate_facts.py \
     panel/gateway/panel_gateway/lunch_actions.py \
     panel/gateway/panel_gateway/media_track.py \
     panel/gateway/panel_gateway/music_actions.py \
     panel/gateway/panel_gateway/board_actions.py \
     panel/gateway/panel_gateway/calendar_actions.py \
     panel/gateway/panel_gateway/card_context.py \
     panel/gateway/panel_gateway/card_http.py \
     panel/gateway/panel_gateway/countdown_actions.py \
     panel/gateway/panel_gateway/media_track.py \
     panel/gateway/panel_gateway/movie_actions.py \
     panel/gateway/panel_gateway/notice_actions.py \
     panel/gateway/panel_gateway/timer_actions.py \
     panel/gateway/panel_gateway/health_actions.py \
     panel/gateway/panel_gateway/health_words.py \
     panel/gateway/panel_gateway/board_readings.py \
     panel/gateway/panel_gateway/history_view.py \
     panel/gateway/panel_gateway/board_keeper.py \
     panel/gateway/panel_gateway/board_orders.py \
     panel/gateway/panel_gateway/board_shown.py \
     panel/gateway/panel_gateway/board_status.py \
     panel/gateway/panel_gateway/board_told.py \
     panel/gateway/panel_gateway/calendar_feed.py \
     panel/gateway/panel_gateway/calendar_layout.py \
     panel/gateway/panel_gateway/calendar_rules.py \
     panel/gateway/panel_gateway/camera_http.py \
     panel/gateway/panel_gateway/camera_names.py \
     panel/gateway/panel_gateway/camera_reader.py \
     panel/gateway/panel_gateway/camera_stills.py \
     panel/gateway/panel_gateway/camera_video.py \
     panel/gateway/panel_gateway/camera_video_http.py \
     panel/gateway/panel_gateway/camera_views.py \
     panel/gateway/panel_gateway/camera_wall.py \
     panel/gateway/panel_gateway/wall_codec.py \
     panel/gateway/panel_gateway/clock.py \
     panel/gateway/panel_gateway/config.py \
     panel/gateway/panel_gateway/connected.py \
     panel/gateway/panel_gateway/forecast.py \
     panel/gateway/panel_gateway/countdown_rows.py \
     panel/gateway/panel_gateway/movie_rows.py \
     panel/gateway/panel_gateway/rating_logos.py \
     panel/gateway/panel_gateway/photo_http.py \
     panel/gateway/panel_gateway/photo_config.py \
     panel/gateway/panel_gateway/photo_form.py \
     panel/gateway/panel_gateway/photo_settings.py \
     panel/gateway/panel_gateway/photo_frame.py \
     panel/gateway/panel_gateway/yard_frame.py \
     panel/gateway/panel_gateway/checker_rows.py \
     panel/gateway/panel_gateway/photo_reference.py \
     panel/gateway/panel_gateway/gateway.py \
     panel/gateway/panel_gateway/lunch_week.py \
     panel/gateway/panel_gateway/policy.py \
     panel/gateway/panel_gateway/protocol.py \
     panel/gateway/panel_gateway/room_exterior.py \
     panel/gateway/panel_gateway/room_facts.py \
     panel/gateway/panel_gateway/room_glance.py \
     panel/gateway/panel_gateway/room_details.py \
     panel/gateway/panel_gateway/room_keys.py \
     panel/gateway/panel_gateway/room_picks.py \
     panel/gateway/panel_gateway/room_players.py \
     panel/gateway/panel_gateway/room_tilt.py \
     panel/gateway/panel_gateway/room_history.py \
     panel/gateway/panel_gateway/state_history.py \
     panel/gateway/panel_gateway/room_names.py \
     panel/gateway/panel_gateway/room_shades.py \
     panel/gateway/panel_gateway/room_icons.py \
     panel/gateway/panel_gateway/room_levels.py \
     panel/gateway/panel_gateway/room_power.py \
     panel/gateway/panel_gateway/row_words.py \
     panel/gateway/panel_gateway/device_controls.py \
     panel/gateway/panel_gateway/access_commands.py \
     panel/gateway/panel_gateway/lan_controls.py \
     panel/gateway/panel_gateway/room_main.py \
     panel/gateway/panel_gateway/room_upstairs.py \
     panel/gateway/panel_gateway/schedule_cycle.py \
     panel/gateway/panel_gateway/schedule_glance.py \
     panel/gateway/panel_gateway/schedule_week.py \
     panel/gateway/panel_gateway/school_card.py \
     panel/gateway/panel_gateway/stills.py \
     panel/gateway/panel_gateway/summaries.py \
     panel/gateway/panel_gateway/weather_home.py \
     panel/gateway/panel_gateway/weather_sky.py \
     panel/gateway/panel_gateway/transport.py \
     panel/gateway/panel_gateway/upstream.py \
     /app/panel/gateway/panel_gateway/
COPY panel/runtime/serve.py /app/panel/runtime/serve.py
COPY panel/client/Roboto-LICENSE.txt /app/licenses/Roboto.txt
COPY --from=client /src/panel/client/dist /app/dist
COPY --from=client /src/panel/client/dist-controls /app/dist-controls
# Compile bytecode at build time so a read-only root filesystem needs no writes,
# and fail the build if the zone database the summaries rely on is missing.
RUN python -m compileall -q /app/panel \
 && python -c "from zoneinfo import ZoneInfo; ZoneInfo('America/New_York')" \
 && PYTHONPATH=/app:/app/panel/gateway python -c "from panel.runtime.serve import create_app" \
 && chmod -R a-w /app
USER 65532:65532
WORKDIR /app
EXPOSE 8000
# No defaults for private inputs: PANEL_ORIGIN, PANEL_HA_URL, PANEL_HA_TOKEN,
# PANEL_BINDINGS_FILE and PANEL_DISPLAYS_FILE must be supplied. The token
# is read on each upstream connection. Missing authorization leaves HA offline.
ENTRYPOINT ["python", "-m", "uvicorn", "panel.runtime.serve:create_app", "--factory", \
    "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
    "--ws", "websockets-sansio", "--ws-max-size", "4096", "--no-access-log"]
