"""Fit candidates and choose alert policies using chronological development periods."""

import numpy as np
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, brier_score_loss, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from xgboost import XGBClassifier

from .features import CATEGORICAL, FEATURES, NUMERIC

SEED = 42
WINDOW_BOUNDS = [10, 20, 30]


def chronological_split(frame):
    ordered = frame.sort_values("purchased_at", kind="stable")
    days = ordered["purchased_at"].dt.normalize()
    validation_start, test_start = (days.iloc[int(len(days) * fraction)] for fraction in (0.6, 0.8))
    if not days.min() < validation_start < test_start:
        raise ValueError("The cohort needs distinct purchase dates at both split boundaries.")
    periods = (ordered[days < validation_start], ordered[(days >= validation_start) & (days < test_start)],
               ordered[days >= test_start])
    return periods, (validation_start, test_start)


def mature_labels(frame, cutoff):
    return frame[(frame["delivered_at"] < cutoff) & (frame["decision_at"] < cutoff)]


def promised_window_rule(train):
    groups = np.searchsorted(WINDOW_BOUNDS, train["promised_days"])
    rate = train["late"].mean()
    counts = np.bincount(groups, minlength=4)
    late = np.bincount(groups, weights=train["late"], minlength=4)
    rates = (late + 20 * rate) / (counts + 20)

    def predict(frame):
        return rates[np.searchsorted(WINDOW_BOUNDS, frame["promised_days"])]

    return predict


def fit_candidates(train, validation):
    columns = list(FEATURES)
    x_train, y_train = train[columns], train["late"]
    x_val, y_val = validation[columns], validation["late"]
    rate = y_train.mean()
    models = {
        "Naive": (lambda frame: np.full(len(frame), rate), "Training late rate"),
        "Promised window": (promised_window_rule(train), "Smoothed training rates in four fixed bins"),
    }
    transform = ColumnTransformer([
        ("numeric", make_pipeline(SimpleImputer(strategy="median", keep_empty_features=True), StandardScaler()),
         list(NUMERIC)),
        ("category", OneHotEncoder(handle_unknown="ignore"), list(CATEGORICAL)),
    ])
    encoded_train, encoded_val = transform.fit_transform(x_train), transform.transform(x_val)
    candidates = {
        "Logistic regression": [
            (f"C={c}", LogisticRegression(C=c, max_iter=1000, random_state=SEED)) for c in (0.1, 1)
        ],
        "XGBoost": [
            (f"depth={depth}, trees={trees}", XGBClassifier(
                max_depth=depth, n_estimators=trees, learning_rate=0.05, tree_method="hist",
                eval_metric="logloss", random_state=SEED, n_jobs=2,
            )) for depth, trees in ((3, 140), (5, 200))
        ],
    }

    def predictor(estimator):
        return lambda frame: estimator.predict_proba(transform.transform(frame[columns]))[:, 1]

    for name, options in candidates.items():
        scores = []
        for description, estimator in options:
            estimator.fit(encoded_train, y_train)
            score = average_precision_score(y_val, estimator.predict_proba(encoded_val)[:, 1])
            scores.append((score, description, estimator))
        _, description, estimator = max(scores, key=lambda result: result[0])
        models[name] = (predictor(estimator), description)
    return models


def alert_counts(y, p, threshold):
    flags = np.asarray(p) >= threshold
    late = np.asarray(y, dtype=bool)
    return int(np.sum(flags & late)), int(np.sum(flags & ~late)), int(np.sum(~flags & late))


def choose_threshold(y, p, ratio):
    """Scan tied scores together. Break cost ties with fewer outreach alerts."""
    scores = np.asarray(p)
    order = np.argsort(-scores, kind="stable")
    scores, late = scores[order], np.asarray(y, dtype=int)[order]
    ends = np.r_[np.flatnonzero(scores[:-1] != scores[1:]), len(scores) - 1]
    tp = np.r_[0, np.cumsum(late)[ends]]
    fp = np.r_[0, ends + 1] - tp
    fn = late.sum() - tp
    best = np.argmin(fp + ratio * fn)
    return float(np.r_[np.nextafter(1.0, np.inf), scores[ends]][best])


def metrics(y, p, threshold):
    tp, fp, fn = alert_counts(y, p, threshold)
    both = len(np.unique(y)) == 2
    return {
        "pr_auc": average_precision_score(y, p) if both else np.nan,
        "roc_auc": roc_auc_score(y, p) if both else np.nan,
        "precision": tp / (tp + fp) if tp + fp else 0.0,
        "recall": tp / (tp + fn) if tp + fn else np.nan,
        "brier": brier_score_loss(y, p),
    }


def intervals(y, p, threshold, draws):
    rng = np.random.default_rng(SEED)
    y, p = np.asarray(y), np.asarray(p)
    samples = []
    for _ in range(draws):
        sample = rng.integers(len(y), size=len(y))
        samples.append(metrics(y[sample], p[sample], threshold))
    return {
        f"{key}_{bound}": value
        for key in samples[0]
        for bound, value in zip(("low", "high"), np.nanpercentile([sample[key] for sample in samples], [2.5, 97.5]))
    }
