"""メイン画面。上に情報バーとリボン、中央にチャート、右に銘柄一覧。"""
from __future__ import annotations

import datetime as dt
import json
import sys
import time
from pathlib import Path
from typing import List, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from .. import APP_FULL_NAME, APP_TITLE, __version__
from .. import drawings as dr
from .. import hourly as hr
from .. import indicators as ind
from ..analysis import analyze
from ..chart_data import PERIODS, ChartData, price_decimals, search_symbols
from ..data.fetch import JST
from ..paths import command
from ..data.store import PriceStore, Symbol
from ..pattern_stats import PatternStats
from ..practice_file import Favorites
from .chart import LEVEL_POS, ChartView
from .draw_box import DrawBox
from .fetch_dialog import FetchDialog, duration
from .flow import BarDock, FlowBox
from .help_text import HELP
from .. import ask_ai
from ..practice_file import default_folder
from .action_box import ActionBox
from .ask_ai_dialog import AskAiDialog
from .analysis_dialog import AnalysisDialog
from .indicator_dialog import IndicatorDialog
from .practice_controller import MEMO_MODES, RULE_MODES, PracticeController
from .practice_files import PracticeFiles
from .ribbon import Ribbon
from .symbol_list import STAR, SymbolModel
from .time_bar import TimeBar
from . import fonts

LAYOUT_VERSION = 2  # ボックスの作りを変えたら上げる (前の配置は読まずに初期配置にする)
ROOT = Path(__file__).resolve().parents[2]


def _point(value, default: QtCore.QPoint) -> QtCore.QPoint:
    """設定から読んだ位置。壊れていれば default。"""
    return value if isinstance(value, QtCore.QPoint) else default


def last_weekday_before(today: dt.date) -> dt.date:
    d = today - dt.timedelta(days=1)
    while d.weekday() >= 5:
        d -= dt.timedelta(days=1)
    return d


PRESSED = "QToolButton:checked { background:#2f6fb0; color:white; font-weight:bold; }"  # 選んでいるボタン


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, db: Path, auto_refresh: bool = False) -> None:
        super().__init__()
        self.db = db
        self.store = PriceStore(db)
        self.auto_refresh = auto_refresh  # 開いた銘柄が古ければ、その銘柄だけ取得する
        self.symbols: List[Symbol] = []
        self.current: Optional[Symbol] = None
        self._wanted: Optional[Symbol] = None  # 練習を離れてよいか尋ねてから開く銘柄
        self.process: Optional[QtCore.QProcess] = None   # 全銘柄の更新
        self.refresher: Optional[QtCore.QProcess] = None  # 開いた銘柄の更新
        self._refreshed: set[str] = set()
        self._unit = "銘柄"
        self._stopping = False
        self._last_line = ""
        self.indicator_file = db.parent / "indicators.json"
        self.shape_book = dr.ShapeBook(db.parent / "drawings.json")
        self.favorites = Favorites(db.parent / "favorites.json")
        self.file_mode = False  # 起動時と終了時に、練習のファイルを尋ねる
        self.stats = PatternStats.load(db.parent)
        self.settings = QtCore.QSettings(str(db.parent / "window.ini"),
                                         QtCore.QSettings.Format.IniFormat)
        fonts.apply(fonts.nearest(self.settings.value("font_scale", fonts.DEFAULT)))  # 部品を作る前に

        self.setWindowTitle(APP_TITLE)
        self.resize(1360, 860)
        self.setMinimumSize(900, 710)        # 操作の箱に、建玉が収まる高さ

        saved = self.settings.value("interval")
        self.interval = saved if saved in hr.NAMES else hr.DAY  # チャートに出す足
        self.chart = ChartView()
        self.chart.indicators = self._load_indicators()
        self.practice = PracticeController(self)
        self._build_action_box()
        self.analysis: Optional[AnalysisDialog] = None
        self._build_drawing()
        self._build_center()
        self._build_top()
        self._build_symbol_dock()
        self._build_practice_dock()
        self.status = QtWidgets.QLabel()
        self.status.setMinimumWidth(1)       # 長い知らせで、窓の幅を押し広げない
        self.statusBar().addWidget(self.status, 1)
        self.progress = QtWidgets.QProgressBar()
        self.progress.setFixedWidth(180)
        self.progress.setMaximum(100)
        self.progress_text = QtWidgets.QLabel()
        for widget in (self.progress, self.progress_text):
            self.statusBar().addPermanentWidget(widget)
            widget.hide()
        self.lister: Optional[QtCore.QProcess] = None  # 銘柄一覧だけの取得
        self.fetch_dialog: Optional[FetchDialog] = None

        self._default_sizes()
        self._default_layout = self.saveState(LAYOUT_VERSION)
        saved = self.settings.value("state")
        if isinstance(saved, QtCore.QByteArray):    # 設定のファイルが壊れていたら、標準の配置で開く
            geometry = self.settings.value("geometry")
            if isinstance(geometry, QtCore.QByteArray):
                self.restoreGeometry(geometry)
            self.restoreState(saved, LAYOUT_VERSION)
        self._set_modes(self.settings.value)
        self.documents = PracticeFiles(self)
        self.documents.show_title()
        if self.practice.session:
            self.use_interval(self.practice.session.interval)
        self.current = self.practice.symbol()  # 前回の練習の続き
        self.reload()
        (self.chart if self.practice.session else self.search).setFocus()

    # --- 文字の大きさ ---

    def _title_font(self) -> None:
        font = QtGui.QFont(QtWidgets.QApplication.font())
        font.setPointSizeF(font.pointSizeF() * 1.4)
        font.setBold(True)
        self.title.setFont(font)

    def set_font_scale(self, value: float) -> None:
        """画面の文字だけを拡大・縮小する。次に開いたときも同じ大きさにする。"""
        fonts.apply(value)
        self.settings.setValue("font_scale", fonts.scale)
        self._title_font()
        QtCore.QTimer.singleShot(0, self, self._fit_bars)
        self.practice.refresh()
        self.practice.show_forecast()
        self.update_action_box()
        self.status.setText(f"文字の大きさ：{fonts.scale:.0%}（⌘+ で大きく、⌘- で小さく、⌘0 で元に戻ります。Windows では Ctrl）")

    # --- 画面の組み立て ---

    def _build_top(self) -> None:
        bar = FlowBox(gap=12)
        row = bar.flow
        self.title = QtWidgets.QLabel()
        self._title_font()
        self.title.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        row.addWidget(self.title)
        self.star = QtWidgets.QToolButton()
        self.star.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        fonts.style(self.star, "QToolButton { border:none; font-size:20px; color:#e0a000; }")
        self.star.clicked.connect(lambda: self.toggle_favorite(self.current))
        row.addWidget(self.star)
        row.right_from = 2  # 題名は左、残りは右に寄せる
        self.date_edit = QtWidgets.QDateEdit(QtCore.QDate.currentDate().addYears(-1))
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("yyyy/MM/dd")
        self.date_button = QtWidgets.QPushButton()
        self.date_button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.date_button.clicked.connect(
            lambda: self.practice.ask_start(self.date_edit.date().toPython()))
        row.addWidget(self.date_edit)
        row.addWidget(self.date_button)
        self.practice_labels = []
        for name in ("練習日", "現金", "総資産"):
            label = QtWidgets.QLabel(f"{name}：―")
            row.addWidget(label)
            self.practice_labels.append(label)

        self.ribbon = r = Ribbon()
        page = r.add_page("ファイル")
        for text, action in (("新しい練習", lambda: self.documents.ask_new()),
                             ("練習を開く", lambda: self.documents.ask_open()),
                             ("練習を保存", lambda: self.documents.ask_save())):
            r.add_button(page, text, action)
        QtGui.QShortcut(QtGui.QKeySequence(QtGui.QKeySequence.StandardKey.Save), self,
                        lambda: self.documents.ask_save())
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+Shift+S"), self, self.ask_ai)  # Mac では ⌘⇧S
        # 文字の大きさ。Mac では ⌘+ ⌘- ⌘0
        for keys, direction in ((("Ctrl++", "Ctrl+=", "Ctrl+;"), 1), (("Ctrl+-",), -1), (("Ctrl+0",), 0)):
            for key in keys:
                QtGui.QShortcut(QtGui.QKeySequence(key), self, lambda d=direction: self.set_font_scale(
                    fonts.step(fonts.scale, d) if d else fonts.DEFAULT))
        self.update_button = r.add_button(page, "株価データの更新", self._toggle_update)
        practice = self.practice
        r.add_button(page, "記録ファイルの保存", practice.export_record)
        r.add_button(page, "読み込み", practice.ask_import)
        r.add_button(page, "すべて書き出し", practice.export_all)
        r.add_button(page, "AI用に書き出し", practice.export_for_ai)
        page = r.add_page("練習")
        for text, action in (
                ("取引開始日", lambda: self.date_edit.setFocus()),
                ("次の日へ →", practice.next_day), ("買い (b)", lambda: practice.add_order(1)),
                ("売り (s)", lambda: practice.add_order(-1)), ("何もしない", practice.clear_order),
                ("予約注文 (r)", lambda: self.open_action("reserve")), ("条件で進める (j)", practice.ask_run),
                ("理由メモ (m)", practice.open_memo), ("入金", practice.ask_deposit),
                ("取引を終了", practice.ask_end), ("取引の一覧", practice.choose_session)):
            r.add_button(page, text, action)
        page = r.add_page("描画")
        self.tool_buttons = {}
        for tool, text in {"": "選択", **dr.KINDS}.items():
            button = r.add_button(page, text, lambda t=tool: self.chart.set_tool(t))
            button.setCheckable(True)
            self.tool_buttons[tool] = button
        r.add_button(page, "元に戻す", self.undo_shapes)
        r.add_button(page, "複製", self.copy_shape)
        r.add_button(page, "削除", self.delete_shape)
        r.add_button(page, "全消去", self.ask_clear_shapes)
        self._show_tool(self.chart.tool)
        self._show_shape_style()
        page = r.add_page("インジケータ")
        self.indicator_buttons = {}
        self._put_away: dict = {}  # ボタンで消したインジケータ。もう一度押すと同じ設定で出す
        for name, about, keys in ind.GROUPS:
            label = r.add_label(page, name)
            label.setToolTip(about)
            if ind.AVERAGES[0] in keys:
                button = r.add_button(page, "移動平均線を追加", lambda: None)
                menu = QtWidgets.QMenu(button)
                for key in ind.AVERAGES:
                    menu.addAction(ind.SPECS[key].label, lambda k=key: self.add_indicator(k))
                button.setMenu(menu)
                button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
            for key in keys:
                if key in ind.AVERAGES:
                    continue
                button = r.add_button(page, ind.SPECS[key].label, lambda k=key: self.toggle_indicator(k))
                button.setCheckable(True)
                button.setStyleSheet(PRESSED)
                button.setToolTip("押すと出て、もう一度押すと消えます。"
                                  + ("為替には出来高がないので出ません。" if key == "volume" else ""))
                self.indicator_buttons[key] = button
        self._show_indicator_buttons()
        r.add_label(page, "設定")
        r.add_button(page, "期間・色を変える", self._edit_indicators)
        r.add_button(page, "初期値に戻す", lambda: self.set_indicators(ind.defaults()))
        r.add_button(page, "分析の成績を集計し直す", self.start_stats)
        page = r.add_page("表示")
        r.add_button(page, "拡大", lambda: self.chart.zoom_x(0.7))
        r.add_button(page, "縮小", lambda: self.chart.zoom_x(1 / 0.7))
        r.add_button(page, "自動調整", self.chart.fit)
        r.add_button(page, "選択の色", self._pick_selection_color)
        r.add_button(page, "操作ボタンの表示切り替え", self.toggle_action_box)
        r.add_button(page, "停滞の線の表示切り替え", lambda: self.set_show_stalls(not self.chart.show_stalls))
        r.add_button(page, "助言の表示切り替え", practice.toggle_advice)
        r.add_button(page, "理由メモの表示", practice.cycle_memo_mode)
        r.add_button(page, "ルール適合の表示", practice.cycle_rule_mode)
        r.add_button(page, "練習パネルの表示切り替え",
                     lambda: self.practice_dock.setVisible(not self.practice_dock.isVisible()))
        r.add_button(page, "銘柄一覧の表示切り替え",
                     lambda: self.dock.setVisible(not self.dock.isVisible()))
        r.add_button(page, "配置を初期状態に戻す", self.reset_layout)
        r.add_label(page, "文字の大きさ")
        r.add_button(page, "文字を大きく", lambda: self.set_font_scale(fonts.step(fonts.scale, 1)))
        r.add_button(page, "文字を小さく", lambda: self.set_font_scale(fonts.step(fonts.scale, -1)))
        r.add_button(page, "元の大きさ", lambda: self.set_font_scale(fonts.DEFAULT))
        page = r.add_page("ノート")
        r.add_button(page, "予想の手法", practice.edit_techniques)
        r.add_button(page, "手法の型", practice.edit_methods)
        r.add_button(page, "手法の文章（AI用）", practice.show_method_text)
        r.add_button(page, "撮影してAIに聞く", self.ask_ai)
        r.add_button(page, "取引ルール", practice.edit_rules)
        r.add_button(page, "取引のコツ帳", practice.edit_notes)
        page = r.add_page("設定")
        r.add_button(page, "手数料・税金・信用", practice.edit_costs)
        r.add_button(page, "FXのスプレッド", practice.edit_costs)
        r.add_button(page, "キー操作の変更", later="後の版")
        page = r.add_page("ヘルプ")
        for text, body in HELP.items():
            r.add_button(page, text, lambda t=text, b=body: self._show_help(t, b))
        r.add_button(page, "バージョン情報", lambda: self._show_help(
            "バージョン情報", f"{APP_TITLE} {__version__}\n{APP_FULL_NAME}\n分析と模擬売買の道場"))
        r.setCurrentIndex(3)
        r.currentChanged.connect(self._tab_changed)
        r.tabBarClicked.connect(self._tab_changed)

        option = QtWidgets.QMainWindow.DockOption
        self.setDockOptions(option.AnimatedDocks | option.AllowNestedDocks | option.AllowTabbedDocks)
        self.info_dock = BarDock("情報バー", "info", bar, self)
        self.ribbon_dock = BarDock("リボン", "ribbon", r, self)
        top = QtCore.Qt.DockWidgetArea.TopDockWidgetArea
        self.addDockWidget(top, self.info_dock)
        self.addDockWidget(top, self.ribbon_dock)
        self.splitDockWidget(self.info_dock, self.ribbon_dock, QtCore.Qt.Orientation.Vertical)

    def _fit_bars(self) -> None:
        """情報バーとリボンを、中身が収まる高さにする。"""
        self.resizeDocks([self.info_dock, self.ribbon_dock],
                         [d.widget().sizeHint().height() for d in (self.info_dock, self.ribbon_dock)],
                         QtCore.Qt.Orientation.Vertical)

    def _default_sizes(self) -> None:
        self.resizeDocks([self.dock, self.practice_dock], [200, 520], QtCore.Qt.Orientation.Vertical)
        self._fit_bars()
        self.resizeDocks([self.dock], [430], QtCore.Qt.Orientation.Horizontal)

    # --- 描画 ---

    def _build_drawing(self) -> None:
        chart = self.chart
        chart.style = self._load_style()
        chart.ask_text = self._ask_text
        box = self.draw_box = DrawBox(chart)
        box.hide()
        self.draw_pos = _point(self.settings.value("draw_box"), QtCore.QPoint(360, 70))
        try:
            self.chart.level_pos = float(self.settings.value("level_pos", LEVEL_POS))
        except (TypeError, ValueError):
            self.chart.level_pos = LEVEL_POS
        self.chart.level_moved.connect(self._keep_level_pos)
        self.chart.show_stalls = self.settings.value("show_stalls") != "false"
        self._tab_before_drawing = 3
        box.tool_chosen.connect(chart.set_tool)
        box.style_changed.connect(self.set_shape_style)
        box.color.clicked.connect(lambda: self._pick_shape_color("color"))
        box.fill_color.clicked.connect(lambda: self._pick_shape_color("fill"))
        box.icon_chosen.connect(self._pick_icon)
        icon = self.settings.value("draw_icon")
        chart.icon = icon if icon in dr.ICONS else chart.icon
        box.edit_text.clicked.connect(self._edit_text)
        box.price.valueChanged.connect(self._price_typed)
        for name, check in (("magnet", box.magnet), ("keep_tool", box.keep)):
            on = self.settings.value(f"draw_{name}", False, bool)
            setattr(chart, name, on)
            check.setChecked(on)
            check.toggled.connect(lambda on, n=name: self._set_draw_option(n, on))
        box.undo.clicked.connect(self.undo_shapes)
        box.copy.clicked.connect(self.copy_shape)
        box.delete.clicked.connect(self.delete_shape)
        box.clear.clicked.connect(self.ask_clear_shapes)
        box.finish.clicked.connect(lambda: self.ribbon.setCurrentIndex(self._tab_before_drawing))
        box.moved.connect(self._keep_draw_pos)
        box.resized.connect(lambda: box.place(self.draw_pos.x(), self.draw_pos.y()))
        chart.shape_selected.connect(self._show_shape_style)
        chart.shapes_changed.connect(self._save_shapes)
        chart.tool_changed.connect(self._show_tool)
        for key in (QtCore.Qt.Key.Key_Delete, QtCore.Qt.Key.Key_Backspace):  # Mac の delete は Backspace
            QtGui.QShortcut(QtGui.QKeySequence(key), chart, chart.delete_shape,
                            context=QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QtGui.QShortcut(QtGui.QKeySequence(QtGui.QKeySequence.StandardKey.Undo), chart, self.undo_shapes,
                        context=QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)

    def _keep_level_pos(self, position: float) -> None:
        self.chart.set_level_pos(position)
        self.settings.setValue("level_pos", self.chart.level_pos)

    def _keep_draw_pos(self) -> None:
        self.draw_pos = self.draw_box.pos()
        self.settings.setValue("draw_box", self.draw_pos)

    def _tab_changed(self, index: int) -> None:
        """「描画」タブを開いている間だけ、描画の道具の箱を出す。"""
        if index < 0:
            return
        drawing = self.ribbon.tabText(index) == "描画"
        if not drawing:
            self._tab_before_drawing = index
            if self.chart.tool:
                self.chart.set_tool("")
        box = self.draw_box
        box.setVisible(drawing)
        if drawing:
            box.adjustSize()
            box.place(self.draw_pos.x(), self.draw_pos.y())
            box.raise_()

    def _save_shapes(self) -> None:
        if self.current:
            self.shape_book.set(self.current.symbol, self.chart.shapes)

    def _show_tool(self, tool: str) -> None:
        for key, button in self.tool_buttons.items():
            button.setChecked(key == tool)
        self.draw_box.show_tool(tool)
        if tool:
            how = "クリック" if tool in dr.ONE_POINT else "ドラッグ"
            self.status.setText(f"チャートの上を{how}すると{dr.KINDS[tool]}を描きます。Esc か「選択」でやめます。")
        self._show_shape_style()

    def _load_style(self) -> dict:
        try:
            return dr.clean_style(json.loads(self.settings.value("shape_style", "{}")))
        except (TypeError, ValueError, AttributeError):
            return {}

    def _show_shape_style(self) -> None:
        shape = self.chart.selected
        if shape is not None:
            self.draw_box.show_style(shape.kind, vars(shape), shape.points, shape.text)
        else:
            self.draw_box.show_style(self.chart.tool, self.chart.style, [], self.chart.icon)

    def _pick_shape_color(self, name: str) -> None:
        color = QtWidgets.QColorDialog.getColor(
            QtGui.QColor(self.draw_box.colors[name] or dr.DEFAULT_COLOR), self,
            "線の色" if name == "color" else "枠の中の色")
        if color.isValid():
            self.set_shape_style(name, color.name())

    def set_shape_style(self, name: str, value, done: bool = True) -> None:
        self.chart.set_style(name, value, done)
        if done:
            self.settings.setValue("shape_style", json.dumps(self.chart.style))
            self._show_shape_style()

    def _set_draw_option(self, name: str, on: bool) -> None:
        setattr(self.chart, name, on)
        self.settings.setValue(f"draw_{name}", on)

    def _ask_text(self, text: str) -> str:
        answer, ok = QtWidgets.QInputDialog.getMultiLineText(self, "文字", "チャートに書く文字", text)
        return answer[:1000] if ok else ""

    def _edit_text(self) -> None:
        if self.chart.selected is not None:
            self.chart.set_text(self._ask_text(self.chart.selected.text))

    def _pick_icon(self, icon: str) -> None:
        self.chart.icon = icon
        self.settings.setValue("draw_icon", icon)
        if self.chart.selected is not None and self.chart.selected.kind == dr.ICON:
            self.chart.set_text(icon)
        self._show_shape_style()

    def _price_typed(self, price: float) -> None:
        if not self.draw_box._loading:
            self.chart.set_price(price)

    def undo_shapes(self) -> None:
        if not self.chart.undo_shapes():
            self.status.setText("元に戻せる図形の変更はありません。")

    def copy_shape(self) -> None:
        if not self.chart.copy_shape():
            self.status.setText("複製したい図形を、先にクリックして選んでください。")

    def delete_shape(self) -> None:
        if not self.chart.delete_shape():
            self.status.setText("消したい図形を、先にクリックして選んでください。")

    def ask_clear_shapes(self) -> None:
        count = len(self.chart.shapes)
        if not count or not self.current:
            self.status.setText("この銘柄に図形はありません。")
            return
        hidden = count - len(self.chart.shown_shapes)
        text = f"{self.current.code} {self.current.name} の図形{count}個をすべて消しますか？"
        if hidden:
            text += f"\n（練習日より先の日付のため、今は隠している{hidden}個も消えます）"
        if self.practice._confirm(text):
            self.chart.clear_shapes()

    def _build_center(self) -> None:
        bar = FlowBox()                      # 文字が大きいときは折り返す
        bar.flow.setContentsMargins(0, 0, 0, 0)
        periods = bar.flow
        self.interval_buttons = {}
        group = QtWidgets.QButtonGroup(self)
        for key, name in hr.NAMES.items():
            button = QtWidgets.QToolButton()
            button.setText(name)
            button.setCheckable(True)
            button.setChecked(key == self.interval)
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            button.setStyleSheet(PRESSED)
            button.clicked.connect(lambda _=False, k=key: self.set_interval(k))
            group.addButton(button)
            periods.addWidget(button)
            self.interval_buttons[key] = button
        self.interval_buttons[hr.HOUR].setToolTip("1時間に1本の足。まだ取得していない銘柄は、その銘柄の分だけを取得します。")
        space = QtWidgets.QWidget()
        space.setFixedSize(8, 1)
        periods.addWidget(space)
        self.period_buttons = {}
        for name in PERIODS:
            button = QtWidgets.QToolButton()
            button.setText(name)
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            button.clicked.connect(lambda _=False, n=name: self.chart.show_period(n))
            periods.addWidget(button)
            self.period_buttons[name] = button
        main = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(main)
        # スクロールバーの分だけ上下の余白を詰め、操作の箱に建玉が全部入る高さを残す
        sides = layout.contentsMargins()
        layout.setContentsMargins(sides.left(), 2, sides.right(), 3)
        layout.setSpacing(3)
        layout.addWidget(self.chart, 1)
        self.time_bar = TimeBar(self.chart)
        layout.addWidget(self.time_bar)
        layout.addWidget(bar)
        self.setCentralWidget(main)

    # --- チャートの上の操作ボタンと右クリックメニュー ---

    def use_interval(self, interval: str) -> None:
        """チャートに出す足を決める。表示は変えないので、続けて reload を呼ぶ。"""
        self.interval = interval
        self.interval_buttons[interval].setChecked(True)
        self.settings.setValue("interval", interval)

    def set_interval(self, interval: str) -> None:
        """日足と1時間足を切り替える。見ていた時期と縦の線は、できるだけそのまま残す。"""
        if interval == self.interval:
            return
        chart = self.chart
        fx = bool(self.current and self.current.kind == "fx")
        seen, pinned = None, chart.pinned
        if chart.data:
            right = int(chart.price.viewRange()[0][1])
            seen = chart.data.dates[right] if 0 <= right < len(chart.data) - 1 else None
        self.use_interval(interval)
        if self.current is None:
            return
        self._show(self.current)
        if not chart.data:
            return
        if pinned is not None:
            i = hr.find(chart.data.dates, pinned, fx)
            chart.pinned = None if i is None else chart.data.dates[i]
            chart._show_pin()
        i = hr.find(chart.data.dates, seen, fx, True) if seen is not None else None
        if i is not None:
            x0, x1 = chart.price.viewRange()[0]
            chart.price.setXRange(i + 1 - (x1 - x0), i + 1, padding=0)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        if hasattr(self, "action_box"):
            QtCore.QTimer.singleShot(0, self.action_box, self.action_box.fit)
            QtCore.QTimer.singleShot(0, self.draw_box,
                                     lambda: self.draw_box.place(self.draw_pos.x(), self.draw_pos.y()))

    def _build_action_box(self) -> None:
        settings = QtCore.QSettings(str(self.db.parent / "window.ini"), QtCore.QSettings.Format.IniFormat)
        box = self.action_box = ActionBox(self.chart, self.practice)
        box.hide()
        self.action_box_wanted = True
        self.action_pos = _point(settings.value("actions"), QtCore.QPoint(12, 70))
        practice = self.practice
        box.buttons["next"].clicked.connect(practice.next_day)
        box.buttons["back"].clicked.connect(practice.previous_day)
        box.buttons["buy"].clicked.connect(lambda: box.open("buy"))
        box.buttons["sell"].clicked.connect(lambda: box.open("sell"))
        box.run.clicked.connect(practice.ask_run)
        box.finish.clicked.connect(practice.end_practice)
        box.resized.connect(lambda: box.place(self.action_pos.x(), self.action_pos.y()))
        box.cancel.clicked.connect(practice.clear_order)
        box.moved.connect(self._keep_action_pos)
        self.chart.menu_asked.connect(lambda i, pos: self.chart_menu(i).exec(pos))
        color = settings.value("selection_color")
        if color and QtGui.QColor(color).isValid():
            self.chart.selection_color = color

    def _keep_action_pos(self) -> None:
        self.action_pos = self.action_box.pos()
        QtCore.QSettings(str(self.db.parent / "window.ini"),
                         QtCore.QSettings.Format.IniFormat).setValue("actions", self.action_pos)

    def open_action(self, page: str) -> None:
        self.action_box_wanted = True
        self.update_action_box()
        self.action_box.open(page)

    def update_action_box(self) -> None:
        box = self.action_box
        box.open("")
        box.setVisible(self.practice.active and self.action_box_wanted)
        box.fit()
        box.raise_()

    def set_show_stalls(self, on: bool) -> None:
        self.chart.set_show_stalls(on)
        self.settings.setValue("show_stalls", "true" if on else "false")

    def ask_ai(self) -> None:
        """今のチャートを撮り、質問文と一緒にAIへ渡す画面を開く。"""
        dialog = self.ai_dialog()
        if dialog is None:
            self.practice.warn("先に、チャートに出す銘柄を選んでください。")
        else:
            dialog.exec()

    def ai_dialog(self) -> Optional[AskAiDialog]:
        chart, practice, symbol = self.chart, self.practice, self.current
        if symbol is None or not chart.data:
            return None
        s = practice.session
        practicing = practice.active and s.symbol == symbol.symbol

        def make(chosen, extra, hidden, numbers, position) -> str:
            held, method = "", None
            if practicing and position:
                held = ask_ai.holdings(s, practice.costs, *practice.latest_price(), hidden)
                method = practice.book.find_method(s.method)
            return ask_ai.write(chart.data, f"{symbol.code} {symbol.name}", chart.decimals, chosen, extra, hidden,
                                numbers, held, method)

        name = f"{symbol.code} {symbol.name} {hr.full(chart.data.dates[-1]).replace('/', '-')}"
        return AskAiDialog(default_folder() / "スクリーンショット", name, practicing, chart.shoot, make, self.settings, self)

    def toggle_action_box(self) -> None:
        self.action_box_wanted = not self.action_box_wanted
        self.update_action_box()

    def chart_menu(self, index: int) -> QtWidgets.QMenu:
        """ローソク足を右クリックしたときのメニュー。"""
        date = self.chart.data.dates[index]
        practice = self.practice
        menu = QtWidgets.QMenu(self)
        menu.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        title = menu.addAction(f"{date.year}年{date.month}月{date.day}日（{hr.weekday(date)}）"
                               + (f"{date.hour}時" if hr.is_hourly(date) else ""))
        title.setEnabled(False)
        menu.addSeparator()
        text = f"分析（選択中の{self.chart.selection_text.split('本')[0]}本）" if self.chart.selection \
            else "分析（先に左ドラッグで範囲を選んでください）"
        menu.addAction(text, self.analyze_selection).setEnabled(self.chart.selection is not None)
        menu.addSeparator()
        menu.addAction("ここを練習開始日とする", lambda: practice.start_at(date))
        menu.addAction("架空資金の入金…", practice.ask_funds)
        menu.addAction("予約注文…", lambda: self.open_action("reserve")).setEnabled(practice.active)
        menu.addAction("条件で進める…", practice.ask_run).setEnabled(practice.active)
        menu.addAction("取引終了", practice.ask_end).setEnabled(practice.active)
        return menu

    def analyze_selection(self) -> None:
        """選択した範囲に近いテクニカル分析の手法を探して見せる。"""
        if not self.chart.selection or not self.chart.data:
            return
        self.close_analysis()
        first, last = self.chart.selection
        latest = last >= len(self.chart.data) - 1     # 最新の足を含むなら、今後の見通しと同じものを出す
        result = self.practice.analyze_latest(first) if latest \
            else analyze(self.chart.data, first, last, self.practice.averages())
        title = f"{self.current.code} {self.current.name}"
        dialog = self.analysis = AnalysisDialog(result, title, self.chart, self,
                                                 None if self.chart.data.hourly else self.stats,
                                                 forecast="" if latest else None)
        dialog.more.connect(self.practice.toggle_outlook_more)
        if latest:
            self.practice.show_outlook()
        corner = self.mapToGlobal(QtCore.QPoint(self.width() - dialog.width() - 12, 90))
        dialog.move(corner)  # チャートが隠れないように右側へ
        dialog.show()

    def close_analysis(self) -> None:
        if self.analysis is not None:
            self.analysis.close()
            self.analysis = None

    def _pick_selection_color(self) -> None:
        color = QtWidgets.QColorDialog.getColor(
            QtGui.QColor(self.chart.selection_color), self, "選択の色")
        if color.isValid():
            self.set_selection_color(color.name())

    def set_selection_color(self, color: str) -> None:
        self.chart.set_selection_color(color)
        QtCore.QSettings(str(self.db.parent / "window.ini"),
                         QtCore.QSettings.Format.IniFormat).setValue("selection_color", color)

    def _build_symbol_dock(self) -> None:
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("コードか銘柄名で検索")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(lambda: self._select_row(0))
        self.search.installEventFilter(self)

        self.model = SymbolModel()
        self.model.favorites = self.favorites
        self.list = QtWidgets.QTreeView()
        self.list.setModel(self.model)
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setAllColumnsShowFocus(True)
        self.list.setStyleSheet(
            "QTreeView::item:selected{background:#e8e8e8;color:black;"
            "border-top:1px solid black;border-bottom:1px solid black;}")
        header = self.list.header()
        header.setStretchLastSection(False)
        for col, width in enumerate((58, 130, 70, 60, 62, 28)):
            header.resizeSection(col, width)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.moveSection(STAR, 0)  # 星は左端に見せる
        self.list.selectionModel().currentChanged.connect(self._row_changed)
        self.list.clicked.connect(
            lambda i: self.toggle_favorite(self.model.items[i.row()]) if i.column() == STAR else None)

        box = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(4, 4, 4, 4)
        self.stored_only = QtWidgets.QCheckBox("株価を取得済みの銘柄だけ表示")
        self.stored_only.setChecked(self.settings.value("stored_only", "false") == "true")
        self.stored_only.toggled.connect(self._toggle_stored_only)
        self.favorites_only = QtWidgets.QCheckBox("★ お気に入りだけ表示")
        self.favorites_only.setChecked(self.settings.value("favorites_only", "false") == "true")
        self.favorites_only.toggled.connect(self._toggle_favorites_only)
        layout.addWidget(self.search)
        layout.addWidget(self.favorites_only)
        layout.addWidget(self.stored_only)
        layout.addWidget(self.list, 1)
        self.dock = QtWidgets.QDockWidget("銘柄一覧", self)
        self.dock.setObjectName("symbols")  # 配置の保存に使う
        self.dock.setWidget(box)
        box.setMinimumWidth(330)
        self.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, self.dock)
        self.resizeDocks([self.dock], [430], QtCore.Qt.Orientation.Horizontal)

    def _build_practice_dock(self) -> None:
        self.practice_dock = QtWidgets.QDockWidget("練習", self)
        self.practice_dock.setObjectName("practice")
        around = QtWidgets.QScrollArea()     # 文字を大きくしても、窓の高さを押し広げない
        around.setWidgetResizable(True)
        around.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        around.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        around.setWidget(self.practice.panel)
        self.practice_dock.setWidget(around)
        self.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, self.practice_dock)

    def show_practice_dock(self) -> None:
        self.practice_dock.show()
        self.practice_dock.raise_()

    def show_account(self, date: str, cash: str, equity: str) -> None:
        for label, name, value in zip(self.practice_labels, ("練習日", "現金", "総資産"),
                                      (date, cash, equity)):
            label.setText(f"{name}：{value}")

    def settings_dict(self) -> dict:
        """練習のファイルと、ほかのパソコンへ引き継ぐ設定 (インジケータ、描画の設定、画面の配置など)。"""
        def encoded(data: QtCore.QByteArray) -> str:
            return bytes(data.toBase64().data()).decode("ascii")

        chart, practice = self.chart, self.practice
        return {"indicators": [i.to_dict() for i in chart.indicators],
                "selection_color": chart.selection_color, "shape_style": dict(chart.style), "icon": chart.icon,
                "magnet": chart.magnet, "keep_tool": chart.keep_tool,
                "memo_mode": practice.memo_mode, "rule_mode": practice.rule_mode,
                "stored_only": self.stored_only.isChecked(),
                "action_pos": self.action_pos.toTuple(), "draw_pos": self.draw_pos.toTuple(),
                "level_pos": chart.level_pos, "show_stalls": chart.show_stalls, "show_advice": practice.show_advice,
                "geometry": encoded(self.saveGeometry()),
                "layout_version": LAYOUT_VERSION, "layout": encoded(self.saveState(LAYOUT_VERSION))}

    @staticmethod
    def check_settings(data: dict) -> None:
        """apply_settings で読めるかを、画面を変える前に確かめる。"""
        for d in data["indicators"]:
            ind.Indicator.from_dict(d)
        dr.clean_style(data.get("shape_style", {}))
        for name in ("action_pos", "draw_pos"):
            QtCore.QPoint(*data.get(name, (0, 0)))
        float(data.get("level_pos", 0))
        for name in ("geometry", "layout"):
            data.get(name, "").encode("ascii")

    def apply_settings(self, data: dict) -> None:
        """前の版のファイルにない項目は、今のままにする。"""
        self.check_settings(data)
        self.set_indicators([ind.Indicator.from_dict(d) for d in data["indicators"]])
        if QtGui.QColor(data.get("selection_color", "")).isValid():
            self.set_selection_color(data["selection_color"])
        if "shape_style" in data:
            self.chart.style = dr.clean_style(data["shape_style"])
            self.settings.setValue("shape_style", json.dumps(self.chart.style))
        if data.get("icon") in dr.ICONS:
            self._pick_icon(data["icon"])
        for name, check in (("magnet", self.draw_box.magnet), ("keep_tool", self.draw_box.keep),
                            ("stored_only", self.stored_only)):
            if name in data:
                check.setChecked(bool(data[name]))
        self._set_modes(data.get)
        if "action_pos" in data:
            self.action_pos = QtCore.QPoint(*data["action_pos"])
            self.settings.setValue("actions", self.action_pos)
        if "draw_pos" in data:
            self.draw_pos = QtCore.QPoint(*data["draw_pos"])
            self.settings.setValue("draw_box", self.draw_pos)
        if "show_stalls" in data:
            self.set_show_stalls(bool(data["show_stalls"]))
        if "show_advice" in data:
            self.practice.set_show_advice(bool(data["show_advice"]))
        if "level_pos" in data:
            self._keep_level_pos(float(data["level_pos"]))
        if data.get("geometry"):
            self.restoreGeometry(QtCore.QByteArray.fromBase64(data["geometry"].encode("ascii")))
        if data.get("layout_version") == LAYOUT_VERSION:
            self.restoreState(QtCore.QByteArray.fromBase64(data["layout"].encode("ascii")), LAYOUT_VERSION)

    def _set_modes(self, get) -> None:
        """理由メモとルール適合の出し方。get は名前から値を返す関数。"""
        for name, modes in (("memo_mode", MEMO_MODES), ("rule_mode", RULE_MODES)):
            if get(name) in modes:
                setattr(self.practice, name, get(name))
                self.settings.setValue(name, get(name))

    def reset_layout(self) -> None:
        self.restoreState(self._default_layout, LAYOUT_VERSION)
        for dock in (self.info_dock, self.ribbon_dock, self.dock, self.practice_dock):
            dock.setFloating(False)
            dock.show()
        self._default_sizes()
        self._keep_level_pos(LEVEL_POS)

    def _show_help(self, title: str, body: str) -> None:
        QtWidgets.QMessageBox.information(self, title, body)

    # --- インジケータ ---

    def _load_indicators(self) -> List[ind.Indicator]:
        try:
            saved = json.loads(self.indicator_file.read_text(encoding="utf-8"))
            items = [ind.Indicator.from_dict(d) for d in saved]
        except (OSError, ValueError, KeyError, TypeError):
            return ind.defaults()
        if not self.settings.value("zigzag_added", False, type=bool):   # 前の版から使っている人にも、1回だけ出す
            self.settings.setValue("zigzag_added", True)
            if not any(i.key == "zigzag" for i in items):
                items.insert(next((n for n, i in enumerate(items) if i.spec.place == ind.PANE), len(items)),
                             ind.Indicator.new("zigzag"))
        return items

    def set_indicators(self, items: List[ind.Indicator]) -> None:
        before = self.practice.averages()
        self.chart.set_indicators(items)
        if self.practice.averages() != before:    # 分析と見通しは、チャートの移動平均線で計算し直す
            self.close_analysis()
            self.practice.show_outlook()
            self.practice._show_position()
        self.indicator_file.write_text(
            json.dumps([i.to_dict() for i in items], ensure_ascii=False, indent=1), encoding="utf-8")
        self._show_indicator_buttons()

    def _show_indicator_buttons(self) -> None:
        """出ているインジケータのボタンを、押された状態にする。"""
        shown = {i.key for i in self.chart.indicators}
        for key, button in self.indicator_buttons.items():
            button.setChecked(key in shown)

    def toggle_indicator(self, key: str) -> None:
        """出ていれば消し、なければ前に消したときの設定で出す。"""
        items = self.chart.indicators
        shown = [i for i in items if i.key == key]
        if shown:
            self._put_away[key] = shown
            self.set_indicators([i for i in items if i.key != key])
        else:
            self.set_indicators(items + self._put_away.pop(key, [ind.Indicator.new(key)]))

    def add_indicator(self, key: str) -> None:
        new = ind.new_average(self.chart.indicators, key) if key in ind.AVERAGES \
            else ind.Indicator.new(key)
        if new is None:
            self.status.setText(f"移動平均線は合計{ind.MAX_AVERAGES}本までです。")
            QtWidgets.QMessageBox.information(self, "インジケータ", self.status.text())
            return
        self.set_indicators(self.chart.indicators + [new])

    def _edit_indicators(self) -> None:
        dialog = IndicatorDialog(self.chart.indicators, self)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.set_indicators(dialog.items)

    # --- 銘柄 ---

    def reload(self, keep_width: bool = False) -> None:
        """銘柄一覧と、表示中の銘柄のチャートを読み直す。"""
        split = self.practice.match_split()
        self.symbols = self.store.symbols()
        self.model.quotes = self.practice.quotes()
        keep = self.current.symbol if self.current else None
        self._filter(self.search.text())
        if keep is None:
            self._select_row(0)
        else:
            self._show(next((s for s in self.symbols if s.symbol == keep), self.current), keep_width)
            if self.current in self.model.items:
                self._select_row(self.model.items.index(self.current))
        self.date_button.setText("この日まで進む" if self.practice.active else "取引を始める")
        self.practice.refresh()
        self.update_action_box()
        if not self.symbols:
            self.title.setText("まだ株価データがありません。「ファイル」タブの「株価データの更新」から取得できます。")
        if split:
            self.practice.warn(split)

    def _filter(self, text: str) -> None:
        symbols = self.symbols
        if self.stored_only.isChecked():
            stored = self.store.stored()
            symbols = [s for s in symbols if s.symbol in stored]
        if self.favorites_only.isChecked():
            symbols = [s for s in symbols if s.symbol in self.favorites]
        self.model.set_items(search_symbols(symbols, text))
        if self.current in self.model.items:  # 絞り込んでも表示中の銘柄の選択を保つ
            self._select_row(self.model.items.index(self.current))

    def toggle_favorite(self, symbol: Optional[Symbol]) -> None:
        if symbol is None:
            return
        on = self.favorites.toggle(symbol.symbol)
        self.status.setText(f"{symbol.code} {symbol.name} をお気に入り{'に入れました' if on else 'から外しました'}。")
        self._show_star()
        if self.favorites_only.isChecked():
            self._filter(self.search.text())
        self.list.viewport().update()

    def _show_star(self) -> None:
        on = self.current is not None and self.current.symbol in self.favorites
        self.star.setVisible(self.current is not None)
        self.star.setText("★" if on else "☆")
        self.star.setToolTip("お気に入りから外す" if on else "お気に入りに入れる")

    def _toggle_favorites_only(self, on: bool) -> None:
        self.settings.setValue("favorites_only", "true" if on else "false")
        self._filter(self.search.text())
        if on and not self.favorites.symbols:
            self.status.setText("お気に入りはまだありません。銘柄の左の ☆ を押すと入ります。")

    def _toggle_stored_only(self, on: bool) -> None:
        self.settings.setValue("stored_only", "true" if on else "false")
        self._filter(self.search.text())

    def _select_row(self, row: int) -> None:
        if row < self.model.rowCount():
            index = self.model.index(row, 0)
            self.list.setCurrentIndex(index)
            self.list.scrollTo(index)

    def _row_changed(self, index: QtCore.QModelIndex, _previous=None) -> None:
        if not index.isValid() or self.model.items[index.row()] == self.current:
            return
        symbol = self.model.items[index.row()]
        session = self.practice.session
        if session is None or session.symbol == symbol.symbol:
            self._show(symbol)
            return
        # 練習の損益や助言は練習中の銘柄のものなので、チャートだけを別の銘柄にはしない。
        # 一覧の操作が終わってから尋ねる
        self._wanted = symbol
        QtCore.QTimer.singleShot(0, self._switch_symbol)

    def _switch_symbol(self) -> None:
        """練習を開いたまま別の銘柄を選んだとき。練習を離れてよければ切り替え、だめなら選択を戻す。"""
        symbol, self._wanted = self._wanted, None
        if symbol is None:
            return
        if self.documents.leave_for(symbol):
            self.chart.setFocus()
        elif self.current in self.model.items:
            self._select_row(self.model.items.index(self.current))
        else:
            self.list.setCurrentIndex(QtCore.QModelIndex())

    def _show(self, symbol: Symbol, keep_width: bool = False) -> None:
        self.current = symbol
        self.close_analysis()  # チャートが変わると結果と合わなくなる
        self._show_star()
        cutoff = self.practice.cutoff()
        hourly = self.interval == hr.HOUR
        data = ChartData.from_bars(hr.visible(self.store, symbol.symbol, self.interval, cutoff, symbol.kind == "fx"))
        self.chart.limit = cutoff if hr.is_hourly(cutoff) else None
        self.chart.set_shapes(self.shape_book.get(symbol.symbol), symbol.symbol)
        self.chart.set_notes(*self.practice.notes(symbol, data.dates), self.practice.memo_mode)
        self.chart.level = self.practice.break_even(symbol)
        self.title.setText("  ".join(
            t for t in (symbol.code, symbol.name, symbol.market, symbol.sector) if t))
        decimals = price_decimals(symbol, float(data.close[-1])) if data else 1
        self.chart.advice_lines, self.chart.advice_ranges = self.practice.forecast(data, decimals)
        self.chart.advice_zigzag = self.practice.wants_zigzag()
        if data:
            self.chart.set_data(data, decimals, keep_width)
        else:
            self.chart.set_data(None)
        if self.process is None:
            self.status.setText(
                f"{len(data):,}{'本' if hourly else '日分'}（{'練習日' if cutoff else '最新'} {hr.full(data.dates[-1])}）" if data
                else self._no_data(symbol, cutoff))
            hidden = len(self.chart.shapes) - len(self.chart.shown_shapes)
            if data and hidden:
                self.status.setText(f"{self.status.text()}　練習日より先に描いた図形{hidden}個は隠しています")
        self._refresh_current()

    def _no_data(self, symbol: Symbol, cutoff) -> str:
        if self.interval == hr.DAY:
            return "この銘柄の株価データはまだありません"
        if cutoff and self.store.last_hour(symbol.symbol):
            return "この練習日には、まだ1時間足がありません。1時間足は直近の約3年分だけです。「日足」なら見られます。"
        return "この銘柄の1時間足はまだありません。「株価データの更新」で「1時間足も取得する」に印を付けると取得できます。"

    def eventFilter(self, obj, event) -> bool:
        if (obj is self.search and event.type() == QtCore.QEvent.Type.KeyPress
                and event.key() == QtCore.Qt.Key.Key_Down):
            self.list.setFocus()
            if not self.list.currentIndex().isValid():
                self._select_row(0)
            return True
        return super().eventFilter(obj, event)

    # --- データ更新 ---
    # 時間がかかり、待ち時間の途中でも止められる必要があるので別プロセスで動かす。

    def _new_process(self) -> QtCore.QProcess:
        p = QtCore.QProcess(self)
        env = QtCore.QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUTF8", "1")
        p.setProcessEnvironment(env)
        p.setWorkingDirectory(str(ROOT))
        p.setProcessChannelMode(QtCore.QProcess.ProcessChannelMode.MergedChannels)
        return p

    def needs_refresh(self, symbol: Symbol) -> bool:
        return self._old(self.store.last_date(symbol.symbol))

    @staticmethod
    def _old(last: Optional[dt.date]) -> bool:
        return last is None or last < last_weekday_before(dt.datetime.now(JST).date())

    def _refresh_current(self) -> None:
        """表示中の銘柄が古ければ、その銘柄だけ取得する。1回の起動で、銘柄と足の種類ごとに1度。

        練習中は株価を変えない。ただし、まだない1時間足を見ようとしたときは、1時間足だけを取る。
        """
        s = self.current
        if not self.auto_refresh or s is None:
            return
        hour = self.store.last_hour(s.symbol)
        wanted = self.interval == hr.HOUR
        if self.practice.session is not None:
            needed, options = wanted and hour is None, ["--hourly-only"]
        else:
            needed = self.needs_refresh(s) or (wanted and self._old(hour.date() if hour else None))
            options = ["--hourly"] if wanted or hour else []
        key = s.symbol + (self.interval if wanted else "")
        if self.process is not None or self.refresher is not None or key in self._refreshed or not needed:
            return
        self._refreshed.add(key)
        self.refresher = p = self._new_process()
        p.finished.connect(lambda code, _status=None, sym=s.symbol: self._refresh_finished(sym, code))
        self.status.setText(f"{s.code} の1時間足を取得しています…" if wanted and hour is None
                            else f"{s.code} を最新にしています…")
        p.start(*command(["-m", "kabutrainer", "--db", str(self.db),
                          "update", "--skip-list", "--symbols", s.symbol, *options]))

    def _refresh_finished(self, symbol: str, code: int) -> None:
        if self.refresher is not None:
            self.refresher.deleteLater()
            self.refresher = None
        self.model.quotes = self.practice.quotes()
        self.list.viewport().update()
        session = self.practice.session
        if self.practice.active and session.symbol == symbol:
            self.reload(keep_width=True)     # 株式分割で株価が直されていれば、練習の記録も合わせる
        if self.current and self.current.symbol == symbol:
            self._show(self.current)
            if code != 0:
                self.status.setText("この銘柄を最新にできませんでした。保存済みのデータを表示しています。" if self.chart.data
                                    else "この銘柄のデータを取得できませんでした。接続を確認してください。")
            elif not self.chart.data and self.interval == hr.HOUR and not self.store.last_hour(symbol):
                self.status.setText("Yahoo Finance に、この銘柄の1時間足はありませんでした。")
        else:
            self._refresh_current()  # 待っている間に別の銘柄を開いた

    def _toggle_update(self) -> None:
        if self.process is None:
            self.ask_fetch()
        else:
            self.stop_update()

    def ask_fetch(self) -> None:
        """取得する銘柄を選んでもらい、取得を始める。"""
        try:
            choice = json.loads(self.settings.value("fetch_choice") or "{}")
        except (TypeError, ValueError):
            choice = {}
        dialog = self.fetch_dialog = FetchDialog(
            self.store.symbols(), self.store.stored(), choice if isinstance(choice, dict) else {}, self)
        if not dialog.ready:
            self._load_list()
        accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
        self.fetch_dialog = None
        self._stop_list()
        if accepted:
            self.settings.setValue("fetch_choice", json.dumps(dialog.choice(), ensure_ascii=False))
            self.start_update(["-m", "kabutrainer", "--db", str(self.db), "update", "--machine",
                               *dialog.arguments()])
        dialog.deleteLater()

    def _load_list(self) -> None:
        """業種や銘柄で選べるように、銘柄一覧だけを先に取る。"""
        p = self.lister = self._new_process()
        p.finished.connect(lambda *_: self._list_loaded())
        p.errorOccurred.connect(lambda e: self._list_loaded()
                                if e == QtCore.QProcess.ProcessError.FailedToStart else None)
        p.start(*command(["-m", "kabutrainer", "--db", str(self.db), "update", "--list-only"]))

    def _list_loaded(self) -> None:
        if self.lister is None:
            return
        self.lister.deleteLater()
        self.lister = None
        if self.fetch_dialog is not None:
            self.fetch_dialog.set_symbols(self.store.symbols(), loading=False)

    def _stop_list(self) -> None:
        if self.lister is not None:
            p, self.lister = self.lister, None
            p.blockSignals(True)
            p.kill()
            p.waitForFinished(3000)
            p.deleteLater()

    def start_stats(self) -> None:
        """「分析」に出す手法の成績を、今の株価データで集計し直す。"""
        if self.process is not None:
            self.status.setText("データの更新が終わってから、もう一度押してください。")
            return
        self.start_update(["-m", "kabutrainer", "--db", str(self.db), "stats", "--machine"],
                          "手法の成績を集計しています…")

    def start_update(self, args: List[str], message: str = "データを更新しています…") -> None:
        p = self._new_process()
        p.readyReadStandardOutput.connect(self._read_progress)
        p.finished.connect(self._update_finished)
        p.errorOccurred.connect(self._update_error)
        self.process = p
        self._stopping = False
        self._last_line = ""
        self._started = time.monotonic()
        self._first_fetch = not self.store.stored()
        self._unit = "件" if "--hourly" in args else "銘柄"  # 1時間足は、日足とは別に数える
        self._show_progress(0, 0)
        self.update_button.setText("更新を止める")
        self.status.setText(message)
        p.start(*command(args))

    def stop_update(self) -> None:
        # 銘柄ごとに保存しているので、途中で止めても次回続きから始められる
        if self.process is not None:
            self._stopping = True
            self.process.kill()

    def _read_progress(self) -> None:
        while self.process is not None and self.process.canReadLine():
            line = bytes(self.process.readLine().data()).decode("utf-8", "replace").strip()
            if line.startswith("PROGRESS "):
                done, total = map(int, line.split()[1:])
                self._show_progress(done, total)
            elif line:
                self._last_line = line
                self.status.setText(f"更新中: {line}")

    def _show_progress(self, done: int, total: int) -> None:
        self.progress.show()
        self.progress_text.show()
        if not total:  # 一覧の取得など、まだ数が分からない間
            self.progress.setValue(0)
            self.progress_text.setText("準備中")
            return
        percent = done * 100 // total
        self.progress.setValue(percent)
        text = f"{percent}%（{done:,}/{total:,}{self._unit}）"
        if done < total and done >= 3:
            spent = time.monotonic() - self._started
            text += f"　残り{duration(spent / done * (total - done))}"
        self.progress_text.setText(text)
        if done % 20 == 0 or done == total or (self._first_fetch and not self.chart.data):
            self._show_arrived()

    def _show_arrived(self) -> None:
        """取得できた銘柄から、待たずに使えるようにする。"""
        if not self.symbols:
            self.symbols = self.store.symbols()
        self.model.quotes = self.practice.quotes()
        self._filter(self.search.text())
        self.list.viewport().update()
        if self._first_fetch and not self.chart.data and self.model.quotes:
            if self.current is None or self.current.symbol not in self.model.quotes:
                # まだ何も見ていなければ、最初に届いた銘柄を開く
                self.current = next(s for s in self.symbols if s.symbol in self.model.quotes)
            self._show(self.current)
            self._filter(self.search.text())

    def _update_error(self, error: QtCore.QProcess.ProcessError) -> None:
        if error == QtCore.QProcess.ProcessError.FailedToStart:  # このときは finished が来ない
            self._end_update("データ更新を始められませんでした。")

    def _update_finished(self, code: int, _status=None) -> None:
        self._read_progress()
        if self._stopping:
            self._end_update("更新を止めました。次に更新すると続きから始めます。")
        elif code == 0:
            self._end_update("更新が終わりました。")
        else:
            self._end_update(f"更新が途中で止まりました: {self._last_line}")

    def _end_update(self, message: str) -> None:
        if self.process is not None:
            self.process.deleteLater()
            self.process = None
        self.progress.hide()
        self.progress_text.hide()
        self.update_button.setText("株価データの更新")
        self.stats = PatternStats.load(self.db.parent)
        self.reload()
        latest = self.store.latest_date()
        self.status.setText(message + (f"（最新 {latest:%Y/%m/%d}）" if latest else ""))

    def start_up(self) -> None:
        """起動した直後。株価データがなければ取得の案内、あれば練習の選択。"""
        if self.process is None and not self.store.stored():
            self.ask_fetch()
        else:
            self.documents.start()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self.file_mode and not self.documents.may_close():
            event.ignore()
            return
        for name in ("process", "refresher", "lister"):
            p = getattr(self, name)
            if p is not None:
                setattr(self, name, None)
                p.blockSignals(True)
                p.kill()
                p.waitForFinished(3000)
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("state", self.saveState(LAYOUT_VERSION))
        self.settings.sync()
        self.store.close()
        super().closeEvent(event)


def tell_unsaved(window: QtWidgets.QWidget, usual=sys.__excepthook__):
    """書き込めなかった誤りを、画面で1回だけ知らせる処理。ほかの誤りは、これまでどおり記録に出す。"""
    told = []

    def hook(kind, error, trace) -> None:
        usual(kind, error, trace)
        if issubclass(kind, OSError) and not told:
            told.append(error)
            QtWidgets.QMessageBox.warning(
                window, APP_TITLE, "今の変更を保存できませんでした。このまま閉じると、残らないことがあります。\n"
                f"ディスクの空きと、データのフォルダに書き込めるかを確かめてください。\n{error}")

    return hook


def run(db: Path) -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName(APP_TITLE)
    icon = Path(__file__).resolve().parents[1] / "assets" / "app_icon.png"
    if icon.exists():
        app.setWindowIcon(QtGui.QIcon(str(icon)))  # Dock・タスクバー・ウィンドウのアイコン
    lock = QtCore.QLockFile(str(db.parent / "app.lock"))
    lock.setStaleLockTime(0)        # 時間では外さない。前回が異常終了していれば、Qt が見分けて外す
    locked = lock.tryLock(300)
    if not locked and not lock.getLockInfo()[0] and lock.removeStaleLockFile():
        locked = lock.tryLock(300)  # 電源が切れたなどで中身のない鍵。使っているアプリはない
    if not locked and lock.error() == QtCore.QLockFile.LockError.LockFailedError:
        QtWidgets.QMessageBox.information(
            None, APP_TITLE, f"{APP_TITLE} は、すでに開いています。\n"
            "2つ同時に使うと、練習の記録が古いほうで上書きされるため、1つだけ開けるようにしています。")
        return 0
    window = MainWindow(db, auto_refresh=True)
    window.file_mode = True
    sys.excepthook = tell_unsaved(window)
    window.show()
    QtCore.QTimer.singleShot(300, window.start_up)
    return app.exec()
