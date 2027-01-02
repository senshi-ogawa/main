"""分析で出た手法を、「今後の見通し」の根拠にまとめる。画面 (Qt) には依存しない。

ローソク足の並びと移動平均線の並びを核とし、次に過去の節目、最後にその他の指標を見る (SHARES)。

手法を2つに分けて見る。流れを見る手法（移動平均線、トレンド、チャートの形など）は、期間を通した向きの根拠にする。
行きすぎや折り返しを見る手法（RSI、ローソク足など）は、目先の動きの根拠にする。
流れが上で目先が下なら「下げてから上がる」、その逆なら「上げてから下がる」の根拠になる。
"""
from __future__ import annotations

from typing import Dict, List, NamedTuple, Sequence, Tuple

from . import lineup
from .analysis import AVERAGE, CANDLE, DOWN, FLAT, LEVEL, UP, Finding
from .technique import MINE as OWN

UPWARD, DIP, SIDE, SPIKE, DOWNWARD = range(5)   # outlook.SCENARIOS の番号

CANDLES, AVERAGES, LEVELS, OTHERS, MINE = range(5)   # 見る順。初めの2つが核
TIERS = ("ローソク足の並び", "移動平均線の並び", "節目", "その他の指標", "登録した手法")
SHARES = (0.3, 0.3, 0.2, 0.2, 0.2)   # それぞれの重さの上限。核の2つがいつも最も重い

# (手法の名前の初め, 目先を見る手法か, 上向きの理由, 下向きの理由, どちらでもないときの理由)
_TABLE: Tuple[Tuple[str, bool, str, str, str], ...] = (
    (lineup.RISING, True, "3本続けて、高値も安値も上がっている", "", ""),
    (lineup.FALLING, True, "", "3本続けて、高値も安値も下がっている", ""),
    (lineup.STRONG, True, "この5本は、上げの方が大きい", "", ""),
    (lineup.WEAK, True, "", "この5本は、下げの方が大きい", ""),
    (lineup.MIXED, True, "", "", "この5本は、上げと下げが打ち消し合っている"),
    (lineup.FLOW, False, "", "", ""),
    (lineup.NEAR, True, "", "", ""),      # 線の名前が要るので、読み方をそのまま使う
    ("移動平均線の上抜け", False, "終値が平均線を上に抜けた", "", ""),
    ("移動平均線の下抜け", False, "", "終値が平均線を下に抜けた", ""),
    ("ダブルボトム", False, "同じ安値で2回下げ止まった", "", ""),
    ("ダブルトップ", False, "", "同じ高値で2回止められた", ""),
    ("トリプルボトム", False, "同じ安値で3回下げ止まった", "", ""),
    ("トリプルトップ", False, "", "同じ高値で3回止められた", ""),
    ("三尊", False, "", "3つの山で天井の形になっている", ""),
    ("逆三尊", False, "3つの谷で底の形になっている", "", ""),
    ("ボックス相場", False, "", "", "決まった値幅の中を行き来している"),
    ("上昇三角形", False, "安値が切り上がり、上値を試している", "", ""),
    ("下降三角形", False, "", "高値が切り下がり、下値を試している", ""),
    ("三角もち合い", False, "", "", "値幅が狭まり、まだどちらにも抜けていない"),
    ("拡大形", False, "", "", "値幅が広がり、方向が定まっていない"),
    ("上昇ウェッジ", False, "", "上がりながら値幅が狭まり、勢いが弱い", ""),
    ("下降ウェッジ", False, "下がりながら値幅が狭まり、売りが弱い", "", ""),
    ("上昇チャネル", False, "高値と安値がそろって切り上がっている", "", ""),
    ("下降チャネル", False, "", "高値と安値がそろって切り下がっている", ""),
    ("ソーサーボトム", False, "時間をかけて丸い底を作っている", "", ""),
    ("ソーサートップ", False, "", "時間をかけて丸い天井を作っている", ""),
    ("上昇トレンド", False, "期間を通して上向きの流れが続いている", "", ""),
    ("下降トレンド", False, "", "期間を通して下向きの流れが続いている", ""),
    ("ゴールデンクロス", False, "短い平均線が長い平均線を上に抜けた", "", ""),
    ("デッドクロス", False, "", "短い平均線が長い平均線を下に抜けた", ""),
    ("パーフェクトオーダー", False, "短期・中期・長期の平均線が上向きの順に並んでいる",
     "短期・中期・長期の平均線が下向きの順に並んでいる", ""),
    ("移動平均線からの離れすぎ", True, "平均線から下に離れすぎ、戻りやすい", "平均線から上に離れすぎ、戻りやすい", ""),
    ("一目均衡表の三役", False, "値段が雲の上にあり、買いの条件がそろってきた", "値段が雲の下にあり、売りの条件がそろってきた", ""),
    ("RSIの", True, "売られすぎの水準で、反発しやすい", "買われすぎの水準で、一服しやすい", ""),
    ("弱気のダイバージェンス", True, "", "高値を更新したのに、勢いがついてきていない", ""),
    ("強気のダイバージェンス", True, "安値を更新したのに、売りの勢いが弱まっている", "", ""),
    ("MACDの", False, "勢いを示す線が上向きに変わった", "勢いを示す線が下向きに変わった", ""),
    ("ボリンジャーバンドのスクイーズ", False, "", "", "値動きが小さくなり、力をためている"),
    ("バンドウォーク", False, "バンドの上側に沿って上げ続けている", "バンドの下側に沿って下げ続けている", ""),
    ("ボリンジャーバンドの", True, "ふだんの範囲の下の端まで下げ、戻りやすい", "ふだんの範囲の上の端まで上げ、戻りやすい", ""),
    ("大陽線", False, "ふだんより大きく上げ、買いの勢いが強い", "", ""),
    ("大陰線", False, "", "ふだんより大きく下げ、売りの勢いが強い", ""),
    ("十字線", True, "下げた後に、売りと買いが釣り合った", "上げた後に、売りと買いが釣り合った", "売りと買いが釣り合っている"),
    ("カラカサ", True, "下げた後の長い下ひげで、買いが入った", "", ""),
    ("首つり線", True, "", "上げた後の長い下ひげで、売りが出始めた", ""),
    ("流れ星", True, "", "上げた後の長い上ひげで、上で売られた", ""),
    ("逆ハンマー", True, "下げた後の長い上ひげで、買いが試された", "", ""),
    ("陽の包み足", True, "前の日の下げを、大きな上げが包んだ", "", ""),
    ("陰の包み足", True, "", "前の日の上げを、大きな下げが包んだ", ""),
    ("はらみ足", True, "大きな下げの後、売りの勢いが止まった", "大きな上げの後、買いの勢いが止まった", ""),
    ("明けの明星", True, "下げの後に3本の足で底の形が出た", "", ""),
    ("宵の明星", True, "", "上げの後に3本の足で天井の形が出た", ""),
    ("赤三兵", False, "陽線が3本続けて伸びた", "", ""),
    ("黒三兵", False, "", "陰線が3本続けて伸びた", ""),
    ("窓開け", False, "前の日の値段から上に離れて始まった", "前の日の値段から下に離れて始まった", ""),
    ("フィボナッチ", False, "上げた分の一部を戻し、押し目の水準にいる", "下げた分の一部を戻し、戻り売りの水準にいる", ""),
    ("終値の連続上昇", True, "", "上げが長く続き、一時的な押し目がやや出やすい（日数そのものに根拠はない）", ""),
    ("終値の連続下落", True, "下げが長く続き、一時的な戻りがやや出やすい（日数そのものに根拠はない）", "", ""),
    ("20日高値", False, "この20日の高値を試すか、抜けたところにいる", "", ""),
    ("20日安値", False, "", "この20日の安値を試すか、割ったところにいる", ""),
    ("出来高の急増", False, "売買が急に増えた日に、値段が上がった", "売買が急に増えた日に、値段が下がった", ""),
    ("エリオット波動（上げの第2波", False, "第1波の後の戻りで、次は第3波の上げが来やすい", "", ""),
    ("エリオット波動（下げの第2波", False, "", "第1波の後の戻りで、次は第3波の下げが来やすい", ""),
    ("エリオット波動（上げの第3波", False, "最も伸びやすい第3波の上げの途中にいる", "", ""),
    ("エリオット波動（下げの第3波", False, "", "最も伸びやすい第3波の下げの途中にいる", ""),
    ("エリオット波動（上げの第4波", False, "第4波の戻りで、次は第5波の上げが来やすい", "", ""),
    ("エリオット波動（下げの第4波", False, "", "第4波の戻りで、次は第5波の下げが来やすい", ""),
    ("エリオット波動（上げの第5波", True, "", "上げの5つの波がそろい、調整の下げが来やすい", ""),
    ("エリオット波動（下げの第5波", True, "下げの5つの波がそろい、調整の上げが来やすい", "", ""),
    ("エリオット波動（上げの後のC波", True, "上げの後の調整の最後の波で、終わると上げに戻りやすい", "", ""),
    ("エリオット波動（下げの後のC波", True, "", "下げの後の調整の最後の波で、終わると下げに戻りやすい", ""),
    ("グランビルの法則 買い①", False, "平均線が上向きに変わり、終値が線を上に抜けた", "", ""),
    ("グランビルの法則 買い②", False, "上向きの平均線を一度割ったが、上に戻った", "", ""),
    ("グランビルの法則 買い③", False, "上向きの平均線まで下げたが、割らずに離れた", "", ""),
    ("グランビルの法則 買い④", True, "下向きの平均線から下に離れすぎ、戻りやすい", "", ""),
    ("グランビルの法則 売り①", False, "", "平均線が下向きに変わり、終値が線を下に抜けた", ""),
    ("グランビルの法則 売り②", False, "", "下向きの平均線を一度超えたが、下に戻った", ""),
    ("グランビルの法則 売り③", False, "", "下向きの平均線まで上げたが、超えずに離れた", ""),
    ("グランビルの法則 売り④", True, "", "上向きの平均線から上に離れすぎ、戻りやすい", ""),
)


class Reason(NamedTuple):
    name: str           # 手法の名前
    why: str            # 短い理由
    direction: int
    near: bool          # 目先を見る手法か
    weight: float       # 重さ。近さと、どの並び・指標か (SHARES) で決まる
    tier: int           # TIERS の番号


def _row(name: str):
    return next((r for r in _TABLE if name.startswith(r[0])), None)


def tier(f: Finding) -> int:
    if f.category == OWN:
        return MINE
    if f.category == CANDLE:
        return CANDLES
    if f.category == AVERAGE and not f.name.startswith("一目"):
        return AVERAGES
    return LEVELS if f.category == LEVEL and not f.name.startswith("出来高") else OTHERS


def reasons(findings: Sequence[Finding]) -> List[Reason]:
    """手法ごとの根拠。核になるものから、重い順。

    似た手法を何度も数えないよう、同じ分類・同じ向きの2つ目は半分、3つ目は3分の1にする。
    そのうえで、ローソク足・移動平均線・節目・その他の合計が、それぞれ SHARES を超えないようにする。
    """
    seen: Dict[tuple, int] = {}
    sums = [0.0] * len(TIERS)
    out = []
    for f in sorted(findings, key=lambda f: -f.score):
        row = _row(f.name)
        near = bool(row and row[1])
        why = row[{UP: 2, DOWN: 3, FLAT: 4}[f.direction]] if row else ""
        if f.name in (lineup.ABOVE, lineup.BELOW):      # 回数と値段が要るので、読み方をそのまま使う
            near, why = True, f.reading.rstrip("。").replace(f"{f.name} ", "", 1)
        if f.category == OWN:                           # 読み込んだ手法は、technique.findings が決めた見方を使う
            near, why = bool(getattr(f, "near", False)), f.reading.rstrip("。")
        group = (f.category, f.direction, near)
        seen[group] = seen.get(group, 0) + 1
        weight, t = f.score / 100 / seen[group], tier(f)
        sums[t] += weight
        out.append(Reason(f.name, why or f.reading.split("。")[0], f.direction, near, weight, t))
    out = [r._replace(weight=r.weight * SHARES[r.tier] / max(1.0, sums[r.tier])) for r in out]
    return sorted(out, key=lambda r: (r.tier, not r.name.startswith(lineup.NOW), -r.weight))   # 何日か前の形より、今の並びを先に


def _total(items: Sequence[Reason], direction: int, near: bool) -> float:
    return sum(r.weight for r in items if r.direction == direction and r.near == near)


def support(items: Sequence[Reason]) -> List[float]:
    """手法が、5通りの進み方をそれぞれどれだけ支えているか。合計1。根拠がなければすべて同じ。"""
    up, down = (_total(items, d, False) for d in (UP, DOWN))
    near_up, near_down = (_total(items, d, True) for d in (UP, DOWN))
    flat = sum(r.weight for r in items if r.direction == FLAT)
    points = [0.0] * 5
    points[UPWARD] = up + 0.7 * near_up
    points[DOWNWARD] = down + 0.7 * near_down
    points[SIDE] = flat + min(up, down)          # 上向きと下向きが打ち消し合う
    points[DIP] = 2 * min(up, near_down)
    points[SPIKE] = 2 * min(down, near_up)
    total = sum(points)
    return [p / total for p in points] if total else [0.2] * 5


def backing(items: Sequence[Reason], kind: int) -> List[Reason]:
    """その進み方の根拠になる手法。核になるものから順に、多すぎないように選ぶ。"""
    def pick(direction: int, near: bool) -> List[Reason]:
        return [r for r in items if r.direction == direction and r.near == near]

    if kind in (UPWARD, DOWNWARD):
        side = UP if kind == UPWARD else DOWN
        most = (1, 2, 1, 2, 2)
        return [r for t, n in enumerate(most) for r in
                [r for r in items if r.direction == side and r.tier == t][:n]]
    if kind in (DIP, SPIKE):      # 流れと目先の両方がそろって、初めて根拠になる
        side = UP if kind == DIP else DOWN
        main, near = pick(side, False), pick(-side, True)
        return main[:1] + near[:2] if main and near else []
    main_up, main_down = pick(UP, False), pick(DOWN, False)
    flat = [r for r in items if r.direction == FLAT][:3]
    return flat or (main_up[:1] + main_down[:1] if main_up and main_down else [])
