#!/usr/bin/env python3
"""日経225の構成銘柄(コード)を取得して universe_jp.csv を作る。

  python build_universe.py check   # 取得して件数と先頭・末尾を表示する(ファイルは書かない)
  python build_universe.py run     # universe_jp.csv を書き出す

取得元は2つ。1つ目が使えない(拒否・件数違い)ときは2つ目を使う。
  1. 日経の公式ページ(構成銘柄の表)
  2. 英語版Wikipediaの「Nikkei 225」(本文中の「TYO: コード」)
どちらでも225銘柄ちょうど取れなかった場合は、ファイルを書かずに止まる(ページの形式が変わった可能性)。
日本の個別株はGMOの信用取引で売買する(CFDではない)。標準ライブラリのみ使用。
"""
import argparse
import csv
import datetime as dt
import html
import os
import re
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
URL_NIKKEI = "https://indexes.nikkei.co.jp/nkave/index/component?idx=nk225"
URL_WIKI = "https://en.wikipedia.org/wiki/Nikkei_225"
OUT = os.path.join(HERE, "universe_jp.csv")
FIELDS = ["symbol", "name", "market", "gmo", "leverage", "indices", "note"]
CODE = r"[0-9]{3}[0-9A-Z]"   # 例: 7203 / 285A
HEADERS = {"User-Agent": ("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) "
                          "Chrome/131.0 Mobile Safari/537.36"),
           "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
           "Accept-Language": "ja,en;q=0.8"}


def fetch_html(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def clean(s):
    return html.unescape(re.sub(r"<[^>]+>", "", s)).strip()


def parse(text):
    """日経の公式ページ: (コード, 銘柄名)の一覧と、ページの更新日付を返す。
    表の行(コードのセルの次のセルが銘柄名)を読む。重複は1つにする。"""
    pat = re.compile(r"<td[^>]*>\s*(?:<[^>]+>\s*)*(" + CODE + r")\s*(?:<[^>]+>\s*)*</td>\s*<td[^>]*>(.*?)</td>",
                     re.S | re.I)
    seen, out = set(), []
    for code, name in pat.findall(text):
        if code not in seen:
            seen.add(code)
            out.append((code, clean(name)))
    m = re.search(r"更新日付\s*[:：]\s*([0-9]{4}\.[0-9]{2}\.[0-9]{2})", clean(text))
    return out, (m.group(1) if m else None)


def parse_wiki(text):
    """Wikipedia: 本文中の「TYO: コード」(間にリンクのタグや空白が入る)を読む。銘柄名は空にする。"""
    pat = re.compile(r"TYO(?:\s|&#160;|&nbsp;|:|<[^>]+>)*(" + CODE + r")(?![0-9A-Za-z])")
    seen, out = set(), []
    for code in pat.findall(text):
        if code not in seen:
            seen.add(code)
            out.append((code, ""))
    return out


def get_items():
    """取得元を順に試し、(一覧, 取得元の説明) を返す。225銘柄でなければ次へ。"""
    tried = []
    try:
        items, updated = parse(fetch_html(URL_NIKKEI))
        tried.append(f"日経の公式ページ: {len(items)}銘柄")
        if len(items) == 225:
            return items, f"日経公式ページ(更新日付 {updated or '不明'})"
    except urllib.error.HTTPError as e:
        tried.append(f"日経の公式ページ: 拒否(HTTP {e.code})")
    except Exception as e:  # noqa
        tried.append(f"日経の公式ページ: 失敗({e})")
    try:
        items = parse_wiki(fetch_html(URL_WIKI))
        tried.append(f"Wikipedia: {len(items)}銘柄")
        if len(items) == 225:
            return items, f"Wikipedia(Nikkei 225、{dt.date.today()}取得)"
    except Exception as e:  # noqa
        tried.append(f"Wikipedia: 失敗({e})")
    for t in tried:
        print("  " + t)
    return None, None


def rows_for(items, source):
    return [{"symbol": f"{c}.T", "name": n, "market": "JP", "gmo": "信用取引", "leverage": "",
             "indices": "NK225", "note": f"{source}から作成"} for c, n in items]


def cmd(a):
    items, source = get_items()
    if not items:
        print("[NG] どの取得元でも225銘柄になりませんでした。ファイルは書きません")
        return 1
    print(f"取得 {len(items)}銘柄 / 取得元 {source}")
    for c, n in items[:5] + [("...", "")] + items[-5:]:
        print(f"  {c} {n}")
    if a.cmd == "run":
        with open(OUT, "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=FIELDS)
            w.writeheader()
            w.writerows(rows_for(items, source))
        print(f"書き出し: {OUT}")
    return 0


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["check", "run"])
    return cmd(p.parse_args())


if __name__ == "__main__":
    sys.exit(main())
