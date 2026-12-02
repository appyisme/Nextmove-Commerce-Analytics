# AGENTS.md: NextMove Commerce

## What this project is
NextMove Commerce is an e-commerce growth analytics platform for D2C and marketplace sellers. It unifies ad, traffic and order data, computes profit-aware KPIs, forecasts sales, flags anomalies, recommends budget shifts, and answers questions through a copilot grounded in verified metrics.

Tagline: *Turn ad, traffic and order data into your next best move.*

## Tech stack
- Python 3.11+, pandas, statsmodels, Prophet, XGBoost
- SQLite (single source of truth), with schema and KPI views in `sql/schema.sql`
- FastAPI for the API, Streamlit for the dashboard
- OpenAI API for the copilot (tool calling only)
- pytest for tests, ruff for linting

## Repository layout
```
nextmove-commerce/
├── AGENTS.md
├── README.md
├── data/            # synthetic generator and seed data
├── sql/             # schema.sql: tables and KPI views
├── nextmove/
│   ├── connectors/  # one adapter per source, all map to the unified schema
│   ├── kpis/        # ROAS, CAC, AOV, margin, return and RTO rates
│   ├── forecast/    # Prophet and XGBoost, with backtests
│   ├── anomalies/   # seasonal decomposition plus residual z-scores
│   ├── budget/      # diminishing-returns budget planner
│   ├── copilot/     # tool-calling layer over metric functions
│   └── api/         # FastAPI app
├── app/             # Streamlit dashboard
├── tests/
└── docs/            # architecture diagram, case study
```

## Commands
- Install: `pip install -r requirements.txt`
- Generate data: `python -m data.generate --seed 42`
- Run tests: `pytest -q`
- Lint: `ruff check .`
- API: `uvicorn nextmove.api.main:app --reload`
- Dashboard: `streamlit run app/main.py`

## Rules
1. **Synthetic data only.** Never add real customer, seller or company data to the repo, tests or examples.
2. **No secrets in code.** API keys come from environment variables. Keep `.env` in `.gitignore` and provide `.env.example`.
3. **SQL is the source of truth for KPIs.** Define metrics once, in `sql/schema.sql` views or in `nextmove/kpis/`. Never duplicate metric logic in the dashboard or the copilot.
4. **The copilot never invents numbers.** It may only state figures returned by metric functions, and every answer must show which function and parameters produced them. If the data cannot answer a question, it says so.
5. **Connectors map to the unified schema.** A new source means a new adapter in `connectors/` with a fixture CSV and tests. Do not change the core tables for one platform.
6. **Test everything you add.** Each KPI, connector and model needs at least one pytest test with a small hand-checked example.
7. **Evaluate models honestly.** Forecasts are backtested against a naive baseline (last-week and seasonal-naive) and report MAPE. Anomaly detection reports precision and recall against the injected anomalies. Record results in `docs/results.md`.
8. **Small, reviewable changes.** One module or feature per task, with a clear commit message. Plan first, then implement, then run tests.
9. **Keep it simple.** Prefer clear code over clever code. Add comments only where the reasoning is not obvious.
10. **British English** in documentation and user-facing text (optimisation, modelling, behaviour).

## Domain notes (Indian e-commerce)
- Order statuses: DELIVERED, CANCELLED, RTO (return to origin), RETURNED.
- COD versus prepaid matters: RTO rates are usually much higher for COD.
- Revenue and COGS count delivered orders only. Fees apply to all orders, including RTO and returns.
- Money is in INR (₹). Store amounts as numbers and format only at display time.

## Definition of done for any task
- Tests pass (`pytest -q`) and lint is clean.
- New behaviour is covered by at least one test.
- README or docs updated if usage changed.
- No real data, secrets or large generated files committed.
