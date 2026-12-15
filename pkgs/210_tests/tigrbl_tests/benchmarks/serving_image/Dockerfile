ARG BASE_IMAGE=python@sha256:48d884813cf44e927cf64c5529dd630dd3b18338c6dc727991eef9b71e934a20
FROM ${BASE_IMAGE} AS base

FROM base AS build
WORKDIR /checkout
COPY pyproject.toml uv.lock README.md LICENSE NOTICE ./
COPY pkgs/ ./pkgs/
ENV UV_PROJECT_ENVIRONMENT=/opt/tigrbl-venv UV_LINK_MODE=copy
RUN --mount=type=cache,target=/root/.cache/uv \
    pip install --no-cache-dir uv==0.13.6 \
    && uv sync --locked --no-dev --package tigrbl --no-editable

FROM base AS warm
ENV PATH=/opt/tigrbl-venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=build /opt/tigrbl-venv /opt/tigrbl-venv
COPY pkgs/210_tests/tigrbl_tests/benchmarks/items_parity_fixture.py /app/
COPY pkgs/210_tests/tigrbl_tests/benchmarks/serving_image/warm_app.py /app/
EXPOSE 8000
CMD ["python", "-m", "warm_app"]

FROM build AS replay_build
RUN --mount=type=cache,target=/root/.cache/uv \
    uv pip install --python /opt/tigrbl-venv/bin/python cloudpickle==3.1.2
RUN mkdir /artifact \
    && /opt/tigrbl-venv/bin/python pkgs/210_tests/tigrbl_tests/benchmarks/serving_image/replay_items.py export \
        pkgs/210_tests/tigrbl_tests/benchmarks/items_parity_fixture.py /artifact/items-replay.zip

FROM base AS replay
ENV PATH=/opt/tigrbl-venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=replay_build /opt/tigrbl-venv /opt/tigrbl-venv
COPY --from=replay_build /artifact/items-replay.zip /app/items-replay.zip
COPY pkgs/210_tests/tigrbl_tests/benchmarks/serving_image/replay_items.py /app/
EXPOSE 8000
CMD ["python", "-m", "replay_items", "serve", "/app/items-replay.zip"]

FROM build AS hot_runner
ENV UV_PROJECT_ENVIRONMENT=/opt/tgpkhot-venv
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --package tgpkhot --no-editable

FROM base AS hot
ENV PATH=/opt/tgpkhot-venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=hot_runner /opt/tgpkhot-venv /opt/tgpkhot-venv
COPY --from=program /app.bin /app/app.bin
EXPOSE 8000
CMD ["tgpkhot", "serve", "--program", "/app/app.bin"]
