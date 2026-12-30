import gzip

from scripts.wave8 import IS, IS_TRIALS, MAX_TRIALS, ReleaseProvider, grid, load


def test_is_grid_is_predeclared_and_balanced():
    trials = list(grid())
    assert len(trials) == IS_TRIALS == 16
    assert len({tuple(row.values()) for row in trials}) == 16
    assert MAX_TRIALS - IS_TRIALS == 4
    for shorts in (True, False):
        subset = [trial for trial in trials if trial["allow_short"] is shorts]
        assert len(subset) == 8
        assert {row["trend_sma_days"] for row in subset} == {20, 50}
        assert {row["or_bars"] for row in subset} == {2, 4}
        assert {row["min_or_move_atr"] for row in subset} == {.25, .35}
        assert {row["stop_atr_mult"] for row in subset} == {.35, .50}
        assert {row["max_or_range_atr"] for row in subset} == {1.0}


def test_is_provider_stops_at_globex_boundary(tmp_path):
    path = tmp_path / "mnq_15m_2020_2026.csv.gz"
    with gzip.open(path, "wt") as stream:
        stream.write("ts,open,high,low,close,volume,symbol\n"
                     "2019-12-31 22:45:00+00:00,invalid\n"
                     "2020-01-01 23:00:00+00:00,100,101,99,100,10,MNQH0\n"
                     "2023-12-29 20:45:00+00:00,100,101,99,100,10,MNQH4\n"
                     "2023-12-31 23:00:00+00:00,invalid\n")
    raw = ReleaseProvider(path).load(*IS)
    assert list(raw.symbol) == ["MNQH0", "MNQH4"]
    bars = load(tmp_path, IS)
    assert list(bars.session.dt.strftime("%Y-%m-%d")) == ["2020-01-02", "2023-12-29"]
