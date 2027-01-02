"""コマンドラインの入口。

    python -m kabutrainer                   画面を開く
    python -m kabutrainer update            銘柄一覧と株価を最新にする
    python -m kabutrainer update --limit 20 最初の20銘柄だけ試す
    python -m kabutrainer update --mode large --fx    大型株100銘柄と為替だけ
    python -m kabutrainer update --mode sector --values 化学,機械
    python -m kabutrainer update --symbols 7203.T,USDJPY=X
    python -m kabutrainer update --symbols 7203.T --hourly    日足と、1時間足（約3年分）
    python -m kabutrainer stats             「分析」の手法の過去の成績を集計する
    python -m kabutrainer status            保存済みデータの状況を表示する
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import paths
from .data import universe
from .data.fetch import YahooDownloader, update_prices
from .data.store import PriceStore, int_to_date


def _print(msg: str) -> None:
    print(msg, flush=True)


def _counter(args: argparse.Namespace):
    """画面から動かしているときだけ、進み具合を読み取りやすい形で知らせる。"""
    return (lambda done, total: _print(f"PROGRESS {done} {total}")) if args.machine else (lambda d, t: None)


def cmd_update(args: argparse.Namespace) -> int:
    db = Path(args.db) if args.db else paths.prices_db_path()
    _print(f"保存先: {db}")
    with PriceStore(db) as store:
        if not args.skip_list:
            xls = None
            try:
                _print("JPXの銘柄一覧を取得しています…")
                xls = universe.download_jpx_list(paths.data_dir())
            except Exception as e:  # 取れなくても前回の一覧で続ける
                _print(f"銘柄一覧を取得できませんでした: {e}")
                xls = universe.cached_jpx_list(paths.data_dir())
                if xls is None:
                    _print("前回の一覧もないため、為替だけで続けます。")
            if xls is not None:
                try:
                    stocks = universe.load_jpx_list(xls)
                except Exception as e:
                    _print(f"銘柄一覧を読み取れませんでした: {e}")
                    stocks = []
                if stocks:
                    added, removed = store.sync_symbols(stocks, "stock")
                    _print(f"株: {len(stocks)}銘柄（新規 {added}、一覧から外れた {removed}）")
            store.sync_symbols(universe.fx_symbols(), "fx")

        if args.list_only:
            return 0 if any(s.kind == "stock" for s in store.symbols()) else 1
        everything = store.symbols()
        targets = [s.symbol for s in everything]
        if args.mode:
            values = [v.strip() for v in args.values.split(",") if v.strip()]
            targets = universe.select(everything, store.stored(), args.mode, values, args.fx)
            if not targets:
                _print("選び方に合う銘柄がありません。銘柄一覧を取得できているか確認してください。")
                return 2
        if args.symbols:
            wanted = [s.strip() for s in args.symbols.split(",") if s.strip()]
            unknown = [s for s in wanted if s not in targets]
            if unknown:
                _print(f"一覧にない銘柄です: {', '.join(unknown)}")
                return 2
            targets = wanted
        if args.limit:
            targets = targets[: args.limit]

        _print(f"{len(targets)}銘柄の株価を更新します。")
        downloader, counter = YahooDownloader(), _counter(args)
        jobs = len(targets) * (1 if args.hourly_only or not args.hourly else 2)
        hourly = list(targets) if args.hourly or args.hourly_only else []
        before = 0
        if not args.hourly_only:
            r = update_prices(store, targets, downloader, progress=_print, counted=lambda d, _t: counter(d, jobs))
            _report(r, "日足")
            if r.aborted:
                return 1
            # 株式分割で日足が変わった銘柄は、1時間足も合わせ直さないと、値段が食い違う
            have = store.stored_hours() if r.adjusted else set()
            hourly += [s for s in r.adjusted if s in have and s not in hourly]
            before = len(targets)
        if hourly:
            _print(f"{len(hourly)}銘柄の1時間足を更新します。")
            total = before + len(hourly)
            r = update_prices(store, hourly, downloader, progress=_print, hourly=True,
                              counted=lambda d, _t: counter(before + d, total))
            _report(r, "1時間足")
        return 1 if r.aborted else 0


def _report(r, name: str) -> None:
    _print("")
    _print(f"新規 {r.new}、差分更新 {r.updated}、取り直し {r.refetched}、"
           f"データなし {r.nodata}、エラー {r.errors}（{r.bars_written:,}本の{name}を書き込み）")
    for m in r.messages[-10:]:
        _print(m)


def cmd_stats(args: argparse.Namespace) -> int:
    from . import pattern_stats as ps

    db = Path(args.db) if args.db else paths.prices_db_path()
    out = Path(args.out) if args.out else db.parent / ps.FILE_NAME
    try:
        data = ps.build(db, _print, args.per_symbol, args.limit, counted=_counter(args))
    except ValueError as e:
        _print(str(e))
        return 1
    ps.save(data, out)
    _print(f"{data['samples']:,}か所から{len(data['patterns'])}種類の成績を集計しました。")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    db = Path(args.db) if args.db else paths.prices_db_path()
    if not db.exists():
        _print(f"まだデータがありません（{db}）")
        return 0
    with PriceStore(db) as store:
        s = store.summary()
    latest = int_to_date(s["latest"]).isoformat() if s["latest"] else "-"
    size_mb = db.stat().st_size / 1024 / 1024
    _print(f"保存先: {db}（{size_mb:,.0f}MB）")
    _print(f"銘柄 {s['symbols']}（データあり {s['with_data']}）、日足 {s['bars']:,}本、1時間足 {s['hours']:,}本、最新 {latest}")
    _print(f"データなし {s['nodata']}、エラー {s['errors']}")
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    from .ui.main_window import run  # 画面を使わないときは Qt を読み込まない

    return run(Path(args.db) if args.db else paths.prices_db_path())


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="kabutrainer", description="CAST（株取引の練習アプリ）")
    p.add_argument("--db", help="株価データベースの場所（省略時はユーザーのデータフォルダ）")
    sub = p.add_subparsers(dest="command")

    u = sub.add_parser("update", help="銘柄一覧と株価を最新にする")
    u.add_argument("--limit", type=int, help="先頭からこの数の銘柄だけ更新する（お試し用）")
    u.add_argument("--symbols", help="更新する銘柄をカンマ区切りで指定（例: 7203.T,USDJPY=X）")
    u.add_argument("--skip-list", action="store_true", help="銘柄一覧の取得を省く")
    u.add_argument("--mode", choices=[universe.LARGE, universe.SECTOR, universe.MARKET,
                                      universe.STORED, universe.ALL], help="更新する銘柄の選び方")
    u.add_argument("--values", default="", help="業種か市場の名前をカンマ区切りで（--mode sector / market）")
    u.add_argument("--fx", action="store_true", help="--mode で選んだ銘柄に為替も足す")
    u.add_argument("--hourly", action="store_true", help="1時間足（約3年分）も取得する")
    u.add_argument("--hourly-only", action="store_true", help="1時間足だけを取得する")
    u.add_argument("--list-only", action="store_true", help="銘柄一覧だけを取得する")
    u.set_defaults(func=cmd_update)

    t = sub.add_parser("stats", help="「分析」の手法の過去の成績を集計する")
    t.add_argument("--per-symbol", type=int, default=40, help="1銘柄から選ぶ範囲の数")
    t.add_argument("--limit", type=int, help="先頭からこの数の銘柄だけ使う（お試し用）")
    t.add_argument("--out", help="保存先（省略時は株価データと同じフォルダ）")
    t.set_defaults(func=cmd_stats)

    for q in (u, t):
        q.add_argument("--machine", action="store_true", help=argparse.SUPPRESS)

    st = sub.add_parser("status", help="保存済みデータの状況を表示する")
    st.set_defaults(func=cmd_status)

    argv = sys.argv[1:] if argv is None else argv
    args = p.parse_args(argv)
    if not args.command:
        return cmd_gui(args)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
