"""Run the fixed experiment and write aggregate-only results."""

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from .evaluation import (
    alert_counts,
    choose_threshold,
    chronological_split,
    fit_candidates,
    intervals,
    mature_labels,
    metrics,
)
from .features import cohort, feature_frame, source


def review_proxy(raw, train, cutoff):
    reviews = source(raw, "order_reviews",
                     ["order_id", "review_id", "review_score", "review_answer_timestamp"],
                     parse_dates=["review_answer_timestamp"])
    reviews = reviews.drop_duplicates(["order_id", "review_id"], keep=False).merge(
        train[["late", "delivered_at"]], left_on="order_id", right_index=True
    )
    answered = reviews[(reviews["review_answer_timestamp"] >= reviews["delivered_at"])
                       & (reviews["review_answer_timestamp"] < cutoff) & reviews["review_score"].between(1, 5)]
    scores = answered.groupby(["late", "order_id"])["review_score"].mean().groupby(level=0).agg(["mean", "size"])
    on_time, late = scores["mean"].reindex([0, 1])
    counts = scores["size"].reindex([0, 1], fill_value=0)
    return {"review_on_time": on_time, "review_late": late, "review_on_time_n": int(counts.iloc[0]),
                "review_late_n": int(counts.iloc[1]), "review_gap": on_time - late}


def calibration(y, p):
    bins = np.minimum((10 * p).astype(int), 9)
    return (pd.DataFrame({"bin": bins, "prediction": p, "actual": y})
            .groupby("bin").agg(orders=("actual", "size"), mean_prediction=("prediction", "mean"),
                                observed_rate=("actual", "mean")).reset_index().to_dict("records"))


def experiment(args):
    source_orders = cohort(args.db)
    eligible = source_orders.dropna(subset=["late"]).set_index("order_id")
    print(f"Cohort: {len(eligible):,} eligible, {int(eligible.late.sum()):,} late "
          f"({eligible.late.mean():.2%}), {source_orders.late.isna().sum():,} excluded.", flush=True)
    predictors = feature_frame(args.db, args.raw, eligible.reset_index())
    frame = eligible.drop(columns="customer_state").join(predictors)
    invalid_decision = frame.decision_at >= frame.delivered_at
    frame = frame.loc[~invalid_decision]
    (train_all, validation_all, test), (validation_start, test_start) = chronological_split(frame)
    train, validation = mature_labels(train_all, validation_start), mature_labels(validation_all, test_start)
    proxy = review_proxy(args.raw, train, validation_start)
    if args.miss_cost is None and not proxy["review_gap"] > 0:
        raise ValueError("No positive training review gap. Supply --miss-cost for an illustrative scenario.")
    miss = args.miss_cost if args.miss_cost is not None else args.star_value * proxy["review_gap"]
    ratio = miss / args.contact_cost
    rows = [{"section": "balance", "orders": len(eligible), "late": int(eligible.late.sum()),
                 "modelling_orders": len(frame), "modelling_late": int(frame.late.sum()),
                 "invalid_decision": int(invalid_decision.sum()),
                 "excluded": int(source_orders.late.isna().sum()),
                 "distance_orders": int(frame.distance_km.notna().sum())},
            dict(section="cost", ratio=ratio, missed_cost=miss, contact_cost=args.contact_cost,
                 star_value=args.star_value, cost_source="configured" if args.miss_cost is not None else "reviews",
                 draws=args.draws, **proxy)]
    for name, period, used in zip(("Train", "Validation", "Test"), (train_all, validation_all, test),
                                  (train, validation, test)):
        rows.append({"section": "split", "group": name, "start": period.purchased_at.min().date().isoformat(),
                         "end": period.purchased_at.max().date().isoformat(), "orders": len(period),
                         "used": len(used), "late": int(used.late.sum())})
    candidates = fit_candidates(train, validation)
    policies = {}
    for name, (predict, description) in candidates.items():
        p = predict(validation)
        cutoff = choose_threshold(validation.late, p, ratio)
        stats = metrics(validation.late, p, cutoff)
        policies[name] = (predict, p, cutoff, stats["pr_auc"])
        rows.append(dict(section="validation", model=name, setting=description, threshold=cutoff, **stats))
    selected = max(policies, key=lambda name: policies[name][3])
    _, val_score, _, _ = policies[selected]
    for scenario in sorted({1, 2, 5, 10, 20, ratio}):
        cutoff = choose_threshold(validation.late, val_score, scenario)
        tp, fp, fn = alert_counts(validation.late, val_score, cutoff)
        rows.append({"section": "tradeoff", "model": selected, "ratio": scenario, "threshold": cutoff,
                         "tp": tp, "fp": fp, "fn": fn, "illustrative_cost": args.contact_cost * (fp + scenario * fn)})

    # The locked policies touch the holdout only here. Subsequent views reuse these scores.
    print(f"Policies locked. Scoring the final period once. Selected model: {selected}.", flush=True)
    y = test.late.to_numpy()
    for name, (predict, _, cutoff, _) in policies.items():
        p = predict(test)
        tp, fp, fn = alert_counts(y, p, cutoff)
        rows.append(dict(section="test", model=name, selected=name == selected, orders=len(test),
                         late=int(y.sum()), threshold=cutoff, tp=tp, fp=fp, fn=fn,
                         **metrics(y, p, cutoff), **intervals(y, p, cutoff, args.draws)))
        rows.extend(dict(section="calibration", model=name, **record) for record in calibration(y, p))
        if name == selected:
            groups = {"state": test.customer_state, "month": test.purchased_at.dt.strftime("%Y-%m")}
            for section, groups_for_section in groups.items():
                for group in sorted(groups_for_section.unique()):
                    mask = groups_for_section.eq(group).to_numpy()
                    rows.append(dict(section=section, model=name, group=group, orders=int(mask.sum()),
                                     late=int(y[mask].sum()), **metrics(y[mask], p[mask], cutoff)))
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("data/olist.db"))
    parser.add_argument("--raw", type=Path, default=Path("data/raw/olist"))
    parser.add_argument("--output", type=Path, default=Path("data/late_delivery_results.csv"))
    parser.add_argument("--contact-cost", type=float, default=5)
    parser.add_argument("--star-value", type=float, default=20)
    parser.add_argument("--miss-cost", type=float)
    parser.add_argument("--draws", type=int, default=300)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Results already exist. Use a new output path for a separate experiment.")
    costs = [args.contact_cost, args.star_value, *([] if args.miss_cost is None else [args.miss_cost])]
    if any(not np.isfinite(cost) or cost <= 0 for cost in costs) or args.draws < 1:
        parser.error("Costs must be finite and positive, with at least one bootstrap draw.")
    results = experiment(args)
    with args.output.open("x", encoding="utf-8", newline="") as output:
        results.to_csv(output, index=False)
    print(f"Aggregate results written to {args.output}")


if __name__ == "__main__":
    main()
