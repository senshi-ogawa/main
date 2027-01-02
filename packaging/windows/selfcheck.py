"""組み立てたアプリの確認。画面を開いて練習し、裏のプロセスで集計まで動かす。

    KabuTrainer.exe selfcheck 出力先のフォルダ
"""
import datetime as dt
import math
import sys
import time
import traceback
from pathlib import Path


def check(folder: Path) -> None:
    from PySide6 import QtWidgets

    from kabutrainer.data.store import Bar, PriceStore, Symbol
    from kabutrainer.ui.main_window import MainWindow

    db = folder / "prices.sqlite3"
    symbols = [Symbol(f"{n}.T", str(n), f"確認用の銘柄{n}", "プライム", "stock", 100, "機械") for n in range(7001, 7005)]
    with PriceStore(db) as store:
        store.sync_symbols(symbols, "stock")
        for k, s in enumerate(symbols):
            day, bars = dt.date(2023, 1, 4), []
            while len(bars) < 600:
                if day.weekday() < 5:
                    n = len(bars)
                    price = 1000 + 150 * math.sin(n / 23 + k) + 40 * math.sin(n / 5) + n / 4
                    bars.append(Bar(day, price, price + 12, price - 12, price + 7 * math.sin(n), 100_000 + 900 * (n % 50)))
                day += dt.timedelta(days=1)
            store.write_bars(s.symbol, bars)
            store.write_hours(s.symbol, [
                Bar(dt.datetime.combine(b.date, dt.time(hour)), b.open + hour - 9, b.open + hour, b.open + hour - 12,
                    b.open + hour - 8, 9000) for b in bars[-200:] for hour in range(9, 16)])
    app = QtWidgets.QApplication(sys.argv[:1])
    window = MainWindow(db)
    window.documents.ask = lambda message, closing: ("discard", None)
    window.show()
    app.processEvents()
    practice = window.practice
    practice.start(window.chart.data.dates[400], 3_000_000)
    practice.set_order(1, 100, "open")
    for _ in range(5):
        practice.next_day()
    practice.panel.tabs.setCurrentIndex(1)
    app.processEvents()
    assert practice.session.account(practice.costs).lots, "買いが約定していない"
    assert window.grab().save(str(folder / "window.png")), "画面を保存できない"
    window.documents.new()
    window.set_interval("1h")
    practice.start(window.chart.data.dates[700], 3_000_000)
    practice.set_order(1, 100, "open")
    practice.next_day()
    app.processEvents()
    assert practice.session.days[0].fill_date == window.chart.data.dates[-1].isoformat(), "1時間足で約定していない"
    assert window.grab().save(str(folder / "hourly.png")), "画面を保存できない"
    window.start_stats()
    end = time.monotonic() + 120
    while window.process is not None and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)
    assert window.process is None, "裏の集計が終わらない"
    assert (folder / "pattern_stats.json").exists(), f"集計の結果がない: {window.status.text()}"
    window.close()


def main() -> int:
    folder = Path(sys.argv[2])
    folder.mkdir(parents=True, exist_ok=True)
    try:
        check(folder)
        text, code = "OK", 0
    except BaseException:
        text, code = traceback.format_exc(), 1
    (folder / "result.txt").write_text(text, encoding="utf-8")
    return code
