"""中英文對照檢查：找出程式裡所有會顯示給使用者的中文，確認 web/js/en.js 都有英文。

    python -m tools.i18n          列出還沒有英文的文字（沒有就是空的）
    python -m tools.i18n --all    列出全部文字

www/publish.py 上傳前會呼叫 missing()，缺英文就不上傳。
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ZH = re.compile(r"[\u3400-\u9fff]")
EN = ROOT / "web" / "js" / "en.js"
# 不會顯示在網頁上的檔案：地名資料、只寫記錄檔的、自己另有中英文的
SKIP_PY = {"geo.py", "lang.py", "tray.py"}
# 檔名、比對用的規則、依語言各寫一份的文字
IGNORE = re.compile(r"時地人備份_|備份資訊\.json|^還原前-|^模型$|\\d|\\b|^螢幕擷取$|^螢幕快照$|安裝檔\.exe$|^版本 \{\}：更新|捷徑$|定時檢查$|有沒有在執行，沒有就自動啟動"
                    r"|^\{\}年|^\{\}月|^週[日一二三四五六]$|^日期$|^語言 Language$|^繁體中文$|^[台臺賬帳]$|文字辨識程序停止了|這張圖無法辨識文字|文字辨識無法啟動|^(轉帳|發票|狗|白色汽車|生日蛋糕|夕陽)$")
ICON = re.compile(r"\s*icon\(")


def js_strings(src: str) -> list[str]:
    """JavaScript 裡的字串；樣板字串的 ${…} 以 {} 表示，裡面的字串另外列出。"""
    out: list[str] = []
    i, n = 0, len(src)
    prev = ""                                                   # 前一個有意義的字元：分辨除號和正規表示式

    def code(i: int, stop: str) -> int:
        nonlocal prev
        depth = 0
        while i < n:
            c = src[i]
            if c in "}" and stop and depth == 0:
                return i
            if c in "{":
                depth += 1
            elif c == "}":
                depth -= 1
            if src.startswith("//", i):
                i = src.find("\n", i)
                if i < 0:
                    return n
                continue
            if src.startswith("/*", i):
                i = src.index("*/", i) + 2
                continue
            if c in "'\"":
                j, buf = i + 1, []
                while src[j] != c:
                    if src[j] == "\\":
                        buf.append({"n": "\n", "t": "\t"}.get(src[j + 1], src[j + 1]))
                        j += 2
                    else:
                        buf.append(src[j])
                        j += 1
                out.append("".join(buf))
                i, prev = j + 1, "s"
                continue
            if c == "`":
                j, buf = i + 1, []
                while src[j] != "`":
                    if src[j] == "\\":
                        buf.append({"n": "\n"}.get(src[j + 1], src[j + 1]))
                        j += 2
                    elif src.startswith("${", j):
                        k = code(j + 2, "}")
                        buf.append("" if ICON.match(src, j + 2) else "{}")      # 圖示不算文字
                        j = k + 1
                    else:
                        buf.append(src[j])
                        j += 1
                out.append("".join(buf))
                i, prev = j + 1, "s"
                continue
            if c == "/" and (prev in "" or prev in "(,=:[!&|?{};>\n"):
                j, cls = i + 1, False
                while src[j] != "/" or cls:
                    if src[j] == "\\":
                        j += 1
                    elif src[j] == "[":
                        cls = True
                    elif src[j] == "]":
                        cls = False
                    j += 1
                i, prev = j + 1, "s"
                continue
            if not c.isspace():
                prev = c
            i += 1
        return i

    code(0, "")
    return out


def py_strings(src: str) -> list[str]:
    """Python 裡的字串，不含說明文字（docstring）與寫進記錄檔的。"""
    tree = ast.parse(src)
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body \
                and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant):
            skip.add(id(node.body[0].value))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) \
                and node.func.value.id == "log":
            skip |= {id(x) for x in ast.walk(node)}
        if isinstance(node, ast.JoinedStr):
            skip |= {id(x) for x in node.values if isinstance(x, ast.Constant)}
    out = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.JoinedStr):
            out.append("".join(x.value if isinstance(x, ast.Constant) else "{}" for x in node.values))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append(node.value)
    return out


def html_strings(src: str) -> list[str]:
    return [s.strip() for s in re.findall(r">([^<>]+)<", src)]


def strings() -> dict[str, str]:
    """{文字: 出現的檔案}"""
    found: dict[str, str] = {}
    files = [*sorted((ROOT / "web" / "js").glob("*.js")), ROOT / "web" / "index.html", *sorted((ROOT / "www").glob("*.py"))]
    for p in files:
        if p == EN or p.name in SKIP_PY:
            continue
        get = {".js": js_strings, ".py": py_strings, ".html": html_strings}[p.suffix]
        for s in get(p.read_text(encoding="utf-8")):
            for part in re.split(r"<[^<>]*>", s) if "<" in s and p.suffix != ".py" else [s]:      # 畫面上是各自獨立的一段
                part = part.strip("\n ├─└│") if "├─" in s else part.strip()
                part = re.sub(r"^\d[\w.]*\s+(?=←)", "", part)
                if ZH.search(part) and not IGNORE.search(part):
                    found.setdefault(part, p.name)
    return found


def table() -> dict[str, str]:
    """en.js 的內容"""
    found = js_strings(EN.read_text(encoding="utf-8"))
    return dict(zip(found[::2], found[1::2]))


def missing() -> list[str]:
    have = {k.strip() for k in table()}
    return [f"{f}：{s}" for s, f in strings().items() if s not in have and re.sub(r"^\{\}|(\{\})+$", "", s).strip() not in have]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    if "--all" in sys.argv:
        for s, f in strings().items():
            print(f + "\t" + json.dumps(s, ensure_ascii=False))
        return
    miss, used = missing(), set(strings())
    print("\n".join(miss))
    print(f"共 {len(used)} 條，缺 {len(miss)} 條英文")
    extra = [k for k in table() if k not in used]
    if extra:
        print("對照表裡用不到的：", *extra, sep="\n  ")


if __name__ == "__main__":
    main()
