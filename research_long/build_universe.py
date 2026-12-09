#!/usr/bin/env python3
"""日経225の構成銘柄を、日経の公式ページから取得して universe_jp.csv を作る。

  python build_universe.py check   # 取得して件数と先頭・末尾を表示する(ファイルは書かない)
  python build_universe.py run     # universe_jp.csv を書き出す

225銘柄ちょうど取れなかった場合は、ファイルを書かずに止まる(ページの形式が変わった可能性)。
日本の個別株はGMOの信用取引で売買する(CFDではない)。標準ライブラリのみ使用。
"""
import argparse
import csv
import datetime as dt
import html
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
URL = "https://indexes.nikkei.co.jp/nkave/index/component?idx=nk225"
OUT = os.path.join(HERE, "universe_jp.csv")
FIELDS = ["symbol", "name", "market", "gmo", "leverage", "indices", "note"]
CODE = r"[0-9]{3}[0-9A-Z]"   # 例: 7203 / 285A


def fetch_html():
    req = urllib.request.Request(URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def parse(text):
    """(コード, 銘柄名)の一覧と、ページの更新日付を返す。
    表の行(コードのセルの次のセルが銘柄名)を読む。重複は1つにする。"""
    def clean(s):
        return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()
    pat = re.compile(r"<td[^>]*>\s*(?:<[^>]+>\s*)*(" + CODE + r")\s*(?:<[^>]+>\s*)*</td>\s*<td[^>]*>(.*?)</td>",
                     re.S | re.I)
    seen, out = set(), []
    for code, name in pat.findall(text):
        if code not in seen:
            seen.add(code)
            out.append((code, clean(name)))
    m = re.search(r"更新日付\s*[:：]\s*([0-9]{4}\.[0-9]{2}\.[0-9]{2})", clean(text))
    return out, (m.group(1) if m else None)


def rows_for(items, updated):
    note = f"日経公式ページ(更新日付 {updated or '不明'})から作成"
    return [{"symbol": f"{c}.T", "name": n, "market": "JP", "gmo": "信用取引", "leverage": "",
             "indices": "NK225", "note": note} for c, n in items]


def cmd(a):
    items, updated = parse(fetch_html())
    print(f"取得 {len(items)}銘柄 / 更新日付 {updated}")
    for c, n in items[:5] + [("...", "")] + items[-5:]:
        print(f"  {c} {n}")
    if len(items) != 225:
        print("[NG] 225銘柄ではありません。ファイルは書きません(ページの形式を確認します)")
        return 1
    if a.cmd == "run":
        with open(OUT, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(rows_for(items, updated))
        print(f"書き出し: {OUT} ({dt.date.today()})")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["check", "run"])
    return cmd(p.parse_args())


if __name__ == "__main__":
    sys.exit(main())
