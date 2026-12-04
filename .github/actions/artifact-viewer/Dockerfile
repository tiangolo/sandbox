FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /bin/uv
WORKDIR /action
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev
COPY app/action.py ./
CMD ["/action/.venv/bin/python", "/action/action.py"]
