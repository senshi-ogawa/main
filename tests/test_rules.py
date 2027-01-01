"""取引ルールの判定、コツ帳、画面からの操作のテスト。"""
from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from test_practice import TestPracticeScreen, bars, session  # QT_QPA_PLATFORM もここで決まる

from PySide6 import QtWidgets

from kabutrainer import practice as pr
from kabutrainer import rules as rl
from kabutrainer.ui.notes_dialog import NotesDialog
from kabutrainer.ui.rules_dialog import RulesDialog


def judge(opens, orders, *rules, cash=1_000_000):
    s, b, costs = session(cash=cash), bars(opens), pr.Costs()
    for order in orders[:-1]:
        s.advance(b, order, "", costs)
    return pr.judge(s, b[:len(orders)], costs, rl.Rulebook(rules=list(rules)), orders[-1])


def last(result):
    return result[max(result)]


class TestRules(unittest.TestCase):
    def test_buy_only_above_average(self):
        rule = rl.Rule("buy_only", "close", 0, "gt", "sma", 3)
        self.assertEqual(last(judge([100, 101, 102], [0, 0, 100], rule)), [])
        self.assertEqual(last(judge([102, 101, 100], [0, 0, 100], rule)), [rule.text])
        # 日数が足りないうちは判定しない
        self.assertEqual(last(judge([102, 101], [0, 100], rule)), [])

    def test_must_sell_on_loss_also_when_doing_nothing(self):
        rule = rl.Rule("must_sell", "loss", 0, "gt", "number", 5)
        result = judge([100, 100, 90], [100, 0, 0], rule)
        self.assertEqual([bool(v) for v in result.values()], [False, False, True])
        self.assertEqual(last(judge([100, 100, 90], [100, 0, -100], rule)), [])

    def test_cross_and_buy_ratio(self):
        cross = rl.Rule("no_buy", "close", 0, "cross_up", "number", 105)
        self.assertEqual(last(judge([100, 110], [0, 100], cross)), [cross.text])
        self.assertEqual(last(judge([100, 110, 120], [0, 0, 100], cross)), [])
        ratio = rl.Rule("max_buy", right_n=30)
        self.assertEqual(last(judge([100], [100], ratio, cash=100_000)), [])
        self.assertEqual(last(judge([100], [400], ratio, cash=100_000)), [ratio.text])

    def test_every_operand_can_be_evaluated_and_disabled_rules_are_ignored(self):
        opens = [100 + (i % 7) * 3 for i in range(120)]
        rules = [rl.Rule("no_buy", key, default, "ge", "number", -1e9)
                 for key, (_label, _unit, default) in rl.OPERANDS.items() if key not in ("loss", "gain", *rl.STALL)]  # もみ合いの線は、停滞していないと値がない
        self.assertEqual(len(last(judge(opens, [0] * 119 + [100], *rules))), len(rules))
        off = rl.Rule("no_buy", right_n=0, enabled=False)
        self.assertEqual(judge(opens[:2], [0, 100], off), {})

    def test_save_load_merge_and_export(self):
        book = rl.Rulebook("決算前は買わない", [rl.Rule("max_buy", right_n=30)],
                           [rl.Note("損切り", "早めに", "5%で切る")])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rulebook.json"
            rl.save_rulebook(path, book)
            self.assertEqual(rl.load_rulebook(path), book)
            path.write_text("{こわれた", encoding="utf-8")
            self.assertEqual(rl.load_rulebook(path), rl.Rulebook())
            self.assertTrue(path.with_suffix(".broken").exists())
        other = rl.Rulebook()
        other.merge(book)
        other.merge(book)
        self.assertEqual(other, book)
        s, b = session(cash=10_000), bars([100, 100, 100])
        s.advance(b, 100, "", pr.Costs())
        text = pr.export_text(s, b, pr.Costs(), book, with_notes=True)
        for part in ("## 自分の取引ルール", "決算前は買わない", "ルール外: 1回の買いは現金の30%まで",
                     "評価の観点", "### 早めに"):
            self.assertIn(part, text)
        self.assertNotIn("評価の観点", pr.export_text(s, b, pr.Costs(), book))


class TestRulesScreen(TestPracticeScreen):
    def test_order_shows_rule_result_and_history_column(self):
        self.start()
        practice, panel = self.win.practice, self.win.practice.panel
        practice.book.rules = [rl.Rule("no_buy", "close", 0, "gt", "number", 0)]
        practice.save_book()
        self.assertEqual(panel.rule_label.text(), "")
        practice.add_order(1)
        self.assertTrue(panel.rule_label.text().startswith("ルール外："))
        practice.next_day()
        self.assertEqual(panel.history.topLevelItem(0).text(4), "ルール外")
        practice.cycle_rule_mode()
        self.assertEqual(panel.history.topLevelItem(0).text(4), "✕")
        practice.cycle_rule_mode()
        self.assertTrue(panel.history.isColumnHidden(4))
        practice.book.rules = []  # ルールを消すと過去の判定も消える
        practice.cycle_rule_mode()
        self.assertTrue(panel.history.isColumnHidden(4))

    def test_record_file_carries_rules_and_notes(self):
        self.start()
        practice = self.win.practice
        practice.book.notes = [rl.Note("心構え", "焦らない")]
        record = Path(self.tmp.name) / "r.json"
        record.write_text(json.dumps({**practice.session.to_dict(),
                                      "rulebook": practice.book.to_dict()}), encoding="utf-8")
        practice.book = rl.Rulebook()
        self.assertEqual(practice.import_records(record, lambda s: True), 1)
        self.assertEqual(practice.book.notes[0].title, "焦らない")

    def test_dialogs(self):
        dialog = RulesDialog(self.win.practice.book)
        for i in range(dialog.kind.count()):
            dialog.kind.setCurrentIndex(i)
            dialog.add_rule()
        self.assertEqual(len(dialog.rules), len(rl.KINDS))
        dialog.list.item(0).setCheckState(__import__("PySide6").QtCore.Qt.CheckState.Unchecked)
        self.assertFalse(dialog.rules[0].enabled)
        dialog.list.setCurrentRow(0)
        dialog.remove_rule()
        self.assertEqual(len(dialog.rules), len(rl.KINDS) - 1)
        notes = NotesDialog([])
        notes.add_note()
        notes.title.setText("押し目")
        notes.body.setPlainText("待つ")
        notes.theme.setCurrentText("自作テーマ")
        notes.add_note()
        notes.search.setText("押し目")
        self.assertEqual(notes.list.count(), 1)
        self.assertEqual((notes.current().theme, notes.current().body), ("自作テーマ", "待つ"))
        notes.remove_current()
        self.assertEqual(len(notes.notes), 1)


# 画面の土台だけを借りる。練習側のテストを二重に走らせない
for _name in [n for n in dir(TestPracticeScreen) if n.startswith("test_")]:
    if _name not in TestRulesScreen.__dict__:
        setattr(TestRulesScreen, _name, None)
del TestPracticeScreen


if __name__ == "__main__":
    unittest.main()
