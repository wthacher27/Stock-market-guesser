import pandas as pd

import market
import ml


def test_new_close_in_same_month_reuses_fitted_models():
    df = pd.read_csv(market.SNAPSHOT, index_col=0, parse_dates=True)
    while df.index[-1].month != df.index[-2].month:  # end on a month with at least two closes
        df = df.iloc[:-1]
    bt = ml.Backtester()
    bt.run(df.iloc[:-1])
    fitted = bt._fitted[1]
    reused = bt.run(df)
    assert bt._fitted[1] is fitted  # no refit
    fresh = ml.Backtester().run(df)
    pd.testing.assert_frame_equal(reused.table, fresh.table)


def test_live_models_refit_weekly():
    df = pd.read_csv(market.SNAPSHOT, index_col=0, parse_dates=True)
    first = ml.train_live(df.iloc[:-10])
    later = ml.train_live(df.iloc[:-9], first)
    assert later.models is first.models and later.forecasts != first.forecasts  # same fit, new close
    week_on = df.index[df.index >= first.trained + pd.Timedelta(days=ml.RETRAIN_DAYS)][0]
    assert ml.train_live(df.loc[:week_on], later).models is not first.models
