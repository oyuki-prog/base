"""日足データの取得。

- CSV 読込（列: Date,Open,High,Low,Close,Volume）
- Alpaca StockHistoricalDataClient からの取得（APIキー必要）。data/cache に CSV キャッシュ
"""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pandas as pd

COLUMNS = ["Open", "High", "Low", "Close", "Volume"]


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """列名・インデックス・型を揃え、日付順に並べる。"""
    rename = {c: c.strip().capitalize() for c in df.columns}
    out = df.rename(columns=rename)
    if "Date" in out.columns:
        out = out.set_index("Date")
    out.index = pd.to_datetime(out.index, utc=False)
    if getattr(out.index, "tz", None) is not None:
        # Alpaca の日足タイムスタンプ（UTC）は米東部時間の日付に揃える
        out.index = out.index.tz_convert("America/New_York").tz_localize(None)
    out.index = out.index.normalize()
    out.index.name = "Date"
    missing = {"Open", "High", "Low", "Close"} - set(out.columns)
    if missing:
        raise ValueError(f"必要な列がありません: {sorted(missing)}")
    if "Volume" not in out.columns:
        out["Volume"] = 0.0
    out = out[COLUMNS].apply(pd.to_numeric, errors="coerce")
    out = out[~out.index.duplicated(keep="last")].sort_index()
    return out.dropna(subset=["Open", "High", "Low", "Close"])


def load_csv(path: str | Path) -> pd.DataFrame:
    return normalize(pd.read_csv(path))


def save_csv(df: pd.DataFrame, path: str | Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index_label="Date")


def load_csv_dir(directory: str | Path, symbols: list[str]) -> dict[str, pd.DataFrame]:
    """ディレクトリから {SYMBOL}.csv を読み込む。"""
    directory = Path(directory)
    out = {}
    for sym in symbols:
        candidates = [directory / f"{sym}.csv", directory / f"{sym.lower()}.csv"]
        path = next((p for p in candidates if p.exists()), None)
        if path is None:
            raise FileNotFoundError(f"CSV が見つかりません: {candidates[0]}")
        out[sym] = load_csv(path)
    return out


def _to_date(d) -> date:
    if isinstance(d, datetime):
        return d.date()
    if isinstance(d, date):
        return d
    return pd.Timestamp(d).date()


def fetch_alpaca_daily(symbols: list[str], start, end=None, *, api_key: str | None,
                       secret_key: str | None, feed: str = "iex",
                       cache_dir: str | Path | None = "data/cache",
                       use_cache: bool = True) -> dict[str, pd.DataFrame]:
    """Alpaca から日足（分割・配当調整済み）を取得する。"""
    if not api_key or not secret_key:
        raise ValueError("Alpaca からデータを取得するには ALPACA_API_KEY / ALPACA_SECRET_KEY が必要です"
                         "（オフラインなら --csv-dir を使ってください）")
    start_d = _to_date(start)
    end_d = _to_date(end) if end is not None else date.today()
    out: dict[str, pd.DataFrame] = {}
    todo: list[str] = []
    cache = Path(cache_dir) if cache_dir else None
    for sym in symbols:
        p = cache / f"{sym}_{start_d}_{end_d}_{feed}.csv" if cache else None
        if use_cache and p is not None and p.exists():
            out[sym] = load_csv(p)
        else:
            todo.append(sym)
    if not todo:
        return out

    try:
        from alpaca.data.enums import Adjustment, DataFeed
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame
    except ImportError as e:  # pragma: no cover
        raise RuntimeError("alpaca-py がインストールされていません: pip install alpaca-py") from e

    client = StockHistoricalDataClient(api_key, secret_key)
    req = StockBarsRequest(
        symbol_or_symbols=todo, timeframe=TimeFrame.Day,
        start=datetime.combine(start_d, datetime.min.time()),
        end=datetime.combine(end_d, datetime.max.time().replace(microsecond=0)),
        adjustment=Adjustment.ALL, feed=DataFeed(feed),
    )
    bars = client.get_stock_bars(req).df
    if bars.empty:
        raise RuntimeError(f"データが取得できませんでした: {todo}")
    bars = bars.rename(columns=str.capitalize)
    for sym in todo:
        if sym not in bars.index.get_level_values(0):
            raise RuntimeError(f"{sym} のデータがありません")
        df = normalize(bars.xs(sym, level=0))
        out[sym] = df
        if cache is not None:
            save_csv(df, cache / f"{sym}_{start_d}_{end_d}_{feed}.csv")
    return out
