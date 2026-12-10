# Running SQL ViewBuilder with Docker

The image holds the app, Python 3.11 and Microsoft ODBC Driver 18. Settings and secrets come from `backend/.env` at
run time (it is never copied into the image).

## Local

```bash
cp backend/.env.example backend/.env      # fill in the database and LLM values
docker compose build
docker compose up -d
```

Open http://127.0.0.1:8090. The port is published on the loopback only.

| Task | Command |
|---|---|
| Check settings and the database | `docker compose run --rm app python main.py doctor` |
| Build the table cache | `docker compose run --rm app python main.py cache build` |
| Build from the command line | `docker compose run --rm app python main.py build "FLAF status of the wells"` |
| Logs | `docker compose logs -f` |
| Stop | `docker compose down` (volumes are kept; add `-v` to delete them) |
| Live code reload | `docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build` |

Another port: `SVB_PORT=9000 docker compose up -d`.

## Data that survives restarts

Named volumes: `svb_cache` (table structure, rebuilt after 24 h), `svb_out` (one folder per run), `svb_logs`.

## Server (build on the server, no registry)

```bash
git pull
docker compose build
docker compose up -d
```

Plain `docker compose` never loads the dev file. `backend/.env` must exist on the server, and `SVB_API_KEY` should be set
there. The port is bound to `127.0.0.1:8090`, so an nginx on the host can proxy to it. For the live log (server-sent
events) the proxy needs `proxy_buffering off;` and a long `proxy_read_timeout`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `env file backend/.env not found` | `cp backend/.env.example backend/.env` |
| Cannot reach the database | The container must reach `SVB_DB_SERVER`. For a database on the Docker host use `host.docker.internal` and uncomment `extra_hosts` in `docker-compose.yml` |
| Certificate error | `SVB_DB_TRUST_SERVER_CERTIFICATE=yes` |
| Port already in use | `SVB_PORT=<free port>` |
| Container `unhealthy` | `docker compose logs app`; `/api/health` must answer inside the container |
