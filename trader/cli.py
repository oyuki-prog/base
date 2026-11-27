"""コマンドラインインターフェース。

  trader backtest --symbols SPY QQQ --start 2015-01-01 [--end] [--strategy trend|rsi] [--csv-dir DIR] [--cash 10000]
  trader run [--dry-run] [--live] [--force]
  trader status [--live]
  trader reset-halt
"""
from __future__ import annotations

import argparse
import math
import sys
from datetime import date, timedelta

import pandas as pd

from trader.config import Config

PCT_KEYS = {"total_return", "cagr", "ann_vol", "max_drawdown", "win_rate", "exposure"}
METRIC_LABELS = [
    ("start", "開始日"), ("end", "終了日"), ("final_equity", "最終評価額"),
    ("total_return", "総リターン"), ("cagr", "CAGR(年率)"), ("ann_vol", "年率ボラティリティ"),
    ("sharpe", "シャープレシオ"), ("max_drawdown", "最大ドローダウン"), ("num_trades", "取引回数"),
    ("win_rate", "勝率"), ("avg_pnl", "平均損益/取引"), ("exposure", "平均エクスポージャ"),
]


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover
        return
    load_dotenv()


def _fmt(key: str, v) -> str:
    if v is None:
        return "-"
    if isinstance(v, pd.Timestamp):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float) and math.isnan(v):
        return "-"
    if key in PCT_KEYS:
        return f"{v:.2%}"
    if key == "sharpe":
        return f"{v:.2f}"
    if key in ("final_equity", "avg_pnl"):
        return f"${v:,.2f}"
    return str(v)


def format_metrics_table(columns: dict[str, dict]) -> str:
    """{列名: metrics} を表形式の文字列にする。"""
    names = list(columns)
    rows = [["指標", *names]]
    for key, label in METRIC_LABELS:
        rows.append([label, *[_fmt(key, columns[n].get(key)) for n in names]])
    if "Buy&Hold" in columns:
        rows[[k for k, _ in METRIC_LABELS].index("num_trades") + 1][names.index("Buy&Hold") + 1] = "-"

    def width(s: str) -> int:  # 全角は幅2として揃える
        return sum(2 if ord(ch) > 0x2E80 else 1 for ch in s)

    widths = [max(width(r[i]) for r in rows) for i in range(len(rows[0]))]
    lines = []
    for j, r in enumerate(rows):
        cells = []
        for i, c in enumerate(r):
            pad = " " * (widths[i] - width(c))
            cells.append(c + pad if i == 0 else pad + c)
        lines.append("  ".join(cells))
        if j == 0:
            lines.append("  ".join("-" * w for w in widths))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
def _load_backtest_data(args, cfg: Config) -> dict[str, pd.DataFrame]:
    from trader.data import fetch_alpaca_daily, load_csv_dir

    if args.csv_dir:
        return load_csv_dir(args.csv_dir, args.symbols)
    # 200日SMA のウォームアップ分だけ前から取得
    warm_start = (pd.Timestamp(args.start) - timedelta(days=400)).date()
    return fetch_alpaca_daily(args.symbols, warm_start, args.end, api_key=cfg.api_key,
                              secret_key=cfg.secret_key, feed=cfg.data_feed,
                              cache_dir=cfg.cache_dir, use_cache=not args.no_cache)


DEFAULT_GRIDS = {
    "trend": [{"short": s, "long": l} for s, l in [(10, 50), (20, 100), (50, 200)]],
    "rsi": [{"entry": e, "max_hold": h} for e in (5, 10, 15) for h in (3, 5, 10)],
}


def cmd_backtest(args, cfg: Config) -> int:
    from trader.backtest import buy_and_hold, run_backtest, split_backtest, walk_forward
    from trader.strategy import STRATEGIES, get_strategy

    args.symbols = [s.upper() for s in (args.symbols or cfg.symbols)]
    strategy = get_strategy(args.strategy or cfg.strategy)
    data = _load_backtest_data(args, cfg)
    start = pd.Timestamp(args.start) if args.start else None
    end = pd.Timestamp(args.end) if args.end else None
    for sym, df in data.items():
        warm = int((df.index < start).sum()) if start is not None else 0
        print(f"{sym}: {len(df)} 本 ({df.index[0]:%Y-%m-%d} 〜 {df.index[-1]:%Y-%m-%d}), "
              f"開始日前のウォームアップ {warm} 本")
        if start is not None and warm < 200:
            print(f"  注意: ウォームアップが200本未満のため、序盤は指標が未確定でノーポジになります")
    kw = dict(cash=args.cash, risk=cfg.risk, costs=cfg.costs)

    print(f"\n戦略: {strategy!r} / 銘柄: {', '.join(args.symbols)} / 初期資金 ${args.cash:,.0f} / "
          f"スリッページ {cfg.costs.slippage_bps}bps / 手数料 ${cfg.costs.commission_per_order}/注文")
    res = run_backtest(data, strategy, start=start, end=end, **kw)
    bh = buy_and_hold(data, cash=args.cash, costs=cfg.costs, start=start, end=end)
    print()
    print(format_metrics_table({"戦略": res.metrics, "Buy&Hold": bh.metrics}))
    if res.halted:
        print(f"\n※ {res.halt_date:%Y-%m-%d} に最大ドローダウン上限に達し全停止しました。")

    if args.trades and res.trades:
        print("\n取引一覧:")
        for t in res.trades:
            print(f"  {t['symbol']:<6} {t['entry_date']:%Y-%m-%d} → {t['exit_date']:%Y-%m-%d} "
                  f"{t['qty']:>5}株 {t['entry_price']:>9.2f} → {t['exit_price']:>9.2f} "
                  f"損益 {t['pnl']:>+10.2f} ({t['return']:+.2%}) [{t['reason']}]")

    if args.split:
        out = split_backtest(data, strategy, args.split, start=start, end=end, **kw)
        print(f"\n期間分割（{args.split} で in-sample / out-of-sample に分割）:")
        print(format_metrics_table({"in-sample": out["in_sample"].metrics,
                                    "out-of-sample": out["out_of_sample"].metrics}))

    if args.walk_forward:
        name = args.strategy or cfg.strategy
        folds = walk_forward(data, STRATEGIES[name], DEFAULT_GRIDS[name], n_splits=args.walk_forward,
                             start=start, end=end, **kw)
        print(f"\nウォークフォワード（{args.walk_forward} 分割、学習区間でシャープ最大のパラメータを次区間で検証）:")
        for f in folds:
            m, tm = f["test"].metrics, f["train"].metrics
            print(f"  fold{f['fold']}: 学習 {f['train_start']:%Y-%m-%d}〜{f['train_end']:%Y-%m-%d} "
                  f"(Sharpe {tm['sharpe']:.2f}) → 検証 {f['test_start']:%Y-%m-%d}〜{f['test_end']:%Y-%m-%d} "
                  f"params={f['params']} リターン {m['total_return']:+.2%} Sharpe {m['sharpe']:.2f} "
                  f"最大DD {m['max_drawdown']:.2%}")
    print("\n※ 過去の成績は将来の成果を保証しません。コスト・過剰最適化・生存者バイアスに注意してください。")
    return 0


def _make_broker(cfg: Config, live_flag: bool):
    from trader.broker import AlpacaBroker
    from trader.live import resolve_trading_mode

    paper = resolve_trading_mode(cfg.paper, live_flag)
    if not paper:
        print("=" * 60)
        print("!!! 実弾モード（LIVE）です。実際のお金で発注されます !!!")
        print("=" * 60)
    else:
        print("モード: ペーパートレード")
    return AlpacaBroker(cfg.api_key, cfg.secret_key, paper=paper)


def cmd_run(args, cfg: Config) -> int:
    from trader.data import fetch_alpaca_daily
    from trader.live import run_once

    broker = _make_broker(cfg, args.live)
    start = date.today() - timedelta(days=cfg.lookback_days)

    def fetch(symbols):
        return fetch_alpaca_daily(symbols, start, None, api_key=cfg.api_key, secret_key=cfg.secret_key,
                                  feed=cfg.data_feed, cache_dir=None, use_cache=False)

    res = run_once(cfg, broker, fetch, dry_run=args.dry_run, force=args.force, echo=print)
    print(f"結果: {res.status} / 予定 {len(res.planned)} 件 / 発注 {len(res.submitted)} 件"
          f"{' / エラー ' + str(len(res.errors)) + ' 件' if res.errors else ''}")
    return 1 if res.errors else 0


def cmd_status(args, cfg: Config) -> int:
    from trader.live import STATE_FILE, load_state

    broker = _make_broker(cfg, args.live)
    a = broker.get_account()
    print(f"評価額: ${a.equity:,.2f}  現金: ${a.cash:,.2f}  買付余力: ${a.buying_power:,.2f}")
    if a.last_equity:
        print(f"前日比: {a.equity / a.last_equity - 1:+.2%}")
    print(f"市場: {'オープン' if broker.is_market_open() else 'クローズ'}")
    positions = broker.get_positions()
    if positions:
        print("\nポジション:")
        for p in positions:
            print(f"  {p.symbol:<6} {p.qty:>6}株 取得 {p.avg_entry_price:>9.2f} 現在 {p.current_price:>9.2f} "
                  f"評価 ${p.market_value:>11,.2f} 含み損益 {p.unrealized_pl:>+10.2f}")
    else:
        print("\nポジションなし")
    st = load_state(cfg.state_dir)
    risk = st.get("risk") or {}
    print(f"\nリスク状態 ({cfg.state_dir / STATE_FILE}): 全停止={'はい' if risk.get('halted') else 'いいえ'}"
          f"  ピーク評価額={risk.get('peak_equity')}  ストップ={st.get('stops')}")
    return 0


def cmd_reset_halt(args, cfg: Config) -> int:
    from trader.live import load_state, save_state
    from trader.risk import RiskManager, RiskState

    st = load_state(cfg.state_dir)
    rm = RiskManager(cfg.risk, RiskState.from_dict(st.get("risk")))
    if not rm.halted:
        print("全停止状態ではありません。")
        return 0
    rm.reset_halt()
    st["risk"] = rm.state.to_dict()
    save_state(cfg.state_dir, st)
    print("全停止を解除しました（ピーク評価額を現在値にリセット）。原因を確認してから再開してください。")
    return 0


# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="trader", description="米国株 日足自動売買システム")
    sub = p.add_subparsers(dest="command", required=True)

    b = sub.add_parser("backtest", help="バックテストを実行")
    b.add_argument("--symbols", nargs="+", help="銘柄（省略時は TRADER_SYMBOLS）")
    b.add_argument("--start", default="2015-01-01", help="売買開始日 (YYYY-MM-DD)")
    b.add_argument("--end", default=None, help="終了日 (YYYY-MM-DD)")
    b.add_argument("--strategy", choices=["trend", "rsi"], default=None, help="戦略（省略時は TRADER_STRATEGY）")
    b.add_argument("--csv-dir", default=None, help="CSV ディレクトリ（{SYMBOL}.csv）。指定時は API を使わない")
    b.add_argument("--cash", type=float, default=10_000.0, help="初期資金 (USD)")
    b.add_argument("--split", default=None, help="この日付で in-sample / out-of-sample に分割して表示")
    b.add_argument("--walk-forward", type=int, default=0, metavar="N", help="N 分割のウォークフォワード分析")
    b.add_argument("--trades", action="store_true", help="取引一覧を表示")
    b.add_argument("--no-cache", action="store_true", help="データキャッシュを使わない")
    b.set_defaults(func=cmd_backtest)

    r = sub.add_parser("run", help="1回分の売買を実行（cron で1日1回）")
    r.add_argument("--dry-run", action="store_true", help="発注せず予定のみ表示")
    r.add_argument("--live", action="store_true", help="実弾取引（ALPACA_PAPER=false も必要）")
    r.add_argument("--force", action="store_true", help="市場オープン中でも実行する")
    r.set_defaults(func=cmd_run)

    s = sub.add_parser("status", help="口座・ポジションを表示")
    s.add_argument("--live", action="store_true", help="実弾口座を表示（ALPACA_PAPER=false も必要）")
    s.set_defaults(func=cmd_status)

    h = sub.add_parser("reset-halt", help="最大ドローダウンによる全停止を手動解除")
    h.set_defaults(func=cmd_reset_halt)
    return p


def main(argv: list[str] | None = None) -> int:
    _load_dotenv()
    args = build_parser().parse_args(argv)
    try:
        cfg = Config.from_env()
        return args.func(args, cfg)
    except (ValueError, RuntimeError, FileNotFoundError) as e:
        print(f"エラー: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # noqa: BLE001  通信エラー等（APIキーはメッセージに含まれない）
        print(f"エラー（{type(e).__name__}）: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
