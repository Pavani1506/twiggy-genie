# twiggy-genie
AI-powered food ordering platform using MCP

## Quickstart (Milestone 1)

1. Install dependencies:
   ```bash
   uv sync --frozen
   npm ci --no-audit --no-fund
   ```
2. Initialize the database and import the dataset (kept outside Git in `./data` or passed via `--archive`):
   ```bash
   uv run python -m app.scripts.seed
   ```
3. Start the FastAPI server:
   ```bash
   uv run uvicorn app.main:app --reload
   ```
4. Run tests:
   ```bash
   uv run pytest
   ```

See [docs/database-setup.md](docs/database-setup.md) for environment variables, PostgreSQL setup, deployment-time ZIP import, validation rules, and API details.
