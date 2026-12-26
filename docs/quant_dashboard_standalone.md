# DEPRECATED: Standalone Quant Research Dashboard

v24.8.0 adds a separate local dashboard for typed quant research results.

It deliberately does not modify the working main Dash app or Data Library tab.

## SQLite

```powershell
cd "<repo-root>\Live"

$PY = "<venv>\Scripts\python.exe"

& $PY -m services.quant_dashboard.app `
  --repo-root "<repo-root>" `
  --backend sqlite `
  --port 8061
```

Open:

```text
http://127.0.0.1:8061
```

Research/simulation only.
