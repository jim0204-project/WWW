"""離線反向地理編碼：GPS 座標 → 國家 / 省州縣市 / 鄉鎮市區。

設計重點
  * 查詢完全在本機進行，照片座標不會傳到任何外部服務。
  * 基礎資料（全世界人口 1000 以上的城鎮）＋「國家地名包」（細到鄉鎮市區、村里）。
  * 自動補資料：掃描時發現照片落在還沒有地名包的國家 / 地區，就自動到 GeoNames 下載該國的
    公開地名表（只送出兩碼國家代碼），整理後併入離線索引，再替該國的照片重新標上地名。
  * 中文名稱來自 GeoNames 的語言標記（zh-TW / zh-Hant / zh …），簡體以 OpenCC 字典轉成繁體，
    全部是固定規則與字典，沒有使用任何 AI / 語言模型。

資料來源 GeoNames（CC BY 4.0）。
"""
from __future__ import annotations

import io
import json
import logging
import pickle
import threading
import time
import urllib.request
import zipfile
from contextlib import suppress

import numpy as np

from .config import GEO, cfg

log = logging.getLogger("www.geo")

GEONAMES = "https://download.geonames.org/export/dump/"
UA = {"User-Agent": "Mozilla/5.0 (photo-organizer)"}
PACKS = GEO / "packs"
PACK_VERSION = 3
RETRY_SECONDS = 6 * 3600

# 常用國家 / 地區的台灣慣用名稱；不在表內的國家會從地名包自動補上
COUNTRY_ZH = {
    "TW": "台灣", "JP": "日本", "KR": "韓國", "CN": "中國", "HK": "香港", "MO": "澳門",
    "US": "美國", "CA": "加拿大", "MX": "墨西哥", "GB": "英國", "FR": "法國", "DE": "德國",
    "IT": "義大利", "ES": "西班牙", "PT": "葡萄牙", "NL": "荷蘭", "BE": "比利時", "CH": "瑞士",
    "AT": "奧地利", "CZ": "捷克", "HU": "匈牙利", "PL": "波蘭", "GR": "希臘", "TR": "土耳其",
    "SE": "瑞典", "NO": "挪威", "DK": "丹麥", "FI": "芬蘭", "IS": "冰島", "IE": "愛爾蘭",
    "RU": "俄羅斯", "UA": "烏克蘭", "HR": "克羅埃西亞", "SI": "斯洛維尼亞", "SK": "斯洛伐克",
    "RO": "羅馬尼亞", "BG": "保加利亞", "LU": "盧森堡", "MC": "摩納哥", "VA": "梵蒂岡",
    "TH": "泰國", "VN": "越南", "SG": "新加坡", "MY": "馬來西亞", "ID": "印尼", "PH": "菲律賓",
    "KH": "柬埔寨", "LA": "寮國", "MM": "緬甸", "IN": "印度", "NP": "尼泊爾", "LK": "斯里蘭卡",
    "MV": "馬爾地夫", "BT": "不丹", "MN": "蒙古", "AE": "阿拉伯聯合大公國", "QA": "卡達",
    "SA": "沙烏地阿拉伯", "IL": "以色列", "JO": "約旦", "EG": "埃及", "MA": "摩洛哥",
    "ZA": "南非", "KE": "肯亞", "TZ": "坦尚尼亞", "AU": "澳洲", "NZ": "紐西蘭", "FJ": "斐濟",
    "PW": "帛琉", "GU": "關島", "MP": "北馬利安納群島", "BR": "巴西", "AR": "阿根廷",
    "CL": "智利", "PE": "秘魯", "CO": "哥倫比亞", "CU": "古巴", "BO": "玻利維亞",
}

# 一級行政區的慣用簡稱（GeoNames 的 ASCII 名稱 → 中文）
REGION_ZH = {
    "JP": {
        "Hokkaido": "北海道", "Aomori": "青森縣", "Iwate": "岩手縣", "Miyagi": "宮城縣", "Akita": "秋田縣",
        "Yamagata": "山形縣", "Fukushima": "福島縣", "Ibaraki": "茨城縣", "Tochigi": "栃木縣", "Gunma": "群馬縣",
        "Saitama": "埼玉縣", "Chiba": "千葉縣", "Tokyo": "東京都", "Kanagawa": "神奈川縣", "Niigata": "新潟縣",
        "Toyama": "富山縣", "Ishikawa": "石川縣", "Fukui": "福井縣", "Yamanashi": "山梨縣", "Nagano": "長野縣",
        "Gifu": "岐阜縣", "Shizuoka": "靜岡縣", "Aichi": "愛知縣", "Mie": "三重縣", "Shiga": "滋賀縣",
        "Kyoto": "京都府", "Osaka": "大阪府", "Hyogo": "兵庫縣", "Nara": "奈良縣", "Wakayama": "和歌山縣",
        "Tottori": "鳥取縣", "Shimane": "島根縣", "Okayama": "岡山縣", "Hiroshima": "廣島縣", "Yamaguchi": "山口縣",
        "Tokushima": "德島縣", "Kagawa": "香川縣", "Ehime": "愛媛縣", "Kochi": "高知縣", "Fukuoka": "福岡縣",
        "Saga": "佐賀縣", "Nagasaki": "長崎縣", "Kumamoto": "熊本縣", "Oita": "大分縣", "Miyazaki": "宮崎縣",
        "Kagoshima": "鹿兒島縣", "Okinawa": "沖繩縣",
    },
    "CN": {
        "Beijing": "北京", "Tianjin": "天津", "Shanghai": "上海", "Chongqing": "重慶", "Hebei": "河北",
        "Shanxi": "山西", "Inner Mongolia": "內蒙古", "Liaoning": "遼寧", "Jilin": "吉林", "Heilongjiang": "黑龍江",
        "Jiangsu": "江蘇", "Zhejiang": "浙江", "Anhui": "安徽", "Fujian": "福建", "Jiangxi": "江西",
        "Shandong": "山東", "Henan": "河南", "Hubei": "湖北", "Hunan": "湖南", "Guangdong": "廣東",
        "Guangxi": "廣西", "Hainan": "海南", "Sichuan": "四川", "Guizhou": "貴州", "Yunnan": "雲南",
        "Tibet": "西藏", "Shaanxi": "陝西", "Gansu": "甘肅", "Qinghai": "青海", "Ningxia": "寧夏",
        "Ningsia Hui Autonomous Region": "寧夏", "Xinjiang": "新疆",
    },
    "KR": {
        "Seoul": "首爾", "Busan": "釜山", "Incheon": "仁川", "Daegu": "大邱", "Daejeon": "大田",
        "Gwangju": "光州", "Ulsan": "蔚山", "Jeju-do": "濟州", "Gyeonggi-do": "京畿道", "Gangwon-do": "江原道",
    },
}

# 用哪兩層行政區當「區域 / 城鎮」（預設：一級＝省州都道府縣，二級＝市區町村 / 地級市 / 郡）
LEVELS = {"TW": (2, 3)}
SUFFIX = {"TW": ("市縣", "區鄉鎮市")}

# 日文新字體 → 繁體（字典對照）
_JP = str.maketrans({
    "区": "區", "県": "縣", "渋": "澀", "広": "廣", "浜": "濱", "沢": "澤", "竜": "龍", "滝": "瀧",
    "桜": "櫻", "塩": "鹽", "斎": "齋", "辺": "邊", "関": "關", "栄": "榮", "豊": "豐", "駅": "驛",
    "鉄": "鐵", "黒": "黑", "徳": "德", "恵": "惠", "国": "國", "礼": "禮", "円": "圓", "稲": "稻",
    "蔵": "藏", "郷": "鄉", "帯": "帶", "軽": "輕", "縄": "繩", "与": "與", "対": "對", "壱": "壹",
    "総": "總", "亀": "龜", "来": "來", "気": "氣", "仏": "佛", "楽": "樂", "薬": "藥", "条": "條",
    "売": "賣", "両": "兩", "桧": "檜", "会": "會", "学": "學", "万": "萬", "湾": "灣", "浅": "淺",
    "厳": "嚴", "霊": "靈", "弥": "彌", "児": "兒", "静": "靜", "鶏": "雞", "麦": "麥",
    "獣": "獸", "嶋": "島", "荘": "莊", "蛍": "螢", "単": "單", "団": "團", "図": "圖", 
    "実": "實", "宝": "寶", "専": "專", "従": "從", "戸": "戶", "斉": "齊", "昼": "晝", "晩": "晚",
    "横": "橫", "歯": "齒", "歳": "歲", "満": "滿", "焼": "燒", "犠": "犧", "猟": "獵", "画": "畫",
    "発": "發", "砕": "碎", "禅": "禪", "竃": "竈", "糸": "絲", "継": "繼",
    "聴": "聽", "舎": "舍", "芦": "蘆", "薫": "薰", "蛎": "蠣", "観": "觀", "訳": "譯",
    "転": "轉", "遅": "遲", "醤": "醬", "釈": "釋", "銭": "錢", "鋳": "鑄", "閲": "閱",
    "陥": "陷", "険": "險", "隠": "隱", "雑": "雜", "頼": "賴", "顕": "顯", "験": "驗", "髪": "髮",
    "鴬": "鶯", "塁": "壘", "巌": "巖", "弾": "彈", "梼": "檮", "氷": "冰", "涙": "淚", "瀬": "瀨",
})
_LANG_PRIO = {"zh-TW": 0, "zh-Hant": 1, "zh-HK": 2, "zh-MO": 2, "zh": 3, "zh-Hans": 4, "zh-CN": 4, "zh-SG": 4}

_occ: dict = {}


def _opencc(conf: str, s: str) -> str:
    """字典式繁簡轉換（OpenCC）；套件不存在時原樣回傳。"""
    try:
        if conf not in _occ:
            from opencc import OpenCC  # type: ignore

            _occ[conf] = OpenCC(conf)
        return _occ[conf].convert(s)
    except Exception:  # noqa: BLE001
        _occ.setdefault(conf, None)
        return s


def _has_han(s: str) -> bool:
    return any("\u4e00" <= c <= "\u9fff" for c in s)


def _is_han(s: str) -> bool:
    return 1 < len(s) <= 10 and all("\u4e00" <= c <= "\u9fff" for c in s)


def _big5_ok(s: str) -> bool:
    try:
        s.encode("big5")
        return True
    except UnicodeEncodeError:
        return False


def _pick_han(alts: str, suffix: str = "") -> str | None:
    """從沒有語言標記的別名裡挑中文名：優先繁體（Big5 可編碼）。"""
    cands = [a for a in alts.split(",") if _is_han(a)]
    if not cands:
        return None
    trad = [a for a in cands if _big5_ok(a)]
    pool = trad or cands
    named = next((a for a in pool if a[-1] in suffix), None)
    return named or (pool[0] if trad else _opencc("s2tw", pool[0]))


def _unit(lat, lon) -> np.ndarray:
    la, lo = np.radians(np.asarray(lat, dtype=np.float64)), np.radians(np.asarray(lon, dtype=np.float64))
    return np.stack([np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)], axis=-1).astype(np.float32)


def _download(url: str, timeout: int = 120) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


class Geocoder:
    def __init__(self) -> None:
        self.ready = False
        self._lock = threading.RLock()
        self._vec: np.ndarray | None = None
        self._idx: np.ndarray | None = None
        self._pop: np.ndarray | None = None                   # 基礎資料各點的人口（挑代表城市用）
        self._labels: list[tuple[str, str, str]] = []        # 基礎資料：(cc, region, city)
        self._packs: dict[str, dict] = {}                     # cc → 地名包
        self._countries: dict[str, tuple[str, str]] = {}      # cc → (英文名, geonameid)
        self._pending: set[str] = set()
        self._state: dict[str, dict] = {}
        self._cache: dict[tuple[int, int], dict | None] = {}
        self._en: dict[str, list[str]] | None = None          # 地名的英文（english.json）

    # ------------------------------------------------------------ 基礎資料
    def _build_base(self):
        lats, lons, idx, pop = [], [], [], []
        labels: dict[tuple[str, str, str], int] = {}          # 名稱 → 第幾個
        admin1 = self._admin1_names()
        cities = GEO / "cities1000.txt"
        if not cities.exists():
            raise FileNotFoundError("找不到 data/geo/cities1000.txt，請執行 tools/setup_assets.py")
        with open(cities, encoding="utf-8") as f:
            for line in f:
                r = line.rstrip("\n").split("\t")
                if len(r) < 15:
                    continue
                cc = r[8]
                i = labels.setdefault((cc, admin1.get(f"{cc}.{r[10]}", ""), _pick_han(r[3]) or r[1]), len(labels))
                try:
                    la, lo = float(r[4]), float(r[5])
                except ValueError:
                    continue
                lats.append(la)
                lons.append(lo)
                idx.append(i)
                pop.append(int(r[14]) if r[14].isdigit() else 0)
        return _unit(lats, lons), np.array(idx, dtype=np.int32), list(labels), np.array(pop, dtype=np.int64)

    def _admin1_names(self) -> dict[str, str]:
        out: dict[str, str] = {}
        a1 = GEO / "admin1CodesASCII.txt"
        if a1.exists():
            for line in a1.read_text(encoding="utf-8").splitlines():
                p = line.split("\t")
                if len(p) >= 3:
                    cc = p[0].split(".")[0]
                    zh = REGION_ZH.get(cc, {})
                    out[p[0]] = zh.get(p[2]) or zh.get(p[1]) or p[1]
        return out

    def _load_countries(self, allow_download: bool = False) -> None:
        p = GEO / "countryInfo.txt"
        if not p.exists() and allow_download:
            try:
                p.write_bytes(_download(GEONAMES + "countryInfo.txt"))
            except Exception as e:  # noqa: BLE001
                log.warning("countryInfo 下載失敗：%s", e)
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if not line or line.startswith("#"):
                    continue
                c = line.split("\t")
                if len(c) > 16:
                    self._countries[c[0]] = (c[4], c[16])

    def load(self) -> bool:
        with self._lock:
            if self.ready:
                return True
            PACKS.mkdir(parents=True, exist_ok=True)
            cache = GEO / "places.cache.pkl"
            srcs = [GEO / "cities1000.txt", GEO / "admin1CodesASCII.txt"]
            stamp = ("base2", PACK_VERSION) + tuple(int(p.stat().st_mtime) if p.exists() else 0 for p in srcs)
            keys = ("vec", "idx", "labels", "pop")
            try:
                with open(cache, "rb") as f:
                    base = pickle.load(f)
            except Exception:  # noqa: BLE001
                base = {}
            if base.get("stamp") != stamp:
                try:
                    base = {"stamp": stamp, **dict(zip(keys, self._build_base()))}
                    with open(cache, "wb") as f:
                        pickle.dump(base, f, protocol=4)
                    log.info("基礎地名索引建立完成：%d 個點", len(base["idx"]))
                except Exception as e:  # noqa: BLE001
                    log.warning("地名資料無法載入：%s", e)
                    return False
            self._vec, self._idx, self._labels, self._pop = (base[k] for k in keys)
            self._load_countries()
            try:
                self._state = json.loads((PACKS / "_state.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._state = {}
            for p in PACKS.glob("*.pkl"):
                try:
                    with open(p, "rb") as f:
                        pack = pickle.load(f)
                    if pack.get("v") == PACK_VERSION:
                        self._packs[pack["cc"]] = pack
                except Exception:  # noqa: BLE001
                    continue
            # 內建的台灣地名包（setup_assets 已下載 TW.txt）；舊的沒有英文名，重做一次
            if "en" not in self._packs.get("TW", {}) and (GEO / "TW.txt").exists():
                try:
                    with open(GEO / "TW.txt", encoding="utf-8") as f:
                        self._save_pack(self._build_pack("TW", f, None))
                except Exception:  # noqa: BLE001
                    log.exception("台灣地名包建立失敗")
            self.ready = True
            return True

    # ------------------------------------------------------------ 國家地名包
    def _save_pack(self, pack: dict) -> None:
        PACKS.mkdir(parents=True, exist_ok=True)
        tmp = PACKS / f"{pack['cc']}.tmp"
        with open(tmp, "wb") as f:
            pickle.dump(pack, f, protocol=4)
        tmp.replace(PACKS / f"{pack['cc']}.pkl")
        with self._lock:
            self._packs[pack["cc"]] = pack
            self._cache.clear()

    def _build_pack(self, cc: str, feat_lines, alt_lines) -> dict:
        """把 GeoNames 的國家地名表整理成查詢用的索引（feat_lines / alt_lines 為逐行的可迭代物）。"""
        rl, cl = LEVELS.get(cc, (1, 2))
        rsuf, csuf = SUFFIX.get(cc, ("", ""))
        pts: list[tuple[float, float, tuple, tuple]] = []
        adm: dict[tuple, tuple[str, str, str, str]] = {}    # 行政區代碼 → (gid, name, asciiname, 別名)

        def key(level: int, r: list[str]) -> tuple | None:
            k = tuple(r[10:10 + level])
            return k if len(k) == level and all(k) else None

        for line in feat_lines:
            r = line.rstrip("\n").split("\t")
            if len(r) < 15 or r[6] not in ("P", "A"):
                continue
            code = r[7]
            if code in ("ADM1", "ADM2", "ADM3"):
                k = key(int(code[3]), r)
                if k:
                    adm[k] = (r[0], r[1], r[2], r[3])
            if r[6] == "A" and code not in ("ADM2", "ADM3", "ADM4", "ADM5"):
                continue
            try:
                lat, lon = float(r[4]), float(r[5])
            except ValueError:
                continue
            rk, ck = key(rl, r), key(cl, r)
            if rk is None and ck is None:
                continue
            pts.append((lat, lon, rk or (), ck or ()))
        # 有「城鎮層級」行政區的國家，略過沒有該層代碼的點（否則會查到空白的城鎮名）
        if any(len(k) == cl for k in adm):
            pts = [p for p in pts if p[3]]

        # 語言標記的中文名
        wanted = {v[0] for v in adm.values()}
        country_gid = self._countries.get(cc, ("", ""))[1]
        if country_gid:
            wanted.add(country_gid)
        best: dict[str, tuple[tuple, str, str]] = {}
        if alt_lines is not None:
            for line in alt_lines:
                a = line.rstrip("\n").split("\t")
                if len(a) < 8 or a[1] not in wanted:
                    continue
                lang, name = a[2], a[3].strip()
                prio = 6 if lang == "ja" and cc == "JP" else _LANG_PRIO.get(lang)
                if prio is None or not _has_han(name) or len(name) > 14:
                    continue
                if lang == "zh" and not _big5_ok(name):
                    prio = 4                       # 沒標明的 zh 且含簡體字
                penalty = (2 if a[7] == "1" else 0) + (1 if a[6] == "1" else 0)   # 舊稱 / 俗稱往後排
                score = (penalty, prio, 0 if a[5] == "1" else 1, 0 if a[4] == "1" else 1, len(name))
                cur = best.get(a[1])
                if cur is None or score < cur[0]:
                    best[a[1]] = (score, name, lang)

        def zh(gid: str, phrases: bool = False) -> str | None:
            b = best.get(gid)
            if not b:
                return None
            _, name, lang = b
            if lang == "ja":
                return name.translate(_JP)
            if lang in ("zh", "zh-Hans", "zh-CN", "zh-SG"):
                return _opencc("s2twp" if phrases else "s2tw", name)
            return name

        region_fix = REGION_ZH.get(cc, {})

        def adm_name(k: tuple, suffix: str) -> str:
            v = adm.get(k)
            if not v:
                return ""
            gid, name, ascii_name, alts = v
            if len(k) == 1 and (ascii_name in region_fix or name in region_fix):
                return region_fix.get(ascii_name) or region_fix[name]
            if suffix:      # 台灣：優先選現行的行政區名稱（區 / 鄉 / 鎮 / 市）
                return _pick_han(alts, suffix) or zh(gid) or name
            return zh(gid) or _pick_han(alts) or name

        names: dict[tuple, str] = {}
        labels: dict[tuple[str, str], int] = {}               # 名稱 → 第幾個
        lats, lons, idx = [], [], []
        for lat, lon, rk, ck in pts:
            for k, suffix in ((rk, rsuf), (ck, csuf)):
                if k not in names:
                    names[k] = adm_name(k, suffix) if k else ""
            lab = (names[rk], names[ck])
            if not any(lab):
                continue
            lats.append(lat)
            lons.append(lon)
            idx.append(labels.setdefault(lab, len(labels)))
        if not lats:
            raise ValueError(f"{cc} 的地名表沒有可用的資料")
        country = COUNTRY_ZH.get(cc) or (zh(country_gid, phrases=True) if country_gid else None) \
            or self._countries.get(cc, (cc, ""))[0]
        return {"v": PACK_VERSION, "cc": cc, "country": country, "vec": _unit(lats, lons),
                "idx": np.array(idx, dtype=np.int32), "labels": list(labels), "built": time.time(),
                "en": {(len(k) == rl, zh_): adm[k][1] for k, zh_ in names.items() if zh_ and k in adm}}

    def install(self, cc: str) -> bool:
        """下載並安裝某個國家 / 地區的地名包。只會送出國家代碼。"""
        cc = cc.upper()
        if len(cc) != 2 or not cc.isalpha():
            return False
        try:
            if not self._countries:
                self._load_countries(allow_download=True)

            def lines(data: bytes):
                with zipfile.ZipFile(io.BytesIO(data)) as zf, zf.open(f"{cc}.txt") as raw:
                    yield from io.TextIOWrapper(raw, encoding="utf-8", newline="\n")

            feat = _download(f"{GEONAMES}{cc}.zip", 900)
            try:
                alt = _download(f"{GEONAMES}alternatenames/{cc}.zip", 900)
            except Exception as e:  # noqa: BLE001
                log.warning("%s 的別名表下載失敗（仍可使用，但中文名稱較少）：%s", cc, e)
                alt = None
            pack = self._build_pack(cc, lines(feat), lines(alt) if alt else None)
            del feat, alt
            self._save_pack(pack)
            self._state.pop(cc, None)
            log.info("已補上地名包 %s（%s）：%d 個點、%d 個行政區", cc, pack["country"],
                     len(pack["idx"]), len(pack["labels"]))
            return True
        except Exception as e:  # noqa: BLE001
            log.warning("地名包 %s 安裝失敗：%s", cc, e)
            self._state[cc] = {"failed_at": time.time(), "error": str(e)[:200]}
            return False
        finally:
            with self._lock:
                self._pending.discard(cc)
            with suppress(OSError):
                (PACKS / "_state.json").write_text(json.dumps(self._state, ensure_ascii=False), encoding="utf-8")

    def pending(self) -> list[str]:
        with self._lock:
            return sorted(self._pending)

    def installed(self) -> list[dict]:
        with self._lock:
            return [{"cc": cc, "country": p["country"], "regions": len(p["labels"]), "points": len(p["idx"])}
                    for cc, p in sorted(self._packs.items())]

    def country_name(self, cc: str) -> str:
        return self._packs.get(cc, {}).get("country") or COUNTRY_ZH.get(cc) or self._countries.get(cc, (cc, ""))[0]

    def english(self, rows: list[tuple[str, str, str, str]]) -> dict[str, str]:
        """(國碼, 國家, 區域, 城鎮) → {中文: 英文}。找不到英文的不列入。"""
        self.load()
        file = GEO / "english.json"
        with self._lock:
            if self._en is None:
                try:
                    self._en = json.loads(file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    self._en = {}
            for cc in {r[0] for r in rows if r[0] in self._packs and "en" not in self._packs[r[0]]}:
                self._want(cc)                       # 舊的地名包沒有英文名：下次掃描時重新下載
            # 找過的記起來；地名包後來有了英文名才重找一次
            need = {k: (cc, region, city) for cc, _, region, city in rows
                    if (k := f"{cc}|{region}|{city}|{int('en' in self._packs.get(cc, {}))}") not in self._en}
            if need:
                self._en.update(self._find_english(need))
                with suppress(OSError):
                    file.write_text(json.dumps(self._en, ensure_ascii=False), encoding="utf-8")
            out: dict[str, str] = {}
            for cc, country, region, city in rows:
                r, c = self._en[f"{cc}|{region}|{city}|{int('en' in self._packs.get(cc, {}))}"]
                for zh, en in ((country, self._countries.get(cc, ("",))[0]), (region, r), (city, c)):
                    if zh and en and zh != en:
                        out.setdefault(zh, en)
            return out

    def _find_english(self, need: dict[str, tuple[str, str, str]]) -> dict[str, list[str]]:
        admin1 = {}
        with suppress(OSError):
            for line in (GEO / "admin1CodesASCII.txt").read_text(encoding="utf-8").splitlines():
                p = line.split("\t")
                admin1.setdefault((p[0].split(".")[0], self._admin1_names().get(p[0]) if p[0].split(".")[0] in REGION_ZH else p[1]), p[1])
        cities, want = {}, {(cc, city) for cc, _, city in need.values() if _has_han(city)}
        ccs = {cc for cc, _ in want}
        with suppress(OSError), open(GEO / "cities1000.txt", encoding="utf-8") as f:
            for line in f:
                r = line.split("\t", 9)
                if r[8] in ccs and (k := (r[8], _pick_han(r[3]))) in want:
                    cities.setdefault(k, r[1])
        out = {}
        for k, (cc, region, city) in need.items():
            pack = self._packs.get(cc, {}).get("en", {})
            out[k] = [pack.get((True, region)) or admin1.get((cc, region), ""), pack.get((False, city)) or cities.get((cc, city), "")]
        return out

    def _want(self, cc: str) -> None:
        if not cfg.get("geo_auto_download"):
            return
        st = self._state.get(cc)
        if st and time.time() - st.get("failed_at", 0) < RETRY_SECONDS:
            return
        self._pending.add(cc)

    # ------------------------------------------------------------ 查詢
    def _near_han(self, d: np.ndarray, cc: str, km: float = 12.0, k: int = 256) -> str | None:
        """在基礎資料裡找同一國、附近有中文名的城市；有多個時取人口最多的（避免挑到市內的小街區）。
        d 為各點與查詢點的內積。"""
        cand = np.argpartition(-d, k)[:k]
        found = []
        for c in cand[d[cand] >= float(np.cos(km / 6371.0))]:
            c_cc, _region, c_city = self._labels[int(self._idx[c])]
            if c_cc == cc and _has_han(c_city):
                found.append((int(self._pop[c]), float(d[c]), c_city))
        return max(found)[2] if found else None

    def lookup(self, lat: float, lon: float) -> dict | None:
        if not self.ready and not self.load():
            return None
        key = (round(lat * 500), round(lon * 500))          # 約 200 公尺的格子
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        v = _unit(lat, lon)

        def nearest(vec: np.ndarray) -> tuple[np.ndarray, int, float]:
            """(與每個點的內積, 最近的是第幾個, 幾公里)"""
            d = vec @ v
            i = int(np.argmax(d))
            return d, i, float(np.arccos(np.clip(d[i], -1.0, 1.0)) * 6371.0)

        d, i, dist = nearest(self._vec)
        cc, region, city = self._labels[int(self._idx[i])]
        # 偏遠地區（沙漠、高原、山區）離最近的城鎮可能很遠：
        #   80 公里內 → 顯示城鎮；500 公里內 → 只顯示國家與省 / 州；更遠（外海）→ 不標地名。
        # 不論有沒有地名，照片都會依座標出現在地圖上。
        if dist > 500:
            res = None
        else:
            if dist > 80:
                city = ""
            pack = self._packs.get(cc)
            if pack is None:
                with self._lock:
                    self._want(cc)
            else:
                _, j, pdist = nearest(pack["vec"])
                if pdist <= 80:
                    pr, pc = pack["labels"][int(pack["idx"][j])]
                    # 地名包的城鎮沒有中文名、而基礎資料有 → 用中文的那個
                    if pc and not _has_han(pc) and _has_han(city):
                        pc = city
                    region, city = pr or region, pc or city
            # 城鎮名還是外文（例如義大利的行政區全名）→ 改用 12 公里內有中文名、人口最多的城市，例如「羅馬」
            if city and not _has_han(city):
                city = self._near_han(d, cc) or city
            res = {"cc": cc, "country": self.country_name(cc), "region": region, "city": city, "dist_km": dist}
        with self._lock:
            if len(self._cache) > 200_000:
                self._cache.clear()
            self._cache[key] = res
        return res


geocoder = Geocoder()
