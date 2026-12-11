"""Offline tuning: python tune.py (about 10 minutes). Changes nothing; paste what it picks into ml.py.

Every setting is scored walk-forward on the VALID_DAYS closes just before the practice backtest's TEST_DAYS, so
the backtest players see stays a fair out-of-sample check of whatever this picks. Models refit each quarter.
1. Feature groups and HALF_LIFE_YEARS, with the current hyperparameters.
2. Each model's hyperparameters, with the best of step 1.
min_trust isn't tuned: by error alone the lowest floor always wins and every bot collapses into the same one.
"""
import itertools
import warnings

import pandas as pd
from sklearn.base import clone

import market
import ml

warnings.filterwarnings("ignore")
VALID_DAYS = 500
GROUPS = {"gap": ["gap"], "vix": ["vix", "vix_chg_5"], "tnx": ["tnx", "tnx_chg_20"]}
HALF_LIVES = [0, 20, 10, 5]  # 0 = no recency weighting
GRIDS = {
    "Decision Tree": {"max_depth": [3, 4, 6], "min_samples_leaf": [50, 100, 200]},
    "Random Forest": {"max_depth": [4, 6, 8], "min_samples_leaf": [25, 50, 100]},
    "Gradient Boosting": {"max_iter": [100, 150, 300], "learning_rate": [0.01, 0.03], "max_depth": [2, 3]},
    "Naive Bayes": {"n_bins": [3, 5, 7]},
    "K-Nearest Neighbors": {"kneighborsregressor__n_neighbors": [25, 75, 150, 300]},
    "Support Vector Machine": {"svr__C": [0.1, 0.3, 1.0], "svr__epsilon": [0.1, 0.2, 0.5]},
    "Neural Network": {"mlpregressor__alpha": [0.3, 1.0, 3.0], "mlpregressor__hidden_layer_sizes": [(16,), (32, 16)]},
}


def walk_forward(raw, X, y, days, half_life) -> pd.Series:
    """% return forecasts for `days`, each quarter from a calibrated model fitted only on earlier rows."""
    out = []
    for q in days.to_period("Q").unique():
        idx = days[days.to_period("Q") == q]
        before = X.index < q.start_time
        model = ml.Calibrated(clone(raw)).fit(X[before], y[before], sample_weight=ml._weights(X.index[before], half_life))
        out.append(pd.Series(model.predict(X.loc[idx]), idx))
    return pd.concat(out)


def vs_baseline(pred, y) -> float:
    """% less error than predicting no change, like the backtest's vs_baseline."""
    return (1 - (pred - y.loc[pred.index]).abs().mean() / y.loc[pred.index].abs().mean()) * 100


def score(X, y, days, half_life, models=ml._RAW_MODELS) -> dict:
    preds = {name: walk_forward(m, X, y, days, half_life) for name, m in models.items()}
    out = {name: vs_baseline(p, y) for name, p in preds.items()}
    out[ml.ENSEMBLE] = vs_baseline(sum(preds.values()) / len(preds), y)
    return out


def main():
    df = pd.read_csv(market.SNAPSHOT, index_col=0, parse_dates=True)
    X, y, _ = ml._dataset(df)
    days = X.index[-(ml.TEST_DAYS + VALID_DAYS):-ml.TEST_DAYS]
    print(f"Validating on {days[0].date()} to {days[-1].date()}; scores are % less error than no change.\n")

    def report(label, s):
        print(f"{label:28s} ensemble {s[ml.ENSEMBLE]:+.2f}   models avg {pd.Series(s).drop(ml.ENSEMBLE).mean():+.2f}",
              flush=True)
        return s[ml.ENSEMBLE]

    new = sum(GROUPS.values(), [])
    results = {}
    for cols, hl in itertools.product(["without new", "with new"], HALF_LIVES):
        keep = X.drop(columns=new) if cols == "without new" else X
        results[(cols, hl)] = report(f"{cols}, half-life {hl or 'off'}", score(keep, y, days, hl))
    hl = max((h for c, h in results if c == "with new"), key=lambda h: results[("with new", h)])
    print(f"\nDropping one new feature group at a time (half-life {hl or 'off'}):")
    drop = []
    for group, cols in GROUPS.items():
        if report(f"without {group}", score(X.drop(columns=cols), y, days, hl)) > results[("with new", hl)]:
            drop += cols
    X = X.drop(columns=drop)
    print(f"\nKeeping half-life {hl or 'off'}, dropping {drop or 'nothing'}. Hyperparameters:")
    for name, grid in GRIDS.items():
        raw = ml._RAW_MODELS[name]
        tried = {}
        for values in itertools.product(*grid.values()):
            params = dict(zip(grid, values))
            m = clone(raw).set_params(**params)
            tried[str(params)] = vs_baseline(walk_forward(m, X, y, days, hl), y)
        best = max(tried, key=tried.get)
        current = {k: raw.get_params()[k] for k in grid}
        print(f"{name:24s} best {best} {tried[best]:+.2f}   current {current} {tried.get(str(current), float('nan')):+.2f}",
              flush=True)


if __name__ == "__main__":
    main()
