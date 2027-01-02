"""把 CC-CEDICT 整理成搜尋用的中英對照（assets/models/zh_en.npz）。只有更新字典時需要。

  .venv\\Scripts\\python.exe -m tools.build_dictionary <cedict_1_0_ts_utf-8_mdbg.zip>

CC-CEDICT 的授權是 CC BY-SA 4.0（https://cc-cedict.org），整理後的對照表沿用同一個授權。
"""
import re
import sys
import zipfile
import zlib
from pathlib import Path

import numpy as np

SKIP = re.compile(r"^(CL:|variant of|old variant|see |surname |used in|abbr\.|also written|erhua|Japanese variant|same as|classifier|\(?particle|interjection|onom)", re.I)


def gloss(text: str) -> str | None:
    for g in text.strip("/").split("/"):
        if SKIP.search(g.lstrip("( ")):
            continue
        g = re.sub(r"\([^)]*\)|\[[^\]]*\]", "", g).split(";")[0].split(",")[0].strip()
        g = re.sub(r"^to ", "", g)
        if g and len(g.split()) <= 4 and re.fullmatch(r"[A-Za-z][A-Za-z '\-]*", g):
            return g
    return None


def main() -> None:
    with zipfile.ZipFile(sys.argv[1]) as z:
        lines = z.read("cedict_ts.u8").decode("utf-8").splitlines()
    out: dict[str, str] = {}
    for line in lines:
        m = re.match(r"(\S+) \S+ \[([^\]]*)\] (/.*/)", line)
        if not m or not 1 <= len(m[1]) <= 6 or not re.fullmatch(r"[\u3400-\u9fff]+", m[1]) or m[2][:1].isupper():
            continue                                            # 大寫拼音是人名、地名
        g = gloss(m[3])
        if g:
            out.setdefault(m[1].replace("臺", "台"), g)
    data = zlib.compress("\n".join(f"{k}\t{v}" for k, v in sorted(out.items())).encode(), 9)
    dest = Path(__file__).resolve().parent.parent / "assets" / "models" / "zh_en.npz"
    np.savez(dest, data=np.frombuffer(data, np.uint8), license="CC-CEDICT, CC BY-SA 4.0, https://cc-cedict.org")
    print(len(out), "個詞", dest.stat().st_size // 1024, "KB")


if __name__ == "__main__":
    main()
