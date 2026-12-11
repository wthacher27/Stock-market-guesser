"""Feature engineering and the models that predict the next S&P 500 close.

Every model predicts tomorrow's % return from today's features; the price is
today's close compounded by that return. Training on returns rather than raw
prices keeps the models from simply memorizing the price level.
"""
import hashlib
import pickle
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.base import BaseEstimator, RegressorMixin, clone
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression
from sklearn.naive_bayes import GaussianNB
from sklearn.neighbors import KNeighborsRegressor
from sklearn.neural_network import MLPRegressor
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVR
from sklearn.tree import DecisionTreeRegressor
from sklearn.utils.validation import has_fit_parameter

TEST_DAYS = 500  # ~2 years held out for the backtest and practice mode
# Training window in years; None trains on all saved history (since 2005). Across five two-year test
# periods (2016-2026), 20+ years beat 5 and 10: short windows overfit calm markets and broke in 2022.
TRAIN_YEARS = None
HALF_LIFE_YEARS = 5   # a training day's weight halves every this many years (tune.py); None weighs all equally
RETRAIN_DAYS = 7      # live models refit weekly; in between, each new close is forecast with the last fit
BASELINE = "No Change (baseline)"
ENSEMBLE = "Ensemble (average)"
# A saved backtest is reused only by this exact file and library versions; any edit here retrains it.
FINGERPRINT = hashlib.sha256(
    Path(__file__).read_bytes() + sklearn.__version__.encode() + pd.__version__.encode()).hexdigest()


class BinnedNaiveBayes(BaseEstimator, RegressorMixin):
    """Gaussian Naive Bayes is a classifier, so bucket returns into quantile bins,
    classify, and predict the probability-weighted mean return of the bins."""

    def __init__(self, n_bins=5):
        self.n_bins = n_bins

    def fit(self, X, y, sample_weight=None):
        y = np.asarray(y)
        edges = np.quantile(y, np.linspace(0, 1, self.n_bins + 1)[1:-1])
        labels = np.digitize(y, edges)
        self.bin_means_ = np.array([y[labels == k].mean() for k in range(self.n_bins)])
        self.clf_ = make_pipeline(StandardScaler(), GaussianNB()).fit(X, labels, gaussiannb__sample_weight=sample_weight)
        return self

    def predict(self, X):
        return self.clf_.predict_proba(X) @ self.bin_means_[self.clf_.classes_]


class Calibrated(BaseEstimator, RegressorMixin):
    """Pulls a model's forecasts toward the market's typical drift.

    Raw forecasts of daily returns are mostly noise. Hold back the most recent 20% of the training data, find
    the a + k * forecast that best matches it by absolute error, then refit on everything. k is how much the
    model's own forecast is trusted. Left free, every model picks k = 0 and they all become the same
    "typical drift" bot, so k never goes below min_trust and each bot keeps its own opinion. With the 0.25
    floor, most models beat No Change on the practice backtest (without it, none did).
    """

    def __init__(self, model, min_trust=0.25):
        self.model = model
        self.min_trust = min_trust

    def fit(self, X, y, sample_weight=None):
        cut = int(len(X) * 0.8)
        w = (None, None) if sample_weight is None else (sample_weight[:cut], sample_weight)
        held = _fit(clone(self.model), X.iloc[:cut], y.iloc[:cut], w[0]).predict(X.iloc[cut:])
        actual = np.asarray(y)[cut:]
        best = (np.inf, 0.0, 0.0)
        for k in np.linspace(self.min_trust, 1.5, 26):
            a = np.median(actual - k * held)
            err = np.abs(actual - a - k * held).mean()
            if err < best[0]:
                best = (err, a, k)
        _, self.offset_, self.scale_ = best
        self.model_ = _fit(clone(self.model), X, y, w[1])
        return self

    def predict(self, X):
        return self.offset_ + self.scale_ * self.model_.predict(X)


def _fit(model, X, y, weights):
    """Fit with sample weights if the model takes them. K-Nearest Neighbors doesn't, so it weighs all days equally."""
    last = model.steps[-1] if isinstance(model, Pipeline) else ("", model)
    if weights is None or not has_fit_parameter(last[1], "sample_weight"):
        return model.fit(X, y)
    return model.fit(X, y, **{f"{last[0]}__sample_weight" if last[0] else "sample_weight": weights})


def _weights(index, half_life=None):
    """Recency weights for training rows: 1 for the newest, halving every half_life years."""
    half_life = HALF_LIFE_YEARS if half_life is None else half_life
    if not half_life:
        return None
    age = (index[-1] - index).days.to_numpy() / 365.25
    return 0.5 ** (age / half_life)


_RAW_MODELS = {
    "Linear Regression": make_pipeline(StandardScaler(), LinearRegression()),
    "Decision Tree": DecisionTreeRegressor(max_depth=6, min_samples_leaf=100, random_state=0),
    "Random Forest": RandomForestRegressor(
        n_estimators=200, max_depth=6, min_samples_leaf=25, n_jobs=-1, random_state=0),
    "Gradient Boosting": HistGradientBoostingRegressor(
        max_iter=300, max_depth=2, learning_rate=0.03, early_stopping=False, random_state=0),
    "Naive Bayes": BinnedNaiveBayes(),
    "K-Nearest Neighbors": make_pipeline(StandardScaler(), KNeighborsRegressor(n_neighbors=25)),
    "Support Vector Machine": make_pipeline(StandardScaler(), SVR(C=0.1, epsilon=0.2)),
    "Neural Network": make_pipeline(StandardScaler(), MLPRegressor(
        hidden_layer_sizes=(32, 16), alpha=3.0, max_iter=500, early_stopping=True, random_state=0)),
}
MODELS = {name: Calibrated(m) for name, m in _RAW_MODELS.items()}

ABOUT = {
    "Linear Regression": "Fits a weighted sum of the features.",
    "Decision Tree": "One tree of if/else splits on the features.",
    "Random Forest": "Averages 200 trees, each trained on a random resample.",
    "Gradient Boosting": "Builds small trees one after another, each fixing the last one's errors.",
    "Naive Bayes": "Classifies tomorrow into 5 return buckets and takes the probability-weighted average.",
    "K-Nearest Neighbors": "Finds the 25 most similar past days and averages what happened next.",
    "Support Vector Machine": "Kernel regression that ignores errors inside a small margin.",
    "Neural Network": "A small two-layer perceptron (32 → 16 neurons).",
    ENSEMBLE: "Average of all the models above.",
    BASELINE: "Predicts tomorrow closes exactly where today did. The one to beat.",
}


def make_features(df: pd.DataFrame):
    """Features known at today's close, and the target: tomorrow's % return."""
    close = df["Close"]
    ret = close.pct_change() * 100
    f = pd.DataFrame(index=df.index)
    for lag in range(5):
        f[f"ret_{lag}"] = ret.shift(lag)
    for w in (5, 10, 20, 50, 200):
        f[f"vs_sma_{w}"] = (close / close.rolling(w).mean() - 1) * 100
    f["vol_10"] = ret.rolling(10).std()
    f["vol_30"] = ret.rolling(30).std()
    gain, loss = ret.clip(lower=0).rolling(14).mean(), (-ret.clip(upper=0)).rolling(14).mean()
    f["rsi_14"] = 100 * gain / (gain + loss)
    f["range"] = (df["High"] - df["Low"]) / close * 100
    volume = df["Volume"].replace(0, np.nan).ffill()
    f["rel_volume"] = np.log(volume / volume.rolling(20).mean())
    f["gap"] = (df["Open"] / close.shift() - 1) * 100  # overnight move (Yahoo's opens before 2014 are patchy)
    f["vix"] = df["VIX"]
    f["vix_chg_5"] = (df["VIX"] / df["VIX"].shift(5) - 1) * 100
    f["tnx"] = df["TNX"]
    f["tnx_chg_20"] = df["TNX"].diff(20)
    return f, ret.shift(-1)


@dataclass
class Live:
    as_of: pd.Timestamp       # date of the latest close the forecasts start from
    last_close: float
    forecasts: dict           # model -> predicted next close
    models: dict              # model -> fitted estimator, reused until RETRAIN_DAYS have passed
    trained: pd.Timestamp     # latest close when the models were fitted


@dataclass
class Backtest:
    as_of: pd.Timestamp       # latest close when it was run
    table: pd.DataFrame       # per held-out day: base, actual, target, one column per model
    metrics: list             # per model summary


def _with_extras(returns: dict) -> dict:
    """Add the ensemble and the no-change baseline to a {model: % return} dict."""
    out = dict(returns)
    out[ENSEMBLE] = np.mean(list(returns.values()), axis=0)
    out[BASELINE] = np.zeros_like(out[ENSEMBLE])
    return out


def _recent(X, y):
    """The last TRAIN_YEARS of rows, or all of them."""
    if TRAIN_YEARS is None:
        return X, y
    keep = X.index > X.index[-1] - pd.DateOffset(years=TRAIN_YEARS)
    return X[keep], y[keep]


def _dataset(df: pd.DataFrame):
    """Rows with complete features and a known next-day return, plus the latest row (tomorrow unknown)."""
    X, y = make_features(df)
    X = X.replace([np.inf, -np.inf], np.nan).dropna()
    if X.index[-1] != df.index[-1]:
        raise ValueError(f"latest close {df.index[-1].date()} has incomplete features")
    latest = X.iloc[[-1]]
    labeled = y.loc[X.index].notna()
    return X[labeled], y.loc[X.index][labeled], latest


def train_live(df: pd.DataFrame, previous: Live | None = None) -> Live:
    """Forecast the next close. Refits every model on all the data if `previous` is missing or its fit is
    RETRAIN_DAYS old; otherwise reuses its models."""
    X, y, latest = _dataset(df)
    if previous is None or (df.index[-1] - previous.trained).days >= RETRAIN_DAYS:
        print(f"Training models on closes through {df.index[-1].date()}...", flush=True)
        X, y = _recent(X, y)
        models = {name: clone(m).fit(X, y, sample_weight=_weights(X.index)) for name, m in MODELS.items()}
        trained = df.index[-1]
    else:
        models, trained = previous.models, previous.trained
    returns = _with_extras({name: m.predict(latest)[0] for name, m in models.items()})
    last_close = float(df["Close"].iloc[-1])
    return Live(df.index[-1], last_close, {m: float(last_close * (1 + r / 100)) for m, r in returns.items()},
                models, trained)


class Backtester:
    """Walk-forward backtest over the last TEST_DAYS closes, which practice mode draws from.

    Each calendar month's days are forecast by models retrained on only the data before that month, so a
    forecast is never more than a month out of date. Finished months are cached: the first run retrains
    about 25 times, and after that each new close only redoes the current month. With a `path`, the cache is
    saved there, so a restart doesn't start over.
    """

    def __init__(self, path: Path | None = None):
        self.path = path
        self._months = self._load()  # Period -> DataFrame of % return forecasts, one column per model
        self._fitted = (None, {})    # (month, its fitted models): a new close in that month only re-predicts

    def _load(self) -> dict:
        if self.path is None or not self.path.exists():
            return {}
        try:
            saved = pickle.loads(self.path.read_bytes())
            return saved["months"] if saved["fingerprint"] == FINGERPRINT else {}
        except Exception as e:
            print(f"Ignoring saved backtest {self.path} ({e})", flush=True)
            return {}

    def _save(self):
        partial = self.path.with_suffix(".tmp")
        partial.write_bytes(pickle.dumps({"fingerprint": FINGERPRINT, "months": self._months}))
        partial.replace(self.path)

    def run(self, df: pd.DataFrame) -> Backtest:
        X, y, _ = _dataset(df)
        test = X.index[-TEST_DAYS:]
        months = test.to_period("M").unique()
        changed = False
        for month in months:
            days = X.index[X.index.to_period("M") == month]
            cached = self._months.get(month)
            if cached is None or not cached.index.equals(days):
                if self._fitted[0] != month:  # training data ends before the month, so it's fixed all month
                    before = X.index < month.start_time
                    X_tr, y_tr = _recent(X[before], y[before])
                    self._fitted = (month, {name: clone(m).fit(X_tr, y_tr, sample_weight=_weights(X_tr.index))
                                            for name, m in MODELS.items()})
                self._months[month] = pd.DataFrame(
                    {name: m.predict(X.loc[days]) for name, m in self._fitted[1].items()}, index=days)
                changed = True
        for old in set(self._months) - set(months):
            del self._months[old]
            changed = True
        if changed and self.path is not None:
            self._save()

        forecast = pd.concat(self._months[m] for m in months).loc[test]
        returns = _with_extras({name: forecast[name].to_numpy() for name in forecast})
        close = df["Close"]
        base = close.loc[test]
        table = pd.DataFrame({"base": base, "actual": close.shift(-1).loc[test]})
        table["target"] = [df.index[df.index.get_loc(d) + 1] for d in test]
        for m, r in returns.items():
            table[m] = base * (1 + r / 100)
        return Backtest(df.index[-1], table, _metrics(table, returns))


def _metrics(bt: pd.DataFrame, returns: dict) -> list:
    actual_up = bt["actual"] > bt["base"]
    baseline_mae = (bt[BASELINE] - bt["actual"]).abs().mean()
    rows = []
    for m in returns:
        err = (bt[m] - bt["actual"]).abs()
        called = bt[m] != bt["base"]
        hits = ((bt[m] > bt["base"]) == actual_up)[called]
        rows.append({
            "model": m,
            "mae": round(err.mean(), 2),
            "mape": round((err / bt["actual"]).mean() * 100, 3),
            "direction": round(hits.mean() * 100, 1) if len(hits) else None,
            "vs_baseline": round((1 - err.mean() / baseline_mae) * 100, 2),
        })
    return sorted(rows, key=lambda r: r["mae"])
