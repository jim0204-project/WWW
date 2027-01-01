"""網頁以外的文字（系統匣選單、訊息視窗）的中文 / 英文。網頁的在 web/js/en.js。"""
from __future__ import annotations

import ctypes

from .config import cfg


def english() -> bool:
    """在這台電腦的設定頁選過就照選的，沒選過照 Windows 的顯示語言。"""
    v = cfg.get("lang")
    if v in ("zh", "en"):
        return v == "en"
    return ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF != 0x04       # 0x04＝中文


def L(zh: str, en: str) -> str:
    return en if english() else zh
