# Care advocate demo

Two processes run Eleanor Martinez's wheelchair case. The API holds the graph and parses each transcript. The mock process writes the transcript and sends it over a WebSocket, one line at a time, then one final frame.

## Run

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn mock.app:app --host 0.0.0.0 --port 8001
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Open http://127.0.0.1:8000 and start a scenario.

`happy` finds a supplier and a signed K0001 order. The other scenarios are `supplier_silent`, `wrong_code`, `order_lost`, `patient_quiet`, and `suppliers_exhausted`.

Waits that stand for the next business day last half a second, and the log says so. Each mock call is a few lines so it comes back quickly. If Eleanor does not answer the call panel, `patient_quiet` times out in about 3 seconds and the other scenarios time out in about 8. Silence does not cancel the wheelchair.

## What is stored

The running graph is in memory. Snapshots and events are mirrored into schema `dme` on the configured Postgres database. That schema is created on startup. Tables outside `dme` are not modified.

Copy `.env.example` if you are pointing the process at a different model or database. Do not commit `.env`.
