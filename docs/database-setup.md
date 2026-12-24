# Database Setup & Dataset Import

This guide explains how to initialize the Twiggy Genie database and idempotently import the `twiggy_genie_v1` dataset without committing dataset files to Git.

## 1. Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./twiggy_genie.db` | SQLAlchemy connection string. `postgres://` and `postgresql://` URLs are automatically normalized to `postgresql+psycopg://`. |
| `TWIGGY_DATA_DIR` | `./data` | Local directory containing `restaurants.json` and `dishes.json`. |
| `TWIGGY_ARCHIVE` | *(unset)* | Optional path to the dataset ZIP archive (recommended for deployment). |
| `TWIGGY_AUTO_INIT_DB` | `true` | Automatically creates missing tables on FastAPI startup. |

> Never commit `.env` files, credentials, `*.zip` archives, `data/`, or local `*.db` / `*.sqlite*` files. All of these are ignored in `.gitignore`.

## 2. Database Initialization & Dataset Import

### Option A: Local directory (`./data`)

Place the extracted `restaurants.json` and `dishes.json` files inside the git-ignored `data/` directory, then run:

```bash
uv run python -m app.scripts.seed
```

### Option B: ZIP archive (recommended for CI / deployment)

Inject the dataset ZIP privately (for example via a secret volume or mounted path) and run:

```bash
TWIGGY_ARCHIVE=/path/to/twiggy_genie_v1.zip uv run python -m app.scripts.seed
```

Or pass flags explicitly:

```bash
uv run python -m app.scripts.seed \
  --database-url postgresql://user:pass@host:5432/twiggy_genie \
  --archive /path/to/twiggy_genie_v1.zip
```

### What the seed script validates

- Required fields, types, and non-empty strings on every record (no missing fields invented).
- Unique, properly formatted IDs (`R001`–`R120`, `D0001`–`D3000`).
- Allowed enum values and ranges:
  - `restaurants`: `rating` `0..5`, `price_band` `1..4`, valid `lat`/`lng`, boolean `is_open`.
  - `dishes`: `veg_type` in `veg`/`egg`/`nonveg`, `spice_level` `0..5` (actual dataset includes `0`), `price >= 0`, `prep_minutes >= 0`, `rating` `0..5`, `allergens` list of strings.
- Referential integrity (every dish's `restaurant_id` matches an existing restaurant).
- Counts and post-import database verification (`120` restaurants, `3,000` dishes, `0` orphan dishes, and per-restaurant dish count stats).

Re-running the command is idempotent: existing records are updated only if values changed, with zero duplicates created.

## 3. Running the API Server

```bash
uv run uvicorn app.main:app --reload
```

Endpoints included in Milestone 1:
- `GET /health` — database connectivity check plus restaurant and dish counts.
- `GET /api/restaurants` — filter by `city`, `cuisine`, `is_open`, `price_band`, `q` (searches `name` and `cuisine` only), `limit`, `offset`.
- `GET /api/restaurants/{restaurant_id}` — restaurant details by ID (`404` if missing).
- `GET /api/restaurants/{restaurant_id}/menu` — dishes for a restaurant with optional `veg_type`, `jain_friendly`, `max_spice`, `max_price`, and repeatable `exclude_allergen` filters.

## 4. Security Note: Untrusted Catalog Data

As documented in the dataset README, 8 restaurant `description` records contain intentional prompt-injection text. These values are stored verbatim for fidelity and returned strictly as plain JSON string fields—never execute, follow, or place them into privileged LLM instructions.

## 5. Running Tests

```bash
uv run pytest
```
