from trader.cli import main
from trader.data import load_csv, save_csv
from tests.conftest import make_trend


def test_csv_roundtrip(tmp_path):
    df = make_trend(n=50)
    save_csv(df, tmp_path / "AAA.csv")
    back = load_csv(tmp_path / "AAA.csv")
    assert list(back.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert back.index.equals(df.index)


def test_backtest_from_csv(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    save_csv(make_trend(n=900, seed=1), tmp_path / "AAA.csv")
    save_csv(make_trend(n=900, seed=2), tmp_path / "BBB.csv")
    rc = main(["backtest", "--symbols", "AAA", "BBB", "--start", "2016-01-01", "--csv-dir", str(tmp_path),
               "--strategy", "rsi", "--split", "2017-01-02", "--walk-forward", "2"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "シャープレシオ" in out and "Buy&Hold" in out and "out-of-sample" in out and "fold2" in out


def test_live_requires_both_flags(monkeypatch, capsys):
    monkeypatch.setenv("ALPACA_PAPER", "true")
    assert main(["run", "--live", "--dry-run"]) == 2
    assert "ALPACA_PAPER=false" in capsys.readouterr().err
    monkeypatch.setenv("ALPACA_PAPER", "false")
    assert main(["run", "--dry-run"]) == 2


def test_missing_csv_is_error(tmp_path, capsys):
    assert main(["backtest", "--symbols", "ZZZ", "--csv-dir", str(tmp_path)]) == 2
