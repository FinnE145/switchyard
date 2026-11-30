# Pinned to the exact patch tag, not a floating minor tag -- a floating tag
# would silently move the production interpreter on an unrelated rebuild.
# Matches fe-pro's system Python, which the dev checkout's venv is built on.
#
# The web UI's Node build stage is added in roadmap step H, with the first UI.
FROM python:3.14.4-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# switchyard (2010): fe-pro's account for this service (SERVER.md, "Accounts";
# its own account because step G makes it reachable from the internet and its
# answers can steer sessions), which owns /srv/stacks/switchyard/data on the
# host. Never 1000 (finne): that uid is Finn, and root-equivalent. Every
# writable path is under /data, so /app stays root-owned and the service can't
# rewrite its own code.
ENV PYTHONDONTWRITEBYTECODE=1
RUN groupadd --gid 2010 switchyard && useradd --uid 2010 --gid 2010 --create-home switchyard
USER 2010:2010

EXPOSE 45650

# One worker: the server holds long-polls and live-update connections in
# memory (CLAUDE.md, Hard rules). 0.0.0.0 is inside the container's own
# network namespace; the host publishes it to 127.0.0.1 only (compose file).
# The entry point is provisional until roadmap step B creates the server.
CMD ["uvicorn", "server.app:app", "--host", "0.0.0.0", "--port", "45650", "--workers", "1"]
