# Nextmove-Commerce-Analytics
E-commerce growth analytics: KPIs, forecasts, anomaly alerts and budget recommendations." Add topics like analytics, ecommerce, forecasting, fastapi, streamlit, sql and python.

## Generate the synthetic dataset

Run `python -m data.generate --seed 42` from the repository root. The generator replaces
`data/nextmove.db` and `data/anomalies_truth.csv` with a reproducible January to December
2025 dataset for the website, Amazon and Flipkart. The CSV records each injected
anomaly's date, channel, metric, label, baseline and observed value.

## Data
All data is synthetic. Regenerate the database with:
python -m data.generate --seed 42
See docs/data-notes.md for the assumptions behind it.
