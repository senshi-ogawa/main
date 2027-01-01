"""練習の操作。パネル・リボン・情報バーと、口座の計算 (practice.py) をつなぐ。

練習中は、どの銘柄を開いても練習日より先の株価は読み込まない。
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
from typing import List, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from .. import practice as pr
from ..data.store import Symbol
from .costs_dialog import CostsDialog
from .practice_panel import PracticePanel

MEMO_MODES = ("全文", "T", "非表示")


class PracticeController(QtCore.QObject):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.store = window.store
        data = window.db.parent
        self.files = pr.SessionFiles(data / "practices")
        self.costs_file = data / "costs.json"
        self.costs = pr.load_costs(self.costs_file)
        self.session: Optional[pr.Session] = self.files.current()
        self.order_side = 0  # +1 買い / -1 売り
        self.memo_mode = "全文"
        p = self.panel = PracticePanel()
        p.buy.clicked.connect(lambda: self.add_order(1))
        p.sell.clicked.connect(lambda: self.add_order(-1))
        p.nothing.clicked.connect(self.clear_order)
        p.quantity.valueChanged.connect(lambda _: self._show_order())
        p.next.clicked.connect(self.next_day)
        p.end.clicked.connect(self.ask_end)
        p.memo.returnPressed.connect(self.window.chart.setFocus)
        for keys, action in (("B", lambda: self.add_order(1)), ("S", lambda: self.add_order(-1)),
                             ("Esc", self.clear_order), ("M", self.open_memo),
                             ("Right", self.next_day)):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(keys), window)
            shortcut.activated.connect(action)

    # --- 練習日 ---

    @property
    def active(self) -> bool:
        return self.session is not None and not self.session.ended

    def cutoff(self) -> Optional[dt.date]:
        """これより先の株価を見せない日。終了した取引を開いている間も同じ。"""
        return self.session.current_date if self.session else None

    def symbol(self) -> Optional[Symbol]:
        if self.session is None:
            return None
        return next((s for s in self.store.symbols(active_only=False)
                     if s.symbol == self.session.symbol), None)

    def rate(self, date: dt.date, opening: bool = False, symbol: str = "") -> float:
        """価格の通貨から円への換算。円建て以外の為替ペアは、ドル円を使う。"""
        symbol = symbol or self.session.symbol
        if not symbol.endswith("=X") or symbol.endswith("JPY=X"):
            return 1.0
        try:
            bars = self.store.bars("USDJPY=X", start=date - dt.timedelta(days=14), end=date)
        except KeyError:
            bars = []
        if not bars:
            raise ValueError("円に換算するためのドル円のデータがありません。")
        return bars[-1].open if opening else bars[-1].close

    # --- 操作 ---

    def start(self, date: dt.date, amount: float) -> None:
        symbol = self.window.current
        if symbol is None:
            raise ValueError("銘柄を選んでください。")
        bars = self.store.bars(symbol.symbol)
        first = next((b for b in bars if b.date >= date), None)
        if first is None or first.date == bars[-1].date:
            raise ValueError("その日から先の株価データがありません。もっと前の日を選んでください。")
        self.rate(first.date, symbol=symbol.symbol)
        day = first.date.isoformat()
        session = pr.Session(symbol.symbol, symbol.code, symbol.name, symbol.kind, symbol.unit,
                             start=day, current=day)
        session.deposit(amount)
        self._open(session)
        self.files.save(session)

    def _open(self, session: Optional[pr.Session]) -> None:
        self.session = session
        self.files.set_current(session)
        self.order_side = 0
        self.panel.quantity.setValue(0)
        self.panel.memo.clear()
        symbol = self.symbol()
        if symbol is not None:
            self.window.current = symbol
        self.window.reload()
        self.window.chart.setFocus()

    def add_order(self, side: int) -> None:
        """b / s。押すたびに1単元ずつ増える。反対側を押すと入れ直し。"""
        if not self.active:
            return
        if side != self.order_side:
            self.panel.quantity.setValue(0)
            self.order_side = side
        self.panel.quantity.setValue(self.panel.quantity.value() + self.session.unit)
        self._show_order()

    def clear_order(self) -> None:
        self.order_side = 0
        self.panel.quantity.setValue(0)
        self._show_order()

    def open_memo(self) -> None:
        if self.active:
            self.window.show_practice_dock()
            self.panel.memo.setFocus()

    def _show_order(self) -> None:
        qty = self.panel.quantity.value()
        if not qty:
            text = "何もしない"
        elif not self.order_side:
            text = "「買い」か「売り」を選んでください"
        else:
            text = f"{'買い' if self.order_side > 0 else '売り'} {qty:,}"
        self.panel.order_label.setText(f"→ {text}")

    def advance(self) -> pr.Day:
        """今の入力で翌日へ進む。誤りは ValueError。"""
        if not self.active:
            raise ValueError("練習を始めてください。")
        qty = self.panel.quantity.value()
        if qty and not self.order_side:
            raise ValueError("「買い」か「売り」を選んでください。")
        bars = self.store.bars(self.session.symbol)
        day = self.session.advance(bars, self.order_side * qty, self.panel.memo.text(),
                                   self.costs, self.rate)
        self.files.save(self.session)
        self.order_side = 0
        self.panel.quantity.setValue(0)
        self.panel.memo.clear()
        return day

    def next_day(self) -> None:
        if not self.active:
            return
        try:
            day = self.advance()
        except ValueError as e:
            self.warn(str(e))
            return
        symbol = self.symbol()
        same = self.window.current and self.window.current.symbol == self.session.symbol
        self.window.current = symbol
        self.window.reload(keep_width=bool(same))
        self.window.chart.setFocus()
        if day.rejected:
            self.window.status.setText(f"注文は約定しませんでした: {day.rejected}")

    def jump(self, date: dt.date) -> int:
        """date まで進む。途中の日は「何もしない」。進んだ日数を返す。"""
        count = 0
        bars = self.store.bars(self.session.symbol) if self.active else []
        last = next((b.date for b in reversed(bars) if b.date <= date), None)
        while last and self.session.current_date < last:
            self.advance()
            count += 1
        self.window.current = self.symbol()
        self.window.reload()
        return count

    def deposit(self, amount: float) -> None:
        self.session.deposit(amount)
        self.files.save(self.session)
        self.refresh()

    def end(self) -> None:
        last = self.store.bars(self.session.symbol, end=self.session.current_date)[-1]
        self.session.finish(last.close, self.rate(last.date))
        self.files.save(self.session)
        self.clear_order()
        self.refresh()

    def close_session(self) -> None:
        """取引を閉じて、普通のチャートに戻る（記録は残る）。"""
        self._open(None)

    # --- 画面の表示 ---

    def notes(self, symbol: Symbol):
        s = self.session
        if s is None or symbol.symbol != s.symbol:
            return [], []
        date = dt.date.fromisoformat
        marks = [(date(d.fill_date), 1 if d.order > 0 else -1)
                 for d in s.days if d.order and not d.rejected]
        memos = [(date(d.date), d.memo) for d in s.days if d.memo]
        return marks, memos

    def refresh(self) -> None:
        p, s = self.panel, self.session
        for w in (p.buy, p.sell, p.nothing, p.quantity, p.memo, p.next, p.end):
            w.setEnabled(self.active)
        p.history.clear()
        if s is None:
            p.summary.setText("上の情報バーで開始日を選び、「取引を始める」を押してください。")
            p.order_label.clear()
            self.window.show_account("―", "―", "―")
            return
        a = s.account(self.costs)
        bars = self.store.bars(s.symbol, end=s.current_date)
        price = s.final_price if s.ended else bars[-1].close
        rate = s.final_rate if s.ended else self.rate(bars[-1].date)
        profit = s.profit(price, rate, self.costs)
        held = "なし"
        if a.qty:
            held = (f"{'売り建て ' if a.qty < 0 else ''}{abs(a.qty):,}（取得 {a.avg:,.5g}、"
                    f"含み損益 {a.unrealized(price, rate, s.fx):+,.0f}円）")
        head = f"{s.code} {s.name}：" + (f"{s.ended} に終了しました" if s.ended else "練習中")
        p.summary.setText(
            f"<b>{head}</b><br>保有：{held}<br>損益：<b>{profit:+,.0f}円</b>"
            f"（実現 {a.realized:+,.0f}、手数料 {a.fees:,.0f}、税金 {a.tax:,.0f}）")
        self.window.show_account(s.current.replace("-", "/"), f"{a.cash:,.0f}円",
                                 f"{a.equity(price, rate, s.fx):,.0f}円")
        for d in reversed(s.days):
            price_text = f"{d.price:,.5g}" if d.order and not d.rejected else ""
            note = "／".join(t for t in (d.memo, d.rejected) if t)
            row = QtWidgets.QTreeWidgetItem(
                [d.date[2:].replace("-", "/"), d.action,
                 f"{abs(d.order):,}" if d.order else "", price_text, note])
            row.setToolTip(4, note)
            p.history.addTopLevelItem(row)
        self._show_order()

    # --- 確認や入力の画面 ---

    def warn(self, text: str) -> None:
        QtWidgets.QMessageBox.warning(self.window, "練習", text)

    def _confirm(self, text: str) -> bool:
        return QtWidgets.QMessageBox.question(self.window, "確認", text) \
            == QtWidgets.QMessageBox.StandardButton.Yes

    def _ask_amount(self, title: str, initial: int) -> Optional[int]:
        amount, ok = QtWidgets.QInputDialog.getInt(
            self.window, title, "金額（円）", initial, 1, 2_000_000_000, 100_000)
        return amount if ok else None

    def ask_start(self, date: dt.date) -> None:
        """開始日のボタン。練習中なら、その日まで進む。"""
        try:
            if self.active:
                if date <= self.session.current_date:
                    self.warn("練習日より前には戻れません。")
                elif self._confirm(f"{date:%Y/%m/%d} まで進みます。途中の日は「何もしない」になります。"
                                   "よろしいですか？"):
                    self.jump(date)
                return
            amount = self._ask_amount("架空口座への入金", 1_000_000)
            if amount:
                self.start(date, amount)
        except ValueError as e:
            self.warn(str(e))

    def ask_deposit(self) -> None:
        if self.active:
            amount = self._ask_amount("追加の入金", 100_000)
            if amount:
                self.deposit(amount)

    def ask_end(self) -> None:
        if not self.active:
            return
        held = self.session.account(self.costs).qty
        text = "保有が残っていますが終了しますか？" if held else "この取引を終了しますか？"
        if self._confirm(text):
            self.end()

    def choose_session(self) -> None:
        sessions = self.files.load_all()
        names = ["（練習を閉じて、普通のチャートに戻る）"] + [
            f"{n}. {s.code} {s.name}　{s.start} 〜 {s.ended or s.current + '（練習中）'}"
            for n, s in enumerate(sessions, 1)]
        name, ok = QtWidgets.QInputDialog.getItem(
            self.window, "取引の一覧", "開く取引", names, 0, False)
        if ok:
            i = names.index(name)
            self._open(sessions[i - 1] if i else None)

    def edit_costs(self) -> None:
        dialog = CostsDialog(self.costs, self.window)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.costs = dialog.result_costs
            pr.save_costs(self.costs_file, self.costs)
            self.refresh()

    def cycle_memo_mode(self) -> None:
        self.memo_mode = MEMO_MODES[(MEMO_MODES.index(self.memo_mode) + 1) % len(MEMO_MODES)]
        self.window.reload(keep_width=True)
        self.window.status.setText(f"理由メモの表示: {self.memo_mode}")

    # --- 記録ファイル ---

    def _save_path(self, name: str, kind: str) -> Optional[Path]:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self.window, "書き出し", str(Path.home() / "Documents" / name), kind)
        return Path(path) if path else None

    def export_record(self) -> None:
        if self.session is None:
            self.warn("保存する取引を開いてください。")
            return
        s = self.session
        path = self._save_path(f"取引_{s.code.replace('/', '')}_{s.start}.json", "記録ファイル (*.json)")
        if path:
            path.write_text(json.dumps(s.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")

    def export_all(self) -> None:
        path = self._save_path("取引_すべて.json", "記録ファイル (*.json)")
        if path:
            data = {"sessions": [s.to_dict() for s in self.files.load_all()]}
            path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    def export_for_ai(self) -> None:
        if self.session is None:
            self.warn("書き出す取引を開いてください。")
            return
        s = self.session
        path = self._save_path(f"AI評価_{s.code.replace('/', '')}_{s.start}.txt", "テキスト (*.txt)")
        if path:
            path.write_text(pr.export_text(s, self.store.bars(s.symbol), self.costs), encoding="utf-8")

    def import_records(self, path: Path, overwrite) -> int:
        """記録ファイルを読み込む。overwrite(session) が True なら同じ取引を上書きする。"""
        data = json.loads(path.read_text(encoding="utf-8"))
        items: List[dict] = data["sessions"] if "sessions" in data else [data]
        sessions = [pr.Session.from_dict(d) for d in items]  # 全部読めてから保存する
        count = 0
        for s in sessions:
            if not self.files.exists(s.id) or overwrite(s):
                self.files.save(s)
                count += 1
        return count

    def ask_import(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self.window, "記録ファイルの読み込み", str(Path.home() / "Documents"), "記録ファイル (*.json)")
        if not path:
            return
        try:
            count = self.import_records(Path(path), lambda s: self._confirm(
                f"{s.code} {s.start} からの取引はすでにあります。上書きしますか？"))
        except (OSError, ValueError, TypeError, KeyError) as e:
            self.warn(f"読み込めませんでした: {e}")
            return
        if self.session is not None:
            self._open(next((s for s in self.files.load_all() if s.id == self.session.id), None))
        self.window.status.setText(f"{count}件の取引を読み込みました。「取引の一覧」から開けます。")
