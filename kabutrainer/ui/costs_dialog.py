"""手数料・税金・信用取引・為替のスプレッドの設定。"""
from __future__ import annotations

from PySide6 import QtWidgets

from ..data import universe
from ..practice import FEE_PRESETS, Costs, usable_tier


class CostsDialog(QtWidgets.QDialog):
    def __init__(self, costs: Costs, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("手数料と税金、信用取引、FXのスプレッド")
        self.resize(520, 700)
        self.preset = QtWidgets.QComboBox()
        self.preset.addItem("（今の表のまま）")
        self.preset.addItems(list(FEE_PRESETS))
        self.preset.currentTextChanged.connect(self._use_preset)
        self.table = QtWidgets.QPlainTextEdit()
        self.table.setPlainText(self._format(costs.tiers))
        self.tax = QtWidgets.QCheckBox("利益に税金をかける")
        self.tax.setChecked(costs.tax)
        self.tax_rate = QtWidgets.QDoubleSpinBox()
        self.tax_rate.setDecimals(3)
        self.tax_rate.setRange(0, 60)
        self.tax_rate.setSuffix(" %")
        self.tax_rate.setValue(costs.tax_rate)
        form = QtWidgets.QFormLayout()
        form.addRow("手数料の参考値", self.preset)
        form.addRow(QtWidgets.QLabel("株の手数料（1行に「代金の上限,手数料」。空なら無料）"))
        form.addRow(self.table)
        form.addRow(self.tax)
        form.addRow("税率", self.tax_rate)
        form.addRow(QtWidgets.QLabel("株の信用取引（大手ネット証券の制度信用の標準的な値）"))
        self.margin = {}
        for key, label, suffix, top, decimals in (
                ("margin_rate", "委託保証金率", " %", 100, 1), ("margin_min", "最低の保証金", " 円", 100_000_000, 0),
                ("margin_keep", "最低の保証金維持率（下回ると追証）", " %", 100, 1),
                ("buy_interest", "信用買いの買方金利（年）", " %", 30, 2),
                ("short_fee", "信用売りの貸株料（年）", " %", 30, 2)):
            box = QtWidgets.QDoubleSpinBox()
            box.setDecimals(decimals)
            box.setRange(1 if key == "margin_rate" else 0, top)
            box.setSuffix(suffix)
            box.setGroupSeparatorShown(True)
            box.setValue(getattr(costs, key))
            form.addRow(label, box)
            self.margin[key] = box
        self.spreads = {}
        for symbol, code, _name in universe.FX_PAIRS:
            box = QtWidgets.QDoubleSpinBox()
            box.setDecimals(1)
            box.setRange(0, 100)
            box.setSuffix(" 銭" if symbol.endswith("JPY=X") else " pips")
            box.setValue(costs.spreads.get(symbol, 0.0))
            form.addRow(f"{code} のスプレッド", box)
            self.spreads[symbol] = box
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("キャンセル")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.result_costs = costs

    @staticmethod
    def _format(tiers) -> str:
        return "\n".join(f"{int(limit)},{int(fee)}" for limit, fee in tiers)

    def _use_preset(self, name: str) -> None:
        if name in FEE_PRESETS:
            self.table.setPlainText(self._format(FEE_PRESETS[name]))

    def _accept(self) -> None:
        try:
            tiers = sorted(
                [float(v) for v in line.split(",", 1)]
                for line in self.table.toPlainText().splitlines() if line.strip())
            if any(len(t) != 2 or not usable_tier(*t) for t in tiers):
                raise ValueError
        except ValueError:
            QtWidgets.QMessageBox.warning(
                self, "手数料", "1行に「代金の上限,手数料」の形で、0以上の数字を入れてください。")
            return
        self.result_costs = Costs(tiers, self.tax.isChecked(), self.tax_rate.value(),
                                  {s: b.value() for s, b in self.spreads.items() if b.value()},
                                  **{k: b.value() for k, b in self.margin.items()})
        self.accept()
