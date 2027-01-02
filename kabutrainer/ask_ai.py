"""チャートの画像と一緒にAIへ渡す質問文を作る。画面 (Qt) には依存しない。"""
from __future__ import annotations

from typing import Optional, Sequence

from . import stall
from .chart_data import ChartData
from .hourly import full, words
from .position import price_text
from .practice import Costs, Session
from .rules import Method

BARS = 60  # 数字で付ける日数

RULES = """- 画像で確かめられることと、あなたの解釈を分けて書いてください。
- 下に数字がある場合は、画像の読み取りより数字を優先してください。
- 読み取れないことは「分からない」と書いてください。
- 銘柄や時期に心当たりがあっても、その後に実際にどう動いたかは答えに使わないでください。この日の時点で分かることだけで考えてください。"""

SITUATION = """【状況の分析】
1. 長い流れ、中くらいの流れ、直近の流れを、それぞれ上げ・下げ・横ばいで。
2. 移動平均線の向きと並び、株価との位置関係。
3. 何度も止められている値段（上と下）と、その根拠になる足。
4. 出来高の変化と、そこから言えること。
5. 買う側と売る側のどちらが優勢か。逆の見方ができる材料も。"""

FUTURE = """【今後の推移の案】
これから20営業日ほどの動きの案を、起こりそうなものから順に3〜5個。それぞれに次を書いてください。
- 起こりそうな度合い（%）。全部の合計が100%になるように。
- 動き方と、目安になる値段。
- そう考える根拠。
- この案が外れたと判断する値段や動き。
- 次の数日で見ておくこと。
%は統計ではなく見立てなので、そのことも明記してください。上位の案の差が小さいときは「ほとんど差がない」と書いてください。"""

THEORIES = """【有名な分析手法への当てはめ】
次の手法を1つずつ当てはめ、「当てはまる」「一部当てはまる」「当てはまらない」「判断できない」のどれかと、根拠になる足や値段を書いてください。
- ダウ理論（高値と安値の切り上げ・切り下げ）
- グランビルの法則（株価と移動平均線）
- エリオット波動（数え方が複数あるなら、その全部）
- 酒田五法などのローソク足の形
- チャートの形（二番底、三尊、三角、ボックスなど）
- 一目均衡表、ボリンジャーバンド、RSI（数字から計算できる範囲で）
最後に、手法どうしで結論が一致するところと食い違うところをまとめてください。無理に当てはめないでください。"""

# 名前: (画面の表示, 質問文)
QUESTIONS = {
    "situation": ("状況を分析する", SITUATION),
    "future": ("今後の推移を、起こりそうな順に出す", FUTURE),
    "theories": ("有名な分析手法に当てはめる", THEORIES),
}


def day_name(data: ChartData, i: int, hidden: bool) -> str:
    """i 本目の足の日付。伏せるときは、最後の足から何日前か。"""
    if not hidden:
        return full(data.dates[i])
    back = len(data) - 1 - i
    return f"{back}{'本' if data.hourly else '日'}前" if back else "最新"


def holdings(session: Session, costs: Costs, price: float, rate: float, hidden: bool) -> str:
    a, unit = session.account(costs), "通貨" if session.fx else "株"
    lines = [f"- {'買い' if qty > 0 else '売り建て'} {abs(qty):,}{unit}（{price_text(session, cost)}"
             + ("" if hidden else f"、{full(date)}") + "）" for date, qty, cost, _rate in a.lots] or ["- 建玉なし"]
    return "\n".join(lines + [f"- 練習を始めてからの全体の損益: {session.profit(price, rate, costs):+,.0f}円"])


def write(data: ChartData, name: str, decimals: int, chosen: Sequence[str], extra: str = "", hidden: bool = False,
          numbers: bool = True, held: str = "", method: Optional[Method] = None) -> str:
    """chosen は QUESTIONS の名前。held は建玉の説明、name は銘柄名。"""
    last = len(data) - 1
    lines = [f"添付したのは、株価の{'1時間足' if data.hourly else '日足'}チャートの画像です。次の質問に日本語で答えてください。",
             "売買の練習で使う検討材料です。", "", "## 守ってほしいこと", RULES, "", "## 質問"]
    lines += [words(QUESTIONS[key][1], data.hourly) + "\n" for key in QUESTIONS if key in chosen]
    if extra.strip():
        lines += ["【ほかに聞きたいこと】", extra.strip(), ""]
    lines += ["## チャートの説明",
              "- 銘柄: " + ("伏せてあります" if hidden else name),
              "- 最後の足: " + (f"日付は伏せてあります。日付の代わりに「何{'本' if data.hourly else '日'}前」と書いてあります" if hidden else day_name(data, last, False)),
              f"- 最後の終値: {data.close[-1]:,.{decimals}f}",
              "- ローソク足は、白い枠が上げた足、黒い塗りつぶしが下げた足です。",
              "- 赤い▲は買い、青い▼は売りが約定した足です。「損益ゼロ」の点線は、練習の損益がゼロになる株価です。"]
    now = stall.describe(stall.current(data), decimals)
    if now:
        lines.append(f"- アプリの判定: {words(now, data.hourly)}")
    if held:
        lines += ["", "## 今の建玉", held]
    if method is not None:
        lines += ["", "## 使っている手法の型", words(method.as_text(), data.hourly), "この型に照らして、次にどう動くのが型どおりかも書いてください。"]
    if numbers:
        first = max(0, len(data) - BARS)
        lines += ["", f"## 直近{len(data) - first}{'本' if data.hourly else '日'}の数字（日付,始値,高値,安値,終値,出来高）"]
        lines += [f"{day_name(data, i, hidden)}," + ",".join(
            f"{getattr(data, key)[i]:.{decimals}f}" for key in ("open", "high", "low", "close")) + f",{data.volume[i]:.0f}"
            for i in range(first, len(data))]
    return "\n".join(lines).rstrip() + "\n"
