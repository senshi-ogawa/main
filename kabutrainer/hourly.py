"""1時間足と日足の橋渡し。どちらの足で練習していても、先の株価が見えないようにする。

1時間足の時刻は、日本時間の「足が始まる時刻」。10時の足は、11時になって終値が決まる。
Yahoo の為替の日足はロンドンの0時で区切られ、日本時間では8時（夏）か9時（冬）にあたる。
夏冬のどちらでも先の値が混ざらないように、迷う1時間は「見せない」側に倒す。
"""
from __future__ import annotations

import bisect
import datetime as dt
import re
from typing import List, Optional, Sequence, Union

from .data.store import Bar, PriceStore

DAY, HOUR = "1d", "1h"
NAMES = {DAY: "日足", HOUR: "1時間足"}
FX_SHIFT = dt.timedelta(hours=9)
CLOSING_HOUR = 15   # この時刻の足まで終われば、株のその日の日足が決まっている
When = Union[dt.date, dt.datetime]
_WEEKDAYS = "月火水木金土日"


def is_hourly(when: Optional[When]) -> bool:
    return isinstance(when, dt.datetime)


def parse(text: str) -> When:
    """記録の文字を、日付か日時に戻す。"""
    return dt.datetime.fromisoformat(text) if "T" in text else dt.date.fromisoformat(text)


def day_of(when: When, fx: bool) -> dt.date:
    """その足が入る日足の日付。"""
    if not is_hourly(when):
        return when
    return (when - FX_SHIFT).date() if fx else when.date()


def end_of_day(day: dt.date, fx: bool) -> dt.datetime:
    """day の日足が決まった時点で、見せてよい最後の1時間足。"""
    start = dt.datetime.combine(day, dt.time())
    return start + dt.timedelta(days=1, hours=7) if fx else start + dt.timedelta(hours=23)


def start_of_day(day: dt.date, fx: bool) -> dt.datetime:
    return dt.datetime.combine(day, dt.time()) + (FX_SHIFT if fx else dt.timedelta())


def to_day(hours: Sequence[Bar], day: dt.date) -> Bar:
    """1日分の1時間足を、1本の日足にまとめる。"""
    return Bar(day, hours[0].open, max(b.high for b in hours), min(b.low for b in hours), hours[-1].close,
               sum(b.volume for b in hours))


def days_until(store: PriceStore, symbol: str, now: dt.datetime, fx: bool) -> List[Bar]:
    """now の足が終わった時点の日足。終わっていない今日の分は、ここまでの1時間足から作る。"""
    today = day_of(now, fx)
    if not fx and now.hour >= CLOSING_HOUR:
        return store.bars(symbol, end=today)
    out = store.bars(symbol, end=today - dt.timedelta(days=1))
    part = [b for b in store.hours(symbol, start=start_of_day(today, fx), end=now) if day_of(b.date, fx) == today]
    return out + ([to_day(part, today)] if part else [])


def visible(store: PriceStore, symbol: str, interval: str, cutoff: Optional[When], fx: bool) -> List[Bar]:
    """interval の足のうち、cutoff の足が終わった時点で見えるもの。cutoff が None なら全部。"""
    if interval == HOUR:
        end = cutoff if cutoff is None or is_hourly(cutoff) else end_of_day(cutoff, fx)
        return store.hours(symbol, end=end)
    return days_until(store, symbol, cutoff, fx) if is_hourly(cutoff) else store.bars(symbol, end=cutoff)


def quotes(store: PriceStore, cutoff: Optional[When], symbol: str = "", fx: bool = False) -> dict:
    """一覧に出す (終値, その前の終値)。1時間足の練習中は終わった日の分だけを使い、練習中の銘柄だけ今の値にする。"""
    if not is_hourly(cutoff):
        return store.latest_quotes(cutoff)
    one = dt.timedelta(days=1)
    out = store.latest_quotes(cutoff.date() - (one if cutoff.hour < CLOSING_HOUR else dt.timedelta()),
                              day_of(cutoff, True) - one)
    last = days_until(store, symbol, cutoff, fx)[-2:] if symbol else []
    if last:
        out[symbol] = (last[-1].close, last[0].close if len(last) > 1 else None)
    return out


def find(dates: Sequence[When], when: When, fx: bool = False, last: bool = False) -> Optional[int]:
    """when にあたる足の番号。足の種類が違ってもよい。

    日付を1時間足で探すときは、その日の最初の足か、last なら最後の足。なければ None。
    """
    if not len(dates):
        return None
    if is_hourly(dates[0]) and not is_hourly(when):
        i = bisect.bisect_right(dates, end_of_day(when, fx)) - 1 if last \
            else bisect.bisect_left(dates, start_of_day(when, fx))
        return i if 0 <= i < len(dates) and day_of(dates[i], fx) == when else None
    key = when if is_hourly(dates[0]) else day_of(when, fx)
    i = bisect.bisect_left(dates, key)
    return i if i < len(dates) and dates[i] == key else None


# --- 表示 ---

def full(when: Union[When, str]) -> str:
    """2026/07/18 か 2026/07/18 10時。"""
    when = parse(when) if isinstance(when, str) else when
    return f"{when:%Y/%m/%d}" + (f" {when.hour}時" if is_hourly(when) else "")


def short(when: Union[When, str]) -> str:
    """7/18 か 7/18 10時。"""
    when = parse(when) if isinstance(when, str) else when
    return f"{when.month}/{when.day}" + (f" {when.hour}時" if is_hourly(when) else "")


def shown(text: str) -> str:
    """記録の日付を、文章に書く形にする。2026-07-18 か 2026-07-18 10時。"""
    return f"{text[:10]} {int(text[11:13])}時" if "T" in text else text


def weekday(when: When) -> str:
    return _WEEKDAYS[when.weekday()]


_WORDS = (("過去1年で同じ計算", "過去250本で同じ計算"), ("次の日", "次の足"), ("今日の終値", "この足の終値"),
          ("今日、", "この足で、"), ("今日", "この足"), ("前日比", "前の足との差"), ("強い日", "強い足"), ("弱い日", "弱い足"))
_DAYS = re.compile(r"(?<![月/\d])(\d+)(?:営業日|日間|日)")


def words(text: str, hourly: bool) -> str:
    """日足のために書いた説明を、1時間足で読めるようにする。「25日線」は「25本線」になる。"""
    if not hourly:
        return text
    for old, new in _WORDS:
        text = text.replace(old, new)
    return _DAYS.sub(r"\1本", text)
