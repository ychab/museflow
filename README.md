# MuseFlow

![Python](https://img.shields.io/badge/python-3.15-blue?logo=python&logoColor=white)
[![CI](https://github.com/ychab/museflow/actions/workflows/ci.yml/badge.svg)](https://github.com/ychab/museflow/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/ychab/museflow/graph/badge.svg)](https://codecov.io/gh/ychab/museflow)
[![Docs](https://img.shields.io/badge/docs-ychab.github.io%2Fmuseflow-blue?logo=materialformkdocs&logoColor=white)](https://ychab.github.io/museflow/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://www.mypy-lang.org/static/mypy_badge.svg)](https://mypy-lang.org/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)

MuseFlow turns your own streaming history (exported through your GDPR right of access) into an AI taste profile, then generates **discovery** playlists of music you don't know yet, and **rediscovery** playlists of forgotten favourites from your own past. You rate tracks in a feedback loop instead of an algorithm guessing for you.

The AI steps run on the model of your choice through [OpenRouter](https://openrouter.ai/), and every paid command
shows what it cost.

MuseFlow is an API for a few users, built with FastAPI: each user has an account, and the long flows (history import,
taste profile build, playlist creation) run as background jobs on Celery workers. A CLI, built with Typer, is the
operator's tool on the server. It is a personal project and a showcase. For now, **only
[Spotify](https://open.spotify.com/) is supported**.

## Documentation

Full documentation: **<https://ychab.github.io/museflow/>**

*   [Product](https://ychab.github.io/museflow/product/): why MuseFlow exists, the V1 → V2 pivot, V3 (any model), V4 (an API for a few users), lessons learned.
*   [User guide](https://ychab.github.io/museflow/user-guide/): the [API](https://ychab.github.io/museflow/user-guide/api/), from an account to a first job, and the operator's [CLI](https://ychab.github.io/museflow/user-guide/cli/), with its "first playlist" flow.
*   [Technical](https://ychab.github.io/museflow/technical/): hexagonal architecture, API and workers, LLM pipeline, testing.
*   [System design](https://ychab.github.io/museflow/system-design/): the principles behind the code, each taught through the MuseFlow code that applies it.

How this project is built with AI agents: [AI-assisted development](https://ychab.github.io/museflow/technical/ai-assisted-development/).

## Requirements

To work with this project, you will need the following tools installed on your machine:

*   **Python**: 3.15
*   **UV**: the `UV_VERSION` of the [`Dockerfile`](Dockerfile)
*   **Docker Compose**: v2
*   **direnv**: For automatic environment variable loading ([install guide](https://direnv.net/docs/installation.html))

For the Spotify connector:

*   **Spotify Developer Account**: You need a Spotify account and access to the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard/).
*   **Spotify App**: Create an app in the Spotify Developer Dashboard to get a `Client ID` and `Client Secret`.

## Installation

Follow these steps to set up the project locally:

1.  **Clone the repository:**

    ```bash
    git clone https://github.com/ychab/museflow
    cd museflow
    ```

2.  **Install dependencies:**

    You can install dependencies and pre-commit hooks in one go using the Makefile:

    ```bash
    make install
    ```

    Alternatively, you can install them manually:

    *   **Install dependencies:**
        ```bash
        make install-deps
        # OR
        uv sync --all-groups
        ```

    *   **Install pre-commit hooks:**
        ```bash
        make install-precommit
        # OR
        uv run pre-commit install
        ```

## Configuration

Before running the application, you need to configure the environment variables and your Spotify App.

1.  **Environment Variables:**

    Non-secret defaults are in `.envrc` and loaded automatically by `direnv` when you enter the project directory. You only need to supply secrets.

    ```bash
    # Copy the example secrets file and fill in your values
    cp .env.example .env

    # Allow direnv to load .envrc (one-time, per clone)
    direnv allow
    ```

    Open `.env` and fill in the required secrets:
    *   `SPOTIFY_CLIENT_ID`: Your Spotify App Client ID.
    *   `SPOTIFY_CLIENT_SECRET`: Your Spotify App Client Secret.
    *   `OPENROUTER_API_KEY`: Your OpenRouter API key.
    *   `MUSEFLOW_JWT_SIGNING_KEY`: The key signing the API access tokens (min 32 characters, generate with `openssl rand -hex 32`).
    *   `MUSEFLOW_PROVIDER_TOKEN_ENCRYPTION_KEY`: The key encrypting the Spotify tokens in the database, distinct from the one above (min 32 characters, `openssl rand -hex 32`). Changing it means reconnecting with `museflow provider connect`.

    Set `MUSEFLOW_CLI_DEFAULT_EMAIL` to skip `--email` on the CLI commands (except the `users` ones): the option wins over the environment, which wins over `.env`. An invalid email stops the app at startup; an empty value means not set.

    Personal overrides (e.g. a non-standard `DATABASE_PORT`) can also be added to `.env` — they take precedence over `.envrc` defaults.

2.  **Spotify App Configuration:**

    You must add the redirect URIs to your Spotify App settings in the Developer Dashboard.

    *   Go to your app in the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard/).
    *   Click on "Edit Settings".
    *   Under "Redirect URIs", add the callback URLs:
        *   `http://127.0.0.1:65535/cli/callback` for the CLI (`provider connect`): its port is
            `MUSEFLOW_CLI_OAUTH_REDIRECT_PORT`.
        *   For the API, the page or app scheme of each client (e.g. `https://app.example.com/spotify/callback`,
            `museflow://spotify/callback`), also listed in `SPOTIFY_REDIRECT_URIS`: the API refuses any other. The
            provider sends the browser back to the client, which hands the code and the state to
            `POST /api/v1/spotify/connect/complete` with its Bearer token.

## Running the Application

You can run the application and the database using Docker Compose or the provided Makefile.

**Using Makefile:**

*   **Start the whole stack (DB, RabbitMQ, Redis, App, workers, relay, beat), with its development tools:**
    ```bash
    make up
    ```
    *The API answers on `http://127.0.0.1:8000`, its Swagger on `/docs`; the emails land in Mailpit on
    `http://127.0.0.1:8025`, the traces and metrics in Grafana on `http://127.0.0.1:3001`.*

*   **Run the API server locally (with hot reload):**
    ```bash
    make run
    ```
    *Note: You need to have the database running (`make up-db`).*

*   **Run a Celery worker locally:**
    ```bash
    make run-worker
    ```
    *Note: It starts the database and RabbitMQ, then consumes the tasks waiting in the queue. `make broker-queues`
    and `make broker-dead-letters` show the queues and the failed tasks; the RabbitMQ UI is on
    `http://localhost:15672`.*

*   **Run the relay locally**, which publishes the jobs the API records:
    ```bash
    make run-relay
    ```

*   **Run Celery beat locally**, which sends the periodic job sweep:
    ```bash
    make run-beat
    ```

**Using Docker Compose directly**, as an operator: the stack alone, without Mailpit or Grafana, its settings from
the whole `.env`:

```bash
docker compose up -d
```

## Development

**Linting and Formatting:**

```bash
make lint
```

**Running Tests:**

```bash
make test
```

**Documentation (live preview):**

```bash
make docs-serve
```

## License

MIT, see [LICENSE](LICENSE).
