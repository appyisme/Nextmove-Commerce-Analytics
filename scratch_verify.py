import sqlite3

import pandas as pd

c = sqlite3.connect("data/nextmove.db")
week, channel = "2025-40", "amazon"

raw = pd.read_sql(f"""
    SELECT SUM(oi.quantity * oi.selling_price) AS net_revenue
    FROM orders o JOIN order_items oi ON oi.order_id = o.order_id
    WHERE o.status = 'DELIVERED' AND o.channel = '{channel}'
      AND strftime('%Y-%W', o.order_date) = '{week}'""", c)
spend = pd.read_sql(f"""
    SELECT SUM(spend) AS ad_spend FROM ad_spend
    WHERE sales_channel = '{channel}'
      AND strftime('%Y-%W', date) = '{week}'""", c)
view = pd.read_sql(f"""
    SELECT net_revenue, ad_spend, roas, contribution_margin
    FROM v_weekly_roas WHERE channel = '{channel}' AND week = '{week}'""", c)

print(raw, spend, view, sep="\n\n")
