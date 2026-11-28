# PostgreSQL Setup for ReEquity

This project keeps SQLite as the local/default catalog and uses PostgreSQL as an optional research database for JSON/CSV ingestion.

## Install

Recommended local Windows stack:

- PostgreSQL
- DBeaver or pgAdmin
- Python package: `psycopg[binary]`

```bash
# from the repo root
.venv/bin/python -m pip install "psycopg[binary]"
```

On Windows PowerShell:

```powershell
.\.venv\Scripts\python.exe -m pip install "psycopg[binary]"
```

## Create database, user, and schema

Cross-platform (recommended):

```bash
cd Live
python -m services.data_catalog.postgres_provision
```

Windows-only legacy helper:

```powershell
.\scripts\setup_postgres.ps1
```

The script prompts for:

- postgres admin password
- algotrader_app password

Passwords are not written to the repo.

## Set runtime environment variables

Export these (values are examples — use your own):

```bash
export ALGOTRADER_DB_BACKEND=postgres
export ALGOTRADER_DB_HOST=localhost
export ALGOTRADER_DB_PORT=5432
export ALGOTRADER_DB_NAME=algotrader
export ALGOTRADER_DB_USER=algotrader_app
export ALGOTRADER_DB_SCHEMA=algotrader
export ALGOTRADER_DB_PASSWORD=...   # or use a secrets manager
```

On Windows there is a helper that sets the same variables:

```powershell
.\scripts\set_postgres_env.ps1
```

Then start Dash from the same shell, so it inherits them:

```bash
cd Live
../.venv/bin/python app.py
```

## Verify from CLI

```bash
cd Live
python -m services.data_catalog.postgres_provision --dry-run
```

Windows-only legacy check:

```powershell
.\scripts\check_postgres.ps1
```

## Data Library UI

Open the Data Library tab and use:

- Check PostgreSQL
- Ingest JSON/CSV to PostgreSQL

The UI displays:

- connection status
- table counts
- latest ingestion run
- skipped/status summary

## Security

Do not commit real passwords. `.env`, `.env.local`, and `.env.*.local` are ignored.

## Browser setup wizard

The Data Library tab includes a local PostgreSQL setup wizard.

Use it for local development:

1. Create the database and role **from a terminal** (this needs the PostgreSQL
   superuser password, which the browser panel deliberately does not accept):

   ```bash
   cd Live
   python -m services.data_catalog.postgres_provision          # prompts for secrets
   python -m services.data_catalog.postgres_provision --dry-run  # show the plan
   ```

   For a non-interactive provisioning script, supply the secrets in the
   environment instead — never on the command line, because argv is visible to
   other users via `ps`:

   ```bash
   PGPASSWORD_SUPERUSER=... REEQUITY_APP_PASSWORD=... \
     python -m services.data_catalog.postgres_provision --no-prompt
   ```

2. Open Data Library.
3. Expand **Connection settings**.
4. Enter host, port, database, schema, app user, and app password.
5. Click **Test Typed Credentials**.
6. Click **Ingest JSON/CSV to PostgreSQL**.

The **app** password typed into the browser is used for the current Dash
callback request only. It is passed per call to the database layer and is never
written into `os.environ`, never saved to the repo or `.env`, and never stored
in a Dash `dcc.Store`.

The **superuser** password is never accepted in the browser at all. A Dash input
sends its value in a normal callback payload, where it can be captured by
browser devtools and server logs; and the previous implementation applied typed
credentials by mutating process-global `os.environ`, which is not thread-safe
while Dash serves callbacks concurrently — one request could observe another
request's credentials. Both paths are gone (bd `ReEquity-5ut.6`).

Remember that none of this is required: ReEquity is local-first and runs fully
on SQLite. PostgreSQL is an opt-in for operators who want it.
