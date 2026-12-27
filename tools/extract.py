# -*- coding: utf-8 -*-
"""Elements Destiny 地图提取器：只读游戏文件，生成 网页 用的数据。

用法（在 _地图册/tools 目录下执行）：
  pip install -r requirements.txt
  python extract.py                        提取全部地区
  python extract.py --region 01-Kliffheim  只提取路径包含该子串的地区
"""
import argparse
import hashlib
import json
import pickle
import math
import os
import re
import struct
import sys
from collections import Counter, OrderedDict, defaultdict

import UnityPy
from PIL import Image, ImageChops

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.dirname(TOOLS_DIR)
GAME_DIR = os.path.dirname(OUT_DIR)
GAME_DATA = os.path.join(GAME_DIR, "Elements Destiny_Data")
BUNDLE_DIR = os.path.join(GAME_DATA, "StreamingAssets", "aa", "StandaloneWindows64")
# 汉化补丁（.elements-destiny-zh）backup/ 目录存的是被替换前的原版游戏文件：
# 那里的 en 本地化表是英文、de 表是德文，是三语功能里英文的唯一数据源
BACKUP_DIR = os.path.join(GAME_DIR, ".elements-destiny-zh", "backup")
CATALOG_PATH = os.path.join(GAME_DATA, "StreamingAssets", "aa", "catalog.bin")
CACHE_DIR = os.path.join(TOOLS_DIR, ".cache")
DATA_DIR = os.path.join(OUT_DIR, "data")

PIXELS_PER_CELL = 32  # tile 贴图 32x32，每格 1 个世界单位
ATLAS_SIZE = 2048
MARGIN_CELLS = 2
NEAR_GAP_CELLS = 8  # 物件与地图主体相距不超过这么多格时才算作地图的一部分
LRU_LIMIT = 24  # 同时驻留内存的 bundle 数量
MAP_ROOT = "Assets/Scenes/Maps/Gebiete/"
MAPNAME_PREFIX = "Assets/Data/Localization/Mapnames"

CEILING_PATTERN = re.compile(r"ceiling|decke|dach|upper part|oben", re.I)
OVERLAY_PATTERN = re.compile(r"fog|nebel|darkness|dunkelheit|shadow|schatten|regen|rain|snow|schnee|wetter|weather|cloud|wolke|vignette", re.I)
EXCLUDED_ROOTS = {"Player", "Main Camera", "GameManager", "Kameras", "Ziele", "--->Main Components", "--->Timelines"}
STORY_ROOT_PATTERN = re.compile(r"^(kapitel|prolog|quest|side|stimmung|epilog|nachspann|szene|gespräch)", re.I)
PROP_EXCLUDED_NAME = re.compile(r"^(chatable|overworldabilityanimation|changecharacteranimation|outline|animationsziel|effektziel|fog|blackscreen|intro video)", re.I)
# 挂了这些脚本的对象会跟随相机做全屏特效，不属于地图
CAMERA_FOLLOW_SCRIPTS = {"AttachToCamera", "BackgroundCoverCamera", "FullScreenSprite"}
# 物件类别编号：0 地图装饰、1 其它（采集点/剧情物件）、2 NPC、3 宝箱、4 存档点、5 敌人、6 氛围覆盖图
PROP_CATEGORY_INDEX = {"map": 0, "other": 1, "npc": 2, "chest": 3, "save": 4, "enemy": 5, "overlay": 6, "npcPassive": 7, "back": 8}

# 事件页的触发方式（游戏里的 TriggerType 枚举）：0 按键触发、1 玩家碰到触发、2 事件碰到触发、3 进场景自动运行、4 后台并行、5 由脚本调用、6 使用道具触发。
# 只有“按键触发”的页面是玩家主动对话才启动的，其余都是自动或由别的逻辑调用
TRIGGER_ACTION_BUTTON = 0
TRIGGER_PLAYER_TOUCH = 1
TRIGGER_WALKABLE = (TRIGGER_ACTION_BUTTON, TRIGGER_PLAYER_TOUCH)
# NPC 的交互状态里算作“可交互”的：事件读不出来时按可交互处理，宁可多显示也不漏掉能对话的
INTERACTIVE_NPC_STATES = ("interactive", "eventUnresolved")
# 交互状态的优先级（从低到高）。NPC 可以有多个事件组件，取优先级最高的那个
NPC_STATE_RANK = ("noEvent", "eventEmpty", "autoOnly", "eventUnresolved", "interactive")
OVERSIZE_PROP_CELLS = 16  # 任一边超过 16 格的贴图视为大型图
OVERSIZE_OVERLAY_PATTERN = re.compile(r"stimmung|fog|overlay|hintergrund|background|screen|effekt|nebel", re.I)

_bundleCache = OrderedDict()
_pinned = set()
_cabIndex = {}
_bundleIndex = {}

# ---------- bundle 索引 ----------

def evictStaleBundles():
    while len(_bundleCache) - len(_pinned) > LRU_LIMIT:
        for name in list(_bundleCache.keys()):
            if name not in _pinned:
                del _bundleCache[name]
                break

def loadBundle(fileName):
    if fileName in _bundleCache:
        _bundleCache.move_to_end(fileName)
        return _bundleCache[fileName]
    env = UnityPy.load(os.path.join(BUNDLE_DIR, fileName))
    _bundleCache[fileName] = env
    evictStaleBundles()
    return env

def buildIndexes():
    # 首次运行扫描全部 bundle，把 bundle 清单、CAB 归属缓存到 .cache；地图名表单独缓存
    global _cabIndex, _bundleIndex
    os.makedirs(CACHE_DIR, exist_ok=True)
    bundlePath = os.path.join(CACHE_DIR, "bundles.json")
    cabPath = os.path.join(CACHE_DIR, "cabs.json")
    namesPath = os.path.join(CACHE_DIR, "mapnames_v2.json")  # v2：新增 en（英文，来自原版备份）
    if os.path.exists(bundlePath) and os.path.exists(cabPath):
        with open(bundlePath, encoding="utf-8") as f:
            _bundleIndex = json.load(f)
        with open(cabPath, encoding="utf-8") as f:
            _cabIndex = json.load(f)
    else:
        _bundleIndex = {}
        _cabIndex = {}
        fileNames = sorted(f for f in os.listdir(BUNDLE_DIR) if f.endswith(".bundle"))
        for i, fileName in enumerate(fileNames):
            env = UnityPy.load(os.path.join(BUNDLE_DIR, fileName))
            typeCounts = Counter(o.type.name for o in env.objects)
            scenePaths = []
            hasMapNames = False
            for o in env.objects:
                if o.type.name == "AssetBundle":
                    for key, info in o.read().m_Container:
                        if key.endswith(".unity"):
                            scenePaths.append(key)
                        elif key.startswith(MAPNAME_PREFIX):
                            hasMapNames = True
            for bundleFile in env.files.values():
                for name, sf in bundleFile.files.items():
                    if hasattr(sf, "objects"):
                        _cabIndex.setdefault(name.split(".")[0], fileName)
            _bundleIndex[fileName] = {"scenes": scenePaths, "types": dict(typeCounts), "mapnames": hasMapNames}
            if (i + 1) % 200 == 0:
                print(f"  索引进度 {i + 1}/{len(fileNames)}")
            env = None
        with open(bundlePath, "w", encoding="utf-8") as f:
            json.dump(_bundleIndex, f, ensure_ascii=False)
        with open(cabPath, "w", encoding="utf-8") as f:
            json.dump(_cabIndex, f)
    if os.path.exists(namesPath):
        with open(namesPath, encoding="utf-8") as f:
            # JSON 的键是字符串，这里转回 long 型的本地化条目 id
            return {int(k): v for k, v in json.load(f).items()}
    nameTables = {}
    for fileName, info in _bundleIndex.items():
        if not info.get("mapnames"):
            continue
        env = UnityPy.load(os.path.join(BUNDLE_DIR, fileName))
        for o in env.objects:
            if o.type.name == "AssetBundle":
                for key, entry in o.read().m_Container:
                    if key.startswith(MAPNAME_PREFIX) and getattr(entry.asset, "m_PathID", 0):
                        nameTables[os.path.basename(key).replace(" ", "")] = entry.asset.deref().read_typetree()
    names = {}
    for entry in nameTables.get("MapnamesSharedData.asset", {}).get("m_Entries", []):
        names[entry["m_Id"]] = {"key": entry["m_Key"]}
    # 汉化版把中文地图名写进了 en 表，_de 表保留德文原名
    for locale, tableFile in (("zh", "en"), ("de", "de")):
        table = nameTables.get(f"Mapnames_{tableFile}.asset")
        if table is None:
            continue
        for entry in table["m_TableData"]:
            names.setdefault(entry["m_Id"], {})[locale] = entry["m_Localized"]
    # 英文地图名从原版备份的 en 表读取（汉化版的 en 表已是中文）
    backupNames = loadBackupLocalization(("Mapnames",))
    for entry in backupNames.get("Mapnames_en.asset", {}).get("m_TableData", []):
        if entry.get("m_Localized"):
            names.setdefault(entry["m_Id"], {})["en"] = entry["m_Localized"]
    with open(namesPath, "w", encoding="utf-8") as f:
        json.dump(names, f, ensure_ascii=False)
    return names

def resolveFile(assetsFile, fileId):
    # fileId 为 0 表示引用本文件内对象；否则按外部依赖路径里的 CAB 名找到所属 bundle
    if fileId == 0:
        return assetsFile
    stem = assetsFile.externals[fileId - 1].path.split("/")[-1].split(".")[0]
    bundleName = _cabIndex.get(stem)
    if bundleName is None:
        return None
    env = loadBundle(bundleName)
    for bundleFile in env.files.values():
        for name, sf in bundleFile.files.items():
            if hasattr(sf, "objects") and name.split(".")[0] == stem:
                return sf
    return None

def deref(assetsFile, pptr):
    if pptr is None:
        return None
    fileId = pptr["m_FileID"] if isinstance(pptr, dict) else pptr.m_FileID
    pathId = pptr["m_PathID"] if isinstance(pptr, dict) else pptr.m_PathID
    if pathId == 0:
        return None
    sf = resolveFile(assetsFile, fileId)
    if sf is None or pathId not in sf.objects:
        return None
    return sf.objects[pathId]

def locateObject(bundleName, assetsFileName, pathId):
    env = loadBundle(bundleName)
    for bundleFile in env.files.values():
        for name, sf in bundleFile.files.items():
            if hasattr(sf, "objects") and name == assetsFileName and pathId in sf.objects:
                return sf.objects[pathId]
    return None

# ---------- Addressables catalog：场景 GUID -> 场景路径 ----------

def readLengthPrefixedString(data, pos):
    if pos + 4 > len(data):
        return None
    length = struct.unpack_from("<I", data, pos)[0]
    if not 2 <= length <= 600:
        return None
    end = pos + 4 + length
    if end > len(data):
        return None
    try:
        text = data[pos + 4:end].decode("utf-8")
    except UnicodeDecodeError:
        return None
    if any(ord(c) < 32 for c in text):
        return None
    return text, end

def getScenePathKeys(path):
    # 返回 (去掉编号的文件名, "目录短名/编号" 组键, 文件名)
    parts = path[:-6].split("/")
    fileName = parts[-1]
    m = re.match(r"^(\d+(?:_\d+)*)-(.*)$", fileName)
    num, rest = (m.group(1), m.group(2)) if m else (None, fileName)
    folderName = parts[-2]
    fm = re.match(r"^\d+-(.*)$", folderName)
    folderShort = fm.group(1) if fm else folderName
    return rest, (f"{folderShort}/{num}" if num else None), fileName

def buildGuidToScene(scenePaths):
    # catalog 的字符串区按 [u32 长度][utf8] 顺序存放，同一资源的多个键相邻，最后一个是 GUID
    data = open(CATALOG_PATH, "rb").read()
    head = struct.unpack_from("<9I", data, 0)
    start = min(head[3:]) - 64
    hexFull = re.compile(r"^[0-9a-f]{32}$")
    seq = []
    pos = start
    while pos < len(data) - 4:
        r = readLengthPrefixedString(data, pos)
        if r is not None:
            seq.append((pos, r[0]))
            pos = r[1]
        else:
            pos += 1
    isGuid = [bool(hexFull.match(s)) and struct.unpack_from("<I", data, p)[0] == 32 for p, s in seq]
    posOf = defaultdict(list)
    for i, (p, s) in enumerate(seq):
        posOf[s].append(i)
    result = {}

    def candidates(key):
        # 名字之后最近的那个 GUID
        found = set()
        for i in posOf.get(key, []):
            for j in range(i + 1, min(len(seq), i + 15)):
                if isGuid[j]:
                    found.add(seq[j][1])
                    break
        return found

    def take(guids):
        rest = guids - set(result)
        return rest.pop() if len(rest) == 1 else None

    def resolveFor(path):
        display, group, fileName = getScenePathKeys(path)
        for key in (group, display, fileName):
            if key:
                got = take(candidates(key))
                if got:
                    return got
        return None

    # 地址簿里每个资源的排列是 [显示名][组键]…[GUID]，所以只认"名字之后最近的 GUID"；
    # 找不到的留给 inferGuidMapping 按传送关系推断，不向前兜底（前面那个是别的资源的 GUID）
    for path in scenePaths:
        got = resolveFor(path)
        if got:
            result[got] = path
    return result

def normalizeColor(color):
    # Unity 颜色 dict -> (r, g, b, a) 0..255；纯白返回 None（不需要着色）
    if not color:
        return None
    values = tuple(int(round(max(0.0, min(1.0, color[k])) * 255)) for k in ("r", "g", "b", "a"))
    return None if values == (255, 255, 255, 255) else values


def multiplyColor(a, b):
    # 两个 Unity 颜色 dict 相乘（任意一个为 None 时返回另一个）
    if not a:
        return b
    if not b:
        return a
    return {k: a[k] * b[k] for k in ("r", "g", "b", "a")}


def propertyEntry(entry):
    # 材质属性表的每一项可能是 {first, second}，也可能是二元组；返回 (名字, 值)
    if isinstance(entry, dict):
        return entry.get("first"), entry.get("second")
    if isinstance(entry, (list, tuple)) and len(entry) >= 2:
        return entry[0], entry[1]
    return None, None


def readWaterTint(material):
    # 从材质里读水色（Unity 颜色 dict）。游戏里的水面由专门的着色器上色，底图接近白色，不染色的水面在网页上是白的。
    # 着色器名不含 WaterShader 的返回 None。颜色在材质保存的颜色属性里：Shader Graph 自动命名的颜色属性以 Color_ 开头，
    # 第一个是水体颜色，其后是浅水和高光（都更浅），最后一个是未使用的黑色；作者自己命名的（_CausticDirection 等）是
    # 方向向量，不是颜色。水、岩浆、下水道、胃酸等几种材质都是这个结构，所以取第一个非黑的 Color_ 属性
    try:
        tt = material.read_typetree()
        shader = deref(material.assets_file, tt.get("m_Shader"))
        shaderName = ((shader.read_typetree().get("m_ParsedForm") or {}).get("m_Name") or "") if shader is not None else ""
        if "watershader" not in shaderName.lower().replace(" ", ""):
            return None
        for entry in (tt.get("m_SavedProperties") or {}).get("m_Colors", []):
            name, color = propertyEntry(entry)
            if not isinstance(color, dict) or not str(name).startswith("Color_"):
                continue
            r, g, b = (max(0.0, min(1.0, float(color[k]))) for k in ("r", "g", "b"))
            if max(r, g, b) < 0.2:
                continue
            return {"r": r, "g": g, "b": b, "a": 1.0}
        return None
    except Exception as e:
        print(f"  水面材质读取失败 {material.assets_file.name[:12]}/{material.path_id}: {repr(e)[:80]}")
        return None


def unionBounds(base, box):
    # base 为 None 时返回 box 的副本，否则返回两者的并集
    if base is None:
        return [box[0], box[1], box[2], box[3]]
    base[0] = min(base[0], box[0])
    base[1] = min(base[1], box[1])
    base[2] = max(base[2], box[2])
    base[3] = max(base[3], box[3])
    return base


def mergeNearBounds(base, boxes, maxGap):
    # 反复把与 base 间隔不超过 maxGap 格的盒子并入（链式相邻也会被依次并入）
    remaining = list(boxes)
    changed = True
    while changed and remaining:
        changed = False
        keep = []
        for box in remaining:
            gap = max(box[0] - base[2], base[0] - box[2], box[1] - base[3], base[1] - box[3], 0)
            if gap <= maxGap:
                unionBounds(base, box)
                changed = True
            else:
                keep.append(box)
        remaining = keep


def cleanNpcName(name):
    # 'NPC_Generic_Jonas Variant (ab Kapitel 7)' -> 'Generic Jonas'
    text = re.sub(r"^NPC_", "", name)
    text = re.sub(r"\s*Variant.*$", "", text)
    text = re.sub(r"\s*\(.*?\)", "", text)
    return text.strip() or name


LOCALIZATION_TABLES = ("ItemNames", "CharacterNames", "EnemyName")


def loadBackupLocalization(prefixes):
    # 从汉化补丁的原版备份（.elements-destiny-zh/backup）读取本地化表：
    # 备份里 en 槽是英文、de 槽是德文。返回 {资产名: typetree}，备份不存在时返回空
    result = {}
    if not os.path.isdir(BACKUP_DIR):
        print("  未找到原版备份目录，英文数据缺失：", BACKUP_DIR)
        return result
    for name in os.listdir(BACKUP_DIR):
        path = os.path.join(BACKUP_DIR, name)
        if not os.path.isfile(path):
            continue
        try:
            env = UnityPy.load(path)
        except Exception:
            continue
        for o in env.objects:
            if o.type.name != "AssetBundle":
                continue
            for key, entry in o.read().m_Container:
                if key.startswith("Assets/Data/Localization/") and getattr(entry.asset, "m_PathID", 0):
                    base = os.path.basename(key).replace(" ", "")
                    stem = base[:-len(".asset")] if base.endswith(".asset") else ""
                    if stem.endswith("SharedData"):
                        family, slot = stem[:-len("SharedData")], "shared"
                    elif "_" in stem:
                        family, slot = stem[:stem.rfind("_")], stem[stem.rfind("_") + 1:]
                    else:
                        continue
                    if family in prefixes and slot in ("en", "de", "shared"):
                        result[base] = entry.asset.deref().read_typetree()
    return result


def loadLocalizationTables():
    # 读取物品名 / 角色名 / 敌人名三张本地化表，返回 {表名: {键: {"key", "id", "zh", "de", "en"}}}
    # 汉化版把中文写进了 en 表；de 表是德文；英文从原版备份的 en 表读取。缓存到 .cache/localization_v2.json
    cachePath = os.path.join(CACHE_DIR, "localization_v2.json")
    if os.path.exists(cachePath):
        with open(cachePath, encoding="utf-8") as f:
            return json.load(f)
    raw = {}
    for fileName, info in _bundleIndex.items():
        # 本地化表与地图名表放在同一批资源包里
        if not info.get("mapnames"):
            continue
        env = UnityPy.load(os.path.join(BUNDLE_DIR, fileName))
        for o in env.objects:
            if o.type.name == "AssetBundle":
                for key, entry in o.read().m_Container:
                    if key.startswith("Assets/Data/Localization/") and getattr(entry.asset, "m_PathID", 0):
                        raw[os.path.basename(key).replace(" ", "")] = entry.asset.deref().read_typetree()
    backupRaw = loadBackupLocalization(LOCALIZATION_TABLES)
    result = {}
    for base in LOCALIZATION_TABLES:
        table = {e["m_Key"]: {"key": e["m_Key"], "id": e["m_Id"]} for e in raw.get(base + "SharedData.asset", {}).get("m_Entries", [])}
        keyById = {v["id"]: k for k, v in table.items()}
        # zh 来自汉化版的 en 表；de 来自汉化版/原版的 de 表；en 来自原版备份的 en 表
        for locale, suffix, source in (("zh", "en", raw), ("de", "de", raw or backupRaw), ("en", "en", backupRaw)):
            tableFile = source.get(f"{base}_{suffix}.asset")
            if tableFile is None:
                continue
            for entry in tableFile.get("m_TableData", []):
                key = keyById.get(entry["m_Id"])
                if key and entry.get("m_Localized"):
                    table[key][locale] = entry["m_Localized"]
        result[base] = table
    with open(cachePath, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    return result


def foldWord(text):
    # 统一大小写并去掉变音符号，便于比较名字
    table = str.maketrans({"ä": "a", "ö": "o", "ü": "u", "ß": "ss", "é": "e", "è": "e", "á": "a", "à": "a"})
    return text.lower().translate(table)


def splitWords(text):
    return [w for w in re.split(r"[^0-9a-züöäß]+", foldWord(text).replace("'", "")) if w]


def isWordVariant(word, other):
    # 词尾变化（如 jetikko / jetikkos、soldat / soldatin）：较短的那个是较长的开头
    short, long_ = sorted((word, other), key=len)
    return len(short) >= 4 and long_.startswith(short)


class CharacterNameResolver:
    # 把场景里 NPC 对象的名字（如 'NPC_Generic_Jonas Variant'）对应到角色名表的键（如 'CN_Extra_Jonas'）
    def __init__(self, table):
        # 德文对象名 → 中文译名表（tools/name_zh.json）：名表和对话都对不上时的最后回退
        zhPath = os.path.join(os.path.dirname(os.path.abspath(__file__)), "name_zh.json")
        self.rawNameZh = {}
        if os.path.exists(zhPath):
            with open(zhPath, encoding="utf-8") as zhFile:
                self.rawNameZh = json.load(zhFile)
        byJoined = {}
        droppedIds = set()
        for key, value in table.items():
            words = [w for w in splitWords(key) if w not in ("cn", "extra")]
            zh = value.get("zh") or ""
            # 跳过占位键和内容异常的键（损坏的条目，中文里带连续空格）
            if not words or min(len(w) for w in words) < 2 or "  " in zh or key.startswith("New Entry"):
                droppedIds.add(value.get("id"))
                continue
            joined = "".join(words)
            # 'Karen' 和 'Karen?' 这类只差标点的键算同一个，优先取不带问号的中文
            if joined in byJoined and "？" in zh and "？" not in byJoined[joined][1]:
                droppedIds.add(value.get("id"))
                continue
            byJoined[joined] = (words, joined, zh or value.get("de") or key)
        self.entries = list(byJoined.values())
        # 对话文本框里记录的是本地化条目 id 和德文说话人名，按这两者建立索引
        self.byId = {}
        self.byDe = {}
        for key, value in table.items():
            if value.get("id") in droppedIds:
                continue
            zh = value.get("zh") or value.get("de") or key
            if value.get("id") is not None:
                self.byId[value["id"]] = zh
            de = value.get("de")
            if de:
                self.byDe.setdefault(de, {})[key] = (zh, "？" in zh)
        self.cache = {}

    def nameByEntryId(self, entryId):
        # 对话文本框引用的本地化条目 id -> 中文名
        return self.byId.get(entryId)

    def nameByDe(self, deName):
        # 德文说话人名 -> 中文名（多个不同中文时视为不确定，返回 None）
        hits = self.byDe.get(deName)
        if not hits:
            return None
        clean = sorted({zh for zh, hasQ in hits.values() if not hasQ}) or sorted({zh for _, zh in hits.values()})
        return clean[0] if len(clean) == 1 else None

    def translateRaw(self, rawName):
        # 德文对象名 -> 中文译名（tools/name_zh.json）：
        # 1) 剥离已知的场景/章节后缀后精确匹配；2) 去掉数字后缀按基础词匹配；
        # 3) 特征词包含匹配（如 Halunke→无赖、Animationsziel→剧情演员）
        import re as _re
        name = _re.sub(r"^NPC_", "", rawName)
        for pat in (r"_nach_K\d+_S\d+$", r"_Side_\d+(_Szene_\d+)?$", r"_Kapitel_\d+$",
                    r"_Intro$", r"_K\d+$", r"_umgefallen(_\d+)?$"):
            name = _re.sub(pat, "", name)
        zh = self.rawNameZh.get(name)
        if zh:
            return zh
        m = _re.match(r"^(.+?)_(\d+)$", name)
        if m:
            zh = self.rawNameZh.get(m.group(1))
            if zh:
                return zh + m.group(2)
        for key in sorted(self.rawNameZh, key=len, reverse=True):
            if len(key) >= 4 and key in name:
                return self.rawNameZh[key]
        return None

    def find(self, words, fuzzy):
        # 返回 [(位置, 键长, 中文)]。精确：键的词连续出现在名字里，或键粘成一个词与名字里的某个词相同；
        # 模糊：键的每个词都能在名字里找到同源词（词尾变化）
        found = []
        for entryWords, joined, zh in self.entries:
            n = len(entryWords)
            positions = [i for i in range(len(words) - n + 1) if words[i:i + n] == entryWords]
            if positions:
                found.append((positions[0], len(joined), zh))
            elif joined in words:
                found.append((words.index(joined), len(joined), zh))
            elif fuzzy:
                positions = [next((i for i, w in enumerate(words) if isWordVariant(w, e)), -1) for e in entryWords]
                if all(p >= 0 for p in positions):
                    found.append((min(positions), len(joined), zh))
        return found

    def pick(self, found):
        # 名字里出现几个角色时取最靠前的；同一位置同长但中文不同视为歧义
        if not found:
            return None
        found.sort(key=lambda f: (f[0], -f[1]))
        first = found[0]
        if len(found) > 1 and found[1][:2] == first[:2] and found[1][2] != first[2]:
            return None
        return first[2]

    def lookup(self, rawName):
        # 返回中文名；找不到或有歧义返回 None
        if rawName not in self.cache:
            words = splitWords(re.sub(r"^NPC_", "", rawName))
            result = self.pick(self.find(words, False))
            if result is None:
                result = self.pick(self.find(words, True))
            self.cache[rawName] = result
        return self.cache[rawName]


# ---------- 场景层级 ----------

class SceneGraph:
    def __init__(self, objs):
        self.objs = {o.path_id: o for o in objs}
        self.forceRaw = False
        self.go = {}
        self.trByGo = {}     # GameObject id -> (Transform 对象, typetree)
        self.goByTr = {}     # Transform path_id -> 所属 GameObject id
        self.compByGo = {}
        self.ttCache = {}
        for o in objs:
            tn = o.type.name
            if tn == "GameObject":
                self.go[o.path_id] = self.tt(o)
            elif tn in ("Transform", "RectTransform"):
                t = self.tt(o)
                self.trByGo[t["m_GameObject"]["m_PathID"]] = (o, t)
                self.goByTr[o.path_id] = t["m_GameObject"]["m_PathID"]
        for gid, g in self.go.items():
            ids = []
            for c in g["m_Component"]:
                p = c["component"] if "component" in c else c
                ids.append(p["m_PathID"] if isinstance(p, dict) else p[1])
            self.compByGo[gid] = [self.objs[i] for i in ids if i in self.objs]

    def tt(self, obj):
        if obj.path_id not in self.ttCache:
            self.ttCache[obj.path_id] = obj.read_typetree()
        return self.ttCache[obj.path_id]

    def name(self, gid):
        return self.go[gid]["m_Name"] if gid in self.go else "?"

    def chain(self, gid):
        # 从自身到根节点的 GameObject id 列表；m_Father 指向的是父 Transform，要换回 GameObject
        result = []
        while gid in self.trByGo and gid not in result:
            result.append(gid)
            gid = self.goByTr.get(self.trByGo[gid][1]["m_Father"]["m_PathID"], 0)
        return result

    def descendants(self, gid):
        # 自身和它全部层级的子对象的 GameObject id
        result = []
        stack = [gid]
        while stack:
            g = stack.pop()
            if g in result:
                continue
            result.append(g)
            tr = self.trByGo.get(g)
            if tr:
                for child in tr[1]["m_Children"]:
                    childId = self.goByTr.get(child["m_PathID"])
                    if childId:
                        stack.append(childId)
        return result

    def active(self, gid):
        for g in self.chain(gid):
            if not self.go[g]["m_IsActive"]:
                return False
        return True

    def rootName(self, gid):
        chain = self.chain(gid)
        return self.name(chain[-1]) if chain else "?"

    def hasUiAncestor(self, gid):
        for g in self.chain(gid):
            if self.trByGo[g][0].type.name == "RectTransform":
                return True
            if any(c.type.name == "Canvas" for c in self.compByGo.get(g, [])):
                return True
        return False

    def affine(self, gid):
        # 世界仿射：world = (a*lx + b*ly + tx, c*lx + d*ly + ty)。
        # 从根到自身逐级组合 TRS；父节点的旋转/镜像必须作用在子节点的 localPosition 上，
        # 否则带 90°/180° 父链的物件和旋转过的 Tilemap 会整体错位（加斯卡鲁外塔、圣域14区就是这类）。
        # forceRaw（房间装配坏图，见 extractScene 的探测）：忽略链上全部旋转，
        # 并从最顶端的旋转节点处截断父链平移——恢复作者旋转地板之前的原始布局
        if getattr(self, "forceRaw", False):
            chain = self.chain(gid)
            cut = None
            for i, g in enumerate(chain):  # chain 是自自身到根
                q = self.trByGo[g][1]["m_LocalRotation"]
                ang = math.atan2(2 * (q["w"] * q["z"] + q["x"] * q["y"]), 1 - 2 * (q["y"] * q["y"] + q["z"] * q["z"]))
                if abs(ang) > 0.001:
                    cut = i
            if cut is not None:
                a, b, c, d = 1.0, 0.0, 0.0, 1.0
                tx = ty = 0.0
                for g in chain[cut::-1]:  # 自最顶端旋转节点向自身，旋转置零
                    t = self.trByGo[g][1]
                    p = t["m_LocalPosition"]
                    s = t["m_LocalScale"]
                    tx = p["x"] + s["x"] * tx
                    ty = p["y"] + s["y"] * ty
                    a *= s["x"]
                    b *= s["x"]
                    c *= s["y"]
                    d *= s["y"]
                return a, b, c, d, tx, ty
        a, b, c, d = 1.0, 0.0, 0.0, 1.0
        tx = ty = 0.0
        for g in reversed(self.chain(gid)):
            t = self.trByGo[g][1]
            p = t["m_LocalPosition"]
            s = t["m_LocalScale"]
            q = t["m_LocalRotation"]
            ang = math.atan2(2 * (q["w"] * q["z"] + q["x"] * q["y"]), 1 - 2 * (q["y"] * q["y"] + q["z"] * q["z"]))
            ca, sa = math.cos(ang), math.sin(ang)
            # world = A·(R·S·x + p) + t  →  A' = A·R·S, t' = A·p + t
            ntx = a * p["x"] + b * p["y"] + tx
            nty = c * p["x"] + d * p["y"] + ty
            na = s["x"] * (a * ca + b * sa)
            nb = s["y"] * (b * ca - a * sa)
            nc = s["x"] * (c * ca + d * sa)
            nd = s["y"] * (d * ca - c * sa)
            a, b, c, d = na, nb, nc, nd
            tx, ty = ntx, nty
        return a, b, c, d, tx, ty

    def world(self, gid):
        # 返回 (x, y, scaleX, scaleY, rotZ度)；位置已按完整父链旋转组合（x,y = 仿射作用于原点）
        a, b, c, d, tx, ty = self.affine(gid)
        sx = math.hypot(a, c)
        sy = math.hypot(b, d)
        rot = math.degrees(math.atan2(c, a))
        return tx, ty, sx, sy, rot

_npcBodyTemplate = {"img": None, "resolved": False}


def resolveNpcBodyTemplate(animObj):
    # 全局解析一次：NPC 动画覆盖控制器 Idle_Down 帧引用的模板纹理（所有 NPC 共用同一张）
    global _npcBodyTemplate
    if _npcBodyTemplate["resolved"]:
        return _npcBodyTemplate["img"]
    _npcBodyTemplate["resolved"] = True
    try:
        if animObj is None:
            return None
        ctrl = deref(animObj.assets_file, animObj.read_typetree().get("m_Controller"))
        if ctrl is None:
            return None
        for entry in ctrl.read_typetree().get("m_Clips", []):
            t = deref(ctrl.assets_file, entry.get("m_OverrideClip"))
            if t is None:
                continue
            c = t.read_typetree()
            if c.get("m_Name") != "NPC_Idle_Down":
                continue
            mapping = (c.get("m_ClipBindingConstant") or {}).get("pptrCurveMapping") or []
            if not mapping:
                return None
            m0 = mapping[0]
            spr = deref(ctrl.assets_file, {"m_FileID": m0.get("m_FileID"), "m_PathID": m0.get("m_PathID")})
            if spr is None:
                return None
            texObj = deref(spr.assets_file, (spr.read_typetree().get("m_RD") or {}).get("texture"))
            if texObj is None:
                return None
            _npcBodyTemplate["img"] = texObj.read().image.convert("RGBA")
            return _npcBodyTemplate["img"]
    except Exception:
        return None
    return None


def compositeNpcDoll(material, facing, bodyImg=None):
    # 纸娃娃合成：NPC 的场景贴图只是占位模板，真实样子由材质里的多层贴图合成——
    # 身体（模板纹理的皮肤身体，所有 NPC 共用；材质身体贴图的 Alpha 通道作为每个人的轮廓遮罩）、
    # 裤子/上衣/帽子/胡子（颜色由调色板 LUT 按材质浮点里的部件编号给出）、头发（灰度层，明暗就是 LUT 行号）、
    # 眼睛。表布局为 144x256 里 3 列 x 4 行的 48x64 帧，列 1 为站姿。无法拿到着色器的精确公式，颜色为近似值
    saved = material.read_typetree().get("m_SavedProperties") or {}
    floats = {}
    for entry in saved.get("m_Floats", []):
        n, v = propertyEntry(entry)
        floats[n] = v
    textures = {}
    for entry in saved.get("m_TexEnvs", []):
        n, v = propertyEntry(entry)
        tex = v.get("m_Texture") if isinstance(v, dict) else None
        if isinstance(tex, dict) and tex.get("m_PathID"):
            t = deref(material.assets_file, tex)
            if t is not None:
                textures[n] = t.read().image.convert("RGBA")
    body = textures.get("_TextureBody")
    lut = textures.get("_LUT")
    if body is None or lut is None:
        return None
    cellW, cellH = body.width // 3, body.height // 4
    # 所有 NPC 一律用正面帧（行0），避免朝向差异带来的对齐复杂度；地图上的 NPC 是静态的，正面信息量最大
    row = 0
    # 列 1 为站姿帧（列 0 是行走帧、列 2 是另一行走帧）
    col = 1

    def cell(img):
        return img.crop((col * cellW, row * cellH, (col + 1) * cellW, (row + 1) * cellH))

    # 身体高度分类：材质身体人形高度 ≤38px = 矮个/儿童体型 → 用儿童模板身体（皮肤），
    # 此时头发/胡子/眼睛/帽层下移 6px 与儿童头位对齐；正常身高用自己的身体贴图，层不下移
    bodyCellRaw = cell(body)
    bpx = bodyCellRaw.load()
    figTop = None
    figBot = None
    for yy in range(cellH):
        rowHas = any(bpx[xx, yy][3] > 0 for xx in range(cellW))
        if rowHas and figTop is None:
            figTop = yy
        if rowHas:
            figBot = yy
    figH = (figBot - figTop + 1) if figTop is not None else 0
    isShort = figH <= 38

    def lutColor(column, shade):
        x = int(column) % lut.width
        y = max(0, min(lut.height - 1, int(shade)))
        return lut.getpixel((x, y))

    def isRedDye(r, g, b):
        # 衣料贴图用红色系作可染色标记：色相在红区间的饱和像素才会被重新着色
        mx = max(r, g, b)
        mn = min(r, g, b)
        if mx - mn < 28:
            return False
        d = mx - mn
        if mx == r:
            h = (g - b) / d % 6
        elif mx == g:
            h = (b - r) / d + 2
        else:
            h = (r - g) / d + 4
        h *= 60
        return h >= 330 or h <= 20

    frame = Image.new("RGBA", (cellW, cellH), (0, 0, 0, 0))
    # 头部层(发/须/眼/帽)对齐：各 NPC 材质身体的头位（顶y、中心x）与模板网格头位（中心x24.5、顶y13）不同，
    # 层贴图是按模板网格绘制的 → 按 (身体头中心x − 模板头中心x, 身体头顶y − 模板头顶y) 平移头层。
    # dy 另受头发层顶约束：身体头顶 − 头发层顶 ≤ 2px 视为已对齐不下移，超过才下移，上限 6px
    headDx = 0
    hairShift = 0
    bodyCellImg = textures.get("_TextureBody")
    hairCellImg = textures.get("_TextureHair")
    refHeadTop = 13
    refHeadCx = 24.5
    if bodyCellImg is not None:
        bodyCellImg = bodyCellImg.crop((col * cellW, row * cellH, (col + 1) * cellW, (row + 1) * cellH))
        bp = bodyCellImg.load()
        ptsRows = {}
        for yy in range(cellH):
            for xx in range(cellW):
                if bp[xx, yy][3] > 0:
                    ptsRows.setdefault(yy, []).append(xx)
        if ptsRows:
            figTop = min(ptsRows)
            headRows = sorted(r for r in ptsRows if r <= figTop + 13)
            if headRows:
                hxs = [x2 for r in headRows for x2 in ptsRows[r]]
                bodyHeadCx = sum(hxs) / len(hxs)
                bodyHeadTop = min(headRows)
                headDx = int(round(bodyHeadCx - refHeadCx))
    if hairCellImg is not None:
        hairCellImg = hairCellImg.crop((col * cellW, row * cellH, (col + 1) * cellW, (row + 1) * cellH))
        hp = hairCellImg.load()
        hairTop = None
        for yy in range(cellH):
            if any(hp[xx, yy][3] > 0 for xx in range(cellW)):
                hairTop = yy
                break
        # 正常身高：头层下移 = 身体头顶 − 模板网格头顶(13) + 2px（按用户目测校准）
        hairShift = max(0, min(6, bodyHeadTop - 11)) if bodyHeadTop is not None else 0
    order = (("_TextureBody", None), ("_TextureBottom", "_PaletteBottom"), ("_TextureTop", "_PaletteTop"),
             ("_TextureEyes", "_PaletteEyes"), ("_TextureBeard", "_PaletteBeard"),
             ("_TextureHair", "_PaletteHair"), ("_TextureHat", "_PaletteHat"))
    activeFlag = {"_TextureBeard": "BEARDACTIVE", "_TextureHat": "HATACTIVE", "_TextureTop": "TOPACTIVE",
                  "_TextureBottom": "BOTTOMACTIVE", "_TextureHair": "HAIRACTIVE"}
    for slot, pal in order:
        if slot == "_TextureBody":
            if isShort and bodyImg is not None:
                # 矮个/儿童体型：身体 = 模板皮肤 RGB × 材质身体的轮廓 Alpha（遮掉模板格里的背景杂像素）
                part = cell(bodyImg).copy()
                mask = cell(textures["_TextureBody"])
                px = part.load()
                mp = mask.load()
                for yy in range(cellH):
                    for xx in range(cellW):
                        a = 255 if mp[xx, yy][3] >= 128 else 0
                        p = px[xx, yy]
                        px[xx, yy] = (p[0], p[1], p[2], a)
            else:
                if textures.get("_TextureBody") is None:
                    continue
                part = cell(textures["_TextureBody"])
        else:
            img = textures.get(slot)
            if img is None:
                continue
            flag = activeFlag.get(slot)
            if flag and floats.get(flag, 1.0) < 0.5:
                continue
            part = cell(img)
        if slot in ("_TextureHair", "_TextureBeard", "_TextureEyes", "_TextureHat") and (hairShift or headDx):
            # 平移量见循环前的自动对齐计算（dx=水平对齐，hairShift=垂直下移）
            shifted = Image.new("RGBA", (cellW, cellH), (0, 0, 0, 0))
            shifted.alpha_composite(part, (headDx, hairShift))
            part = shifted
        if pal and slot != "_TextureEyes" and floats.get(pal, 0.0) >= 0.5:
            # 编号 0 = 不染色；>0 才按 LUT 列取色。眼睛层始终保留贴图原色。
            # 头发/胡子是灰度层，整层染色；
            # 衣/裤/帽只染红色系像素（红色是可染色标记），黄/绿/蓝/白等都是固定装饰色
            alwaysTint = slot in ("_TextureHair", "_TextureBeard")
            px = part.load()
            column = floats.get(pal, 0.0)
            for yy in range(part.height):
                for xx in range(part.width):
                    p = px[xx, yy]
                    if p[3] == 0:
                        continue
                    mx = max(p[0], p[1], p[2])
                    if not alwaysTint and not isRedDye(p[0], p[1], p[2]):
                        continue
                    if alwaysTint:
                        # 灰度层是量化编码（约 48 一级），直接映射明暗档：亮→行0，暗→行3
                        row2 = 0 if mx > 216 else 1 if mx > 168 else 2 if mx > 120 else 3
                    else:
                        # 彩色像素亮度编码明暗档：越暗的像素取越深的 LUT 行
                        row2 = min(lut.height - 1, int((255.0 - mx) / 255.0 * lut.height))
                    r, g, b, a = lutColor(column, row2)
                    px[xx, yy] = (r, g, b, p[3])
        frame.alpha_composite(part)
    return frame


# ---------- 提取 ----------

class Extractor:
    def __init__(self, guidToScene, mapNames, localization=None):
        self.guidToScene = guidToScene
        self.mapNames = mapNames
        tables = localization or {}
        self.itemTable = tables.get("ItemNames", {})
        self.itemById = {v["id"]: v for v in self.itemTable.values() if "id" in v}
        self.itemNames = {}
        # 敌人名表的键形如 'EnemyName:083:Sturmdrohne'，敌人资产里只存名字，这里按名字重新索引
        self.enemyByKey = {}
        for key, value in tables.get("EnemyName", {}).items():
            self.enemyByKey[value.get("de") or key.split(":")[-1]] = value
        self.characterNames = CharacterNameResolver(tables.get("CharacterNames", {}))
        # 三语名称表：键 = 中文名（数据里存的显示文本），值 = {en, de}。
        # 网页端按当前语言查这张表换文本，查不到就原样显示中文
        self.loc = {}
        for family in tables.values():
            for value in family.values():
                zh = value.get("zh")
                if zh and zh not in self.loc:
                    self.loc[zh] = {"en": value.get("en") or "", "de": value.get("de") or ""}
        for names in mapNames.values():
            zh = names.get("zh")
            if zh and zh not in self.loc:
                self.loc[zh] = {"en": names.get("en") or "", "de": names.get("de") or ""}
        # name_zh.json（德文原名 -> 手工中文译名）反向填入：德语下显示德文原名，官方表优先
        for de, zh in self.characterNames.rawNameZh.items():
            if zh and zh not in self.loc:
                self.loc[zh] = {"en": "", "de": de}
        # 主角团条目（CN_Extra_<Name>）：汉化版只填了中文，en/de 槽是空的，原版表里这些键
        # 也没有英文值。这些角色的英文/德文名就是键名尾部（CN_Extra_Steve -> Steve，人名
        # en/de 同形），按此回填，否则英/德模式下这些名字会原样显示中文；尾部 "?" 是
        # 汉化者标记的疑义，不属于名字本身
        for key, value in tables.get("CharacterNames", {}).items():
            m = re.match(r"^CN_Extra_(.+)$", key)
            if not m:
                continue
            name = m.group(1).rstrip("?").strip()
            zh = value.get("zh")
            if not zh or not name:
                continue
            entry = self.loc.setdefault(zh, {"en": "", "de": ""})
            if not entry["en"]:
                entry["en"] = name
            if not entry["de"]:
                entry["de"] = name
        self.battleCache = {}
        self.spriteIds = {}     # (Sprite 对象, 颜色) -> spriteId
        self.sprites = []       # spriteId -> {loc, w, h}
        self.spriteMeta = {}    # (文件名, pathId) -> Sprite 元数据
        self.scriptNames = {}
        self.stats = Counter()
        self.npcStates = {}      # Npc 组件 -> 交互状态
        self.talkEvents = {}     # 事件容器 -> 是否有按键触发的页面
        self.waterTints = {}     # 材质 -> 水色（None 表示不是水面着色器）
        self.shaderNames = {}    # 材质 -> 着色器名
        self.dialogueNames = {}  # 事件容器 -> 对话说话人的中文名（None 表示没有）
        self.npcDolls = {}       # (材质, 朝向) -> 合成贴图的 spriteId（None 表示合成失败）
        self.npcDollImages = {}  # (材质, 朝向) -> 合成出的贴图
        self.shaderNames = {}    # 材质 -> 着色器名
        self.tileMinKey = None   # 全部地形层的最低排序键（判定物件画在地形上/下）
        self.includeRuntimeContent = False  # 坏装配场景：收录运行时才激活的物件/POI
        self.playableRect = None  # 坏装配场景：游戏 MapSize 定义的可行走范围

    def getScriptName(self, obj, tt):
        p = tt.get("m_Script")
        key = (obj.assets_file.name, p["m_FileID"], p["m_PathID"]) if p else None
        if key not in self.scriptNames:
            s = deref(obj.assets_file, p) if p else None
            self.scriptNames[key] = s.read_typetree().get("m_ClassName", "?") if s is not None else "?"
        return self.scriptNames[key]

    def readSprite(self, spriteObj, color=None):
        # 返回 Sprite 元数据；color 为 Unity 颜色 dict，非纯白时生成一个着色变体贴图
        key = (spriteObj.assets_file.name, spriteObj.path_id)
        base = self.spriteMeta.get(key)
        if base is None:
            s = spriteObj.read()
            tex = s.m_RD.texture
            spriteBundle = _cabIndex.get(spriteObj.assets_file.name.split(".")[0])
            # 纹理可能在另一个依赖包里：图集阶段需要把两个包一起加载
            if tex.m_FileID == 0:
                texBundle = spriteBundle
            else:
                texStem = spriteObj.assets_file.externals[tex.m_FileID - 1].path.split("/")[-1].split(".")[0]
                texBundle = _cabIndex.get(texStem)
            width = int(round(s.m_Rect.width))
            height = int(round(s.m_Rect.height))
            base = {
                "texBundle": texBundle,
                "loc": (spriteBundle, spriteObj.assets_file.name, spriteObj.path_id),
                "px": s.m_Pivot.x,
                "py": s.m_Pivot.y,
                "w": width / s.m_PixelsToUnits,
                "h": height / s.m_PixelsToUnits,
                "pw": width,
                "ph": height,
            }
            self.spriteMeta[key] = base
        tint = normalizeColor(color)
        # 贴图的身份按对象 + 颜色区分；不同图集里位置相同的格子是不同的图案，不能按坐标合并。
        # 像素完全相同的贴图在合成图集时再共用一个位置
        variantKey = (base["loc"], tint)
        sid = self.spriteIds.get(variantKey)
        if sid is None:
            sid = len(self.sprites)
            self.spriteIds[variantKey] = sid
            self.sprites.append({"loc": base["loc"], "texBundle": base["texBundle"], "w": base["pw"], "h": base["ph"], "color": tint})
        result = dict(base)
        result["id"] = sid
        return result

    def findTeleports(self, obj, depth=0, seen=None):
        if seen is None:
            seen = set()
        if obj is None or getattr(obj, "path_id", 0) == 0 or depth > 7:
            return []
        key = (obj.assets_file.name, obj.path_id)
        if key in seen or obj.type.name != "MonoBehaviour":
            return []
        seen.add(key)
        try:
            tt = obj.read_typetree()
        except Exception:
            return []
        if self.getScriptName(obj, tt) == "TeleportAction":
            return [tt]
        result = []

        def walk(v):
            if isinstance(v, dict):
                if v.get("m_PathID") and "m_FileID" in v:
                    t = deref(obj.assets_file, v)
                    if t is not None:
                        result.extend(self.findTeleports(t, depth + 1, seen))
                else:
                    for x in v.values():
                        walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)

        walk(tt)
        return result

    def resolveTileSprite(self, tilemapObj, tt, tileData):
        arr = tt["m_TileSpriteArray"]
        si = tileData["m_TileSpriteIndex"]
        if 0 <= si < len(arr) and arr[si]["m_RefCount"] > 0:
            sp = deref(tilemapObj.assets_file, arr[si]["m_Data"])
            if sp is not None:
                return sp
        arr = tt["m_TileAssetArray"]
        ai = tileData["m_TileIndex"]
        if 0 <= ai < len(arr) and arr[ai]["m_RefCount"] > 0:
            tobj = deref(tilemapObj.assets_file, arr[ai]["m_Data"])
            if tobj is not None and tobj.type.name == "MonoBehaviour":
                t2 = tobj.read_typetree()
                p = t2.get("m_Sprite") or (t2.get("m_Sprites") or [None])[0]
                if p:
                    return deref(tobj.assets_file, p)
        return None

    def propShader(self, ownerObj, r):
        # 物件材质的着色器名（缓存）；没有材质或无法解析时返回空字符串
        mats = r.get("m_Materials")
        if not mats:
            return ""
        material = deref(ownerObj.assets_file, mats[0])
        if material is None:
            return ""
        key = (material.assets_file.name, material.path_id)
        if key not in self.shaderNames:
            try:
                tt = material.read_typetree()
                shader = deref(material.assets_file, tt.get("m_Shader"))
                self.shaderNames[key] = ((shader.read_typetree().get("m_ParsedForm") or {}).get("m_Name") or "") if shader is not None else ""
            except Exception:
                self.shaderNames[key] = ""
        return self.shaderNames[key]

    def waterTintColor(self, tilemapObj, rend):
        # 图层用的是水面着色器材质时返回材质里的水色（Unity 颜色 dict），否则返回 None
        if not rend or not rend.get("m_Materials"):
            return None
        material = deref(tilemapObj.assets_file, rend["m_Materials"][0])
        if material is None:
            return None
        key = (material.assets_file.name, material.path_id)
        if key not in self.waterTints:
            self.waterTints[key] = readWaterTint(material)
        return self.waterTints[key]

    def extractLayers(self, g, objs, blockers):
        layers = []
        orderCounter = 0
        for o in objs:
            if o.type.name != "Tilemap":
                continue
            tt = g.tt(o)
            if not tt["m_Tiles"]:
                continue
            gid = tt["m_GameObject"]["m_PathID"]
            rend = None
            hasCollider = False
            for co in g.compByGo.get(gid, []):
                if co.type.name == "TilemapRenderer":
                    rend = g.tt(co)
                elif co.type.name == "TilemapCollider2D":
                    hasCollider = True
            ma, mb, mc, md, mtx, mty = g.affine(gid)
            wx, wy, sx, sy, rot = mtx, mty, math.hypot(ma, mc), math.hypot(mb, md), math.degrees(math.atan2(mc, ma))
            scaled = abs(sx - 1.0) > 1e-3 or abs(sy - 1.0) > 1e-3
            rotated = abs(ma - sx) > 1e-3 or abs(mb) > 1e-3 or abs(mc) > 1e-3 or abs(md - sy) > 1e-3
            if rotated:
                self.stats["rotatedTilemaps"] += 1
            ax, ay = tt["m_TileAnchor"]["x"], tt["m_TileAnchor"]["y"]
            goActive = g.active(gid)
            isVisible = goActive and rend is not None and rend["m_Enabled"]
            waterTint = self.waterTintColor(o, rend) if isVisible else None
            if waterTint:
                self.stats["waterLayers"] += 1
            name = g.name(gid)
            if not isVisible:
                # Unity 里未激活对象的 Collider2D 不参与物理：这类层是作者的废稿碰撞层，
                # 不能计入碰撞；只有"对象激活但仅关闭渲染"的层才是游戏中的真实碰撞
                kind = "collision" if (hasCollider and goActive) else "hidden"
            elif CEILING_PATTERN.search(name):
                kind = "ceiling"
            elif OVERLAY_PATTERN.search(name):
                kind = "overlay"
            else:
                kind = "map"
            tiles = []
            layerColor = tt["m_Color"]
            colorArr = tt["m_TileColorArray"]
            for pos, td in tt["m_Tiles"]:
                cellX = ma * pos["x"] + mb * pos["y"] + mtx
                cellY = mc * pos["x"] + md * pos["y"] + mty
                if hasCollider and goActive:
                    blockers.add((int(round(cellX)), int(round(cellY))))
                sp = self.resolveTileSprite(o, tt, td)
                if sp is None:
                    self.stats["tilesWithoutSprite"] += 1
                    continue
                ci = td["m_TileColorIndex"]
                tileColor = colorArr[ci]["m_Data"] if 0 <= ci < len(colorArr) else None
                color = multiplyColor(layerColor, tileColor)
                if waterTint:
                    color = multiplyColor(color, waterTint)
                meta = self.readSprite(sp, color)
                # Sprite 枢轴对齐到格子锚点：本地左下角 = 格子 + 锚点 - 枢轴*尺寸，
                # 再经完整仿射映射到世界（带 180° 旋转的 Tilemap 就靠这一步摆正）
                cornerX = (pos["x"] + ax) - meta["px"] * meta["w"]
                cornerY = (pos["y"] + ay) - meta["py"] * meta["h"]
                lx = ma * cornerX + mb * cornerY + mtx
                ly = mc * cornerX + md * cornerY + mty
                tiles.append((lx, ly, meta["w"] * sx, meta["h"] * sy, meta["id"]))
            if not tiles:
                continue
            sortKey = (rend["m_SortingLayer"], rend["m_SortingOrder"]) if rend else (0, 0)
            layers.append({"name": name, "kind": kind, "sortKey": sortKey, "order": orderCounter, "tiles": tiles, "scaled": scaled})
            orderCounter += 1
        return layers

    def rasterizeEdges(self, g, objs, blockers):
        # EdgeCollider2D 是线段碰撞（藏身处时间地穴的地图边界就靠它）：
        # 把每条线段按约 1/4 格步长光栅化成格子，补上 TilemapCollider2D 覆盖不到的边界
        for o in objs:
            if o.type.name != "EdgeCollider2D":
                continue
            tt = g.tt(o)
            gid = tt["m_GameObject"]["m_PathID"]
            if not tt.get("m_Enabled", 1) or tt.get("m_IsTrigger", 0) or not g.active(gid):
                continue
            a, b, c, d, tx, ty = g.affine(gid)
            pts = [(a * p["x"] + b * p["y"] + tx, c * p["x"] + d * p["y"] + ty) for p in tt["m_Points"]]
            for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
                steps = max(1, int(max(abs(x2 - x1), abs(y2 - y1)) * 4))
                for i in range(steps + 1):
                    t = i / steps
                    blockers.add((int(round(x1 + (x2 - x1) * t)), int(round(y1 + (y2 - y1) * t))))

    def classifyProp(self, g, gid):
        # 返回物件类别：map 装饰 / npc / chest 宝箱 / save 存档点 / enemy 敌人 / other 其它；None 表示不导出
        chain = g.chain(gid)
        if not chain:
            return None
        scripts = set()
        for c in chain:
            for comp in g.compByGo.get(c, []):
                if comp.type.name == "MonoBehaviour":
                    scripts.add(self.getScriptName(comp, g.tt(comp)))
        if "Npc" in scripts:
            # 能对话的 NPC 归 npc，只是站着或走动的路人归 npcPassive（默认不显示）
            return "npc" if self.chainHasInteractiveNpc(g, chain) else "npcPassive"
        if "EnemyNPC" in scripts:
            return "enemy"
        if "Loot" in scripts:
            return "chest"
        if scripts & {"SavePoint", "FastTravelSavePoint"}:
            return "save"
        if scripts & CAMERA_FOLLOW_SCRIPTS:
            return None
        if PROP_EXCLUDED_NAME.match(g.name(gid)):
            return None
        root = g.name(chain[-1])
        if root in EXCLUDED_ROOTS or root.startswith("Global Light"):
            return None
        if root == "--->Map":
            return "map"
        if root.startswith("--->") or STORY_ROOT_PATTERN.match(root):
            return "other"
        return "map"

    def extractProps(self, g, objs):
        # 非 Tilemap 的物件（SpriteRenderer），排除 UI / 相机 / 玩家
        props = []
        for o in objs:
            if o.type.name != "SpriteRenderer":
                continue
            r = g.tt(o)
            gid = r["m_GameObject"]["m_PathID"]
            # 坏装配场景（运行时才启用的物件）也收录未激活的渲染器
            if not r["m_Enabled"] or g.hasUiAncestor(gid):
                continue
            if not g.active(gid) and not getattr(self, "includeRuntimeContent", False):
                continue
            category = self.classifyProp(g, gid)
            if category is None:
                continue
            shader = self.propShader(o, r)
            if shader and "forestshadowsshader" in shader.lower().replace(" ", ""):
                # “森林阴影”是一块覆盖整片区域的特效底板：白色 Square 贴图靠着色器压暗，原样画出来是一大块白色
                self.stats["shadowQuadsSkipped"] += 1
                continue
            sp = deref(o.assets_file, r["m_Sprite"])
            if sp is None:
                self.stats["propsWithoutSprite"] += 1
                continue
            meta = self.readSprite(sp, r["m_Color"])
            # NPC 的占位模板贴图换成纸娃娃合成的真实外观（材质取自 Npc 组件 mainSprite 指向的渲染器）
            if category in ("npc", "npcPassive") and sp.read().m_Name.startswith("Template"):
                npcTT = None
                for c in g.chain(gid):
                    for comp in g.compByGo.get(c, []):
                        ct = g.tt(comp)
                        if comp.type.name == "MonoBehaviour" and self.getScriptName(comp, ct) == "Npc":
                            npcTT = ct
                            break
                    if npcTT:
                        break
                if npcTT:
                    main = deref(o.assets_file, npcTT.get("mainSprite"))
                    if main is not None:
                        sid = self.npcDollSid(main, npcTT.get("initialFacingDirection", 0) or 0)
                        if sid is not None:
                            meta = dict(meta)
                            meta["id"] = sid
            pa, pb, pc, pd, ptx, pty = g.affine(gid)
            sx, sy = math.hypot(pa, pc), math.hypot(pb, pd)
            rot = math.degrees(math.atan2(pc, pa))
            wx, wy = ptx, pty
            sortKey = (r["m_SortingLayer"], r["m_SortingOrder"])
            if abs(rot) > 0.5:
                self.stats["rotatedProps"] += 1
            mirrored = (pa * pd - pb * pc) < 0
            if mirrored:
                self.stats["mirroredProps"] += 1
            w, h = meta["w"], meta["h"]
            if r["m_DrawMode"] != 0:
                w, h = r["m_Size"]["x"], r["m_Size"]["y"]
            # 负缩放/父链镜像相当于翻转绘制：轴方向符号从仿射矩阵里分解出来
            ra = math.radians(rot)
            ex = 1.0 if (pa * math.cos(ra) + pc * math.sin(ra)) >= 0 else -1.0
            ey = 1.0 if (pd * math.cos(ra) - pb * math.sin(ra)) >= 0 else -1.0
            flipX = bool(r["m_FlipX"]) ^ (ex < 0)
            flipY = ey < 0
            ninety = min(abs(abs(rot) - 90), abs(abs(rot) - 270)) <= 1.0
            if abs(abs(rot) - 180.0) <= 1.0:
                # 180° 旋转恰好等于两次翻转，可以精确表达
                flipX = not flipX
                flipY = not flipY
            # 世界框：枢轴±两角经仿射取 min/max；0°/180° 与镜像情形等价于旧公式
            xs, ys = [], []
            for vx in (-meta["px"] * w, (1.0 - meta["px"]) * w):
                for vy in (-meta["py"] * h, (1.0 - meta["py"]) * h):
                    xs.append(pa * vx + pb * vy + ptx)
                    ys.append(pc * vx + pd * vy + pty)
            lx, ly = min(xs), min(ys)
            pw, ph = (h * sy, w * sx) if ninety else (w * sx, h * sy)
            if ninety:
                # 90° 旋转无法用翻转换算：按外接框摆放，贴图本身不转
                self.stats["rotatedProps90"] += 1
            # 大型图：挂在氛围/雾/背景/剧情节点下的是覆盖特效（如章节幻象的整屏紫雾），
            # 其余（如整栋建筑）仍是地图装饰。
            # 但排序画在全部地形之下的超大图是"地面底图"（如 Licht der Göttin 以太场的
            # Corparias 遗址背景），必须保留为地图装饰，由既有的 back 通道画在地形之下；
            # 这类底图不参与包围盒计算（环境底图，如同雾板），否则会扰动全游戏传送推断
            backdrop = False
            if category in ("map", "other") and max(pw, ph) > OVERSIZE_PROP_CELLS:
                aboveTerrain = self.tileMinKey is None or sortKey >= self.tileMinKey
                chainNames = [g.name(c) for c in g.chain(gid)]
                if any(OVERSIZE_OVERLAY_PATTERN.search(n) for n in chainNames) and aboveTerrain:
                    category = "overlay"
                elif not aboveTerrain:
                    backdrop = True
            props.append({
                "lx": lx, "ly": ly, "w": pw, "h": ph, "id": meta["id"],
                "flip": (1 if flipX else 0) | (2 if flipY else 0),
                "sortKey": sortKey,
                "root": PROP_CATEGORY_INDEX[category],
                "backdrop": backdrop,
            })
        return props

    def propItemCells(self, item):
        # 物件条目的最长边（格）：[px, py, sid, flip(, dw, dh)]，缩放条目直接用绘制宽高，否则查精灵原始尺寸
        if len(item) >= 6:
            return max(item[4], item[5]) / PIXELS_PER_CELL
        sprite = self.sprites[item[2]]
        return max(sprite["w"], sprite["h"]) / PIXELS_PER_CELL

    def classifyEvent(self, g, comp):
        # 一个事件组件的状态：事件里有一页是“按键触发”且带动作才算能对话；有页但都是自动触发的归 autoOnly
        tt = g.tt(comp)
        if not tt["m_Enabled"]:
            self.stats["npcEventComponentDisabled"] += 1
        reference = tt.get("events")
        pathId = reference["m_PathID"] if isinstance(reference, dict) else getattr(reference, "m_PathID", 0)
        container = deref(comp.assets_file, reference)
        if container is None:
            return "eventUnresolved" if pathId else "eventEmpty"
        eventKey = (container.assets_file.name, container.path_id)
        if eventKey not in self.talkEvents:
            hasTalkPage = False
            for ref in container.read_typetree().get("eventPages", []):
                page = deref(container.assets_file, ref)
                pageTt = page.read_typetree() if page is not None else {}
                if pageTt.get("_triggerType") == TRIGGER_ACTION_BUTTON and pageTt.get("_actions"):
                    hasTalkPage = True
                    break
            self.talkEvents[eventKey] = hasTalkPage
        return "interactive" if self.talkEvents[eventKey] else "autoOnly"

    def npcDollSid(self, rendererObj, facing, npcTT=None):
        # 把 NPC 的占位模板贴图换成纸娃娃合成的真实外观，返回合成贴图的 spriteId（失败返回 None）。
        # rendererObj 是 Npc 组件 mainSprite 指向的渲染器（通常在预制件文件里），材质挂在它身上
        r = rendererObj.read_typetree()
        mats = r.get("m_Materials")
        if not mats:
            return None
        mat = deref(rendererObj.assets_file, mats[0])
        if mat is None:
            return None
        bundle = _cabIndex.get(mat.assets_file.name.split(".")[0])
        variant = ("npcdoll", bundle, mat.assets_file.name, mat.path_id, int(facing))
        if variant in self.npcDolls:
            return self.npcDolls[variant]
        sid = None
        try:
            animObj = deref(rendererObj.assets_file, npcTT.get("_anim")) if npcTT else None
            bodyImg = resolveNpcBodyTemplate(animObj)
            image = compositeNpcDoll(mat, int(facing), bodyImg=bodyImg)
            if image is not None:
                sid = len(self.sprites)
                self.spriteIds[variant] = sid
                self.sprites.append({"doll": [bundle, mat.assets_file.name, mat.path_id, int(facing)],
                                     "w": image.width, "h": image.height, "color": None})
                self.npcDollImages[(bundle, mat.assets_file.name, mat.path_id, int(facing))] = image
        except Exception as e:
            print(f"  NPC 纸娃娃合成失败 {mat.assets_file.name[:12]}/{mat.path_id}: {repr(e)[:80]}")
        self.npcDolls[variant] = sid
        return sid

    def speakerFromEvents(self, g, gid, npcObj):
        # NPC 对象名对不上名表时，从它事件对话的说话人本地化条目取中文名（游戏里显示的就是这个名字）。
        # 文本框里记录的是本地化条目 id 和德文说话人名
        containers = []
        for c in g.descendants(gid):
            for comp in g.compByGo.get(c, []):
                tt = g.tt(comp)
                if comp.type.name == "MonoBehaviour" and self.getScriptName(comp, tt) == "Event":
                    container = deref(comp.assets_file, tt.get("events"))
                    if container is not None:
                        containers.append(container)
        names = Counter()
        deNames = Counter()
        seen = set()

        def walk(obj, depth):
            key = (obj.assets_file.name, obj.path_id)
            if key in seen or depth > 6:
                return
            seen.add(key)
            tt = obj.read_typetree()
            if "localizedName" in tt:
                ref = (tt.get("localizedName") or {}).get("m_TableEntryReference") or {}
                keyId = ref.get("m_KeyId")
                zh = self.characterNames.nameByEntryId(keyId)
                if zh:
                    names[zh] += 1
                else:
                    de = tt.get("characterName")
                    if de:
                        deNames[de] += 1
            for v in tt.values():
                refs = v if isinstance(v, list) else [v]
                for r in refs:
                    if isinstance(r, dict) and r.get("m_PathID") and "m_FileID" in r:
                        t = deref(obj.assets_file, r)
                        if t is not None and t.type.name == "MonoBehaviour":
                            walk(t, depth + 1)

        for container in containers:
            walk(container, 0)
        if names:
            return names.most_common(1)[0][0]
        for de, n in deNames.most_common():
            zh = self.characterNames.nameByDe(de)
            if zh:
                return zh
        return None

    def classifyNpc(self, g, npcObj):
        # 判断一个 NPC 能否对话。事件组件挂在 NPC 自己的对象上，少数挂在它的子对象上（例如 Sprite，或跟着 NPC
        # 移动的 Event_ 触发器）；事件分成若干页，每页有自己的触发方式，没有事件组件、事件内容为空、或所有页都是
        # 自动触发的，按键都不会有反应。返回 interactive / noEvent / eventEmpty / eventUnresolved / autoOnly
        key = (npcObj.assets_file.name, npcObj.path_id)
        if key in self.npcStates:
            return self.npcStates[key]
        gid = g.tt(npcObj)["m_GameObject"]["m_PathID"]
        best = "noEvent"
        byChild = False
        ignoreActive = getattr(self, "includeRuntimeContent", False)
        for c in g.descendants(gid):
            if not g.active(c) and not ignoreActive:
                continue
            for comp in g.compByGo.get(c, []):
                if comp.type.name != "MonoBehaviour" or self.getScriptName(comp, g.tt(comp)) != "Event":
                    continue
                state = self.classifyEvent(g, comp)
                if NPC_STATE_RANK.index(state) > NPC_STATE_RANK.index(best):
                    best = state
                    byChild = c != gid
        if best in INTERACTIVE_NPC_STATES and byChild:
            self.stats["npcInteractiveByChildEvent"] += 1
        self.npcStates[key] = best
        return best

    def chainHasInteractiveNpc(self, g, chain):
        # 物件本身或它的上级对象上挂着的 NPC 是否可交互
        for c in chain:
            for comp in g.compByGo.get(c, []):
                if comp.type.name == "MonoBehaviour" and self.getScriptName(comp, g.tt(comp)) == "Npc":
                    return self.classifyNpc(g, comp) in INTERACTIVE_NPC_STATES
        return True

    def extractPois(self, g, objs):
        # 兴趣点：存档点、快速旅行点、宝箱、NPC
        pois = []
        for o in objs:
            if o.type.name != "MonoBehaviour":
                continue
            tt = g.tt(o)
            script = self.getScriptName(o, tt)
            if script not in ("Npc", "EnemyNPC", "Loot", "SavePoint", "FastTravelSavePoint"):
                continue
            gid = tt["m_GameObject"]["m_PathID"]
            # 坏装配场景（运行时才启用的内容）也收录未激活的 POI
            if not g.active(gid) and not getattr(self, "includeRuntimeContent", False):
                continue
            wx, wy, _, _, _ = g.world(gid)
            if script == "Npc":
                # 能对话的才是 NPC 图层，其余归“不交互的 NPC”
                npcState = self.classifyNpc(g, o)
                self.stats["npc." + npcState] += 1
                kind = "npc" if npcState in INTERACTIVE_NPC_STATES else "npcPassive"
                rawName = g.name(gid)
                chineseName = self.characterNames.lookup(rawName)
                if not chineseName:
                    # 对象名对不上名表时，用事件对话里说话人的名字（游戏里显示的就是它）
                    chineseName = self.speakerFromEvents(g, gid, o)
                    if chineseName:
                        self.stats["npcNamedByDialogue"] += 1
                if not chineseName:
                    # 仍无中文名：按德文译名表翻译（tools/name_zh.json）
                    chineseName = self.characterNames.translateRaw(rawName)
                    if chineseName:
                        self.stats["npcNamedByTranslation"] += 1
                # 找到中文名时把对象原名留在说明里，方便对照
                name = chineseName or cleanNpcName(rawName)
                detail = cleanNpcName(rawName) if chineseName else ""
            elif script == "EnemyNPC":
                kind = "enemy"
                name, detail = self.describeEnemy(o, tt)
            elif script == "Loot":
                kind, name = "chest", "宝箱"
                detail = self.describeLoot(o, tt)
            elif script == "FastTravelSavePoint":
                kind, name, detail = "fastTravel", "快速旅行点", ""
            else:
                kind, name, detail = "save", "存档点", ""
            pois.append({"x": wx, "y": wy, "k": kind, "n": name, "d": detail})
        return pois

    def recordLoc(self, zh, en, de):
        # 记录组合名（多种敌人"甲、乙"、宝箱内容"物品 ×2、物品 ×1"）的三语整体条目
        if zh and zh not in self.loc:
            self.loc[zh] = {"en": en or "", "de": de or ""}

    def rebuildLocFor(self, text):
        # --from-cache 模式下组合名的三语条目没在提取时记录，这里按同样的拼接规则离线重建：
        # 按"、"分段，每段是"名字"或"名字 ×数量"，逐段查三语表后重新拼接
        if not text or text in self.loc:
            return
        zhParts = text.split("、")
        enParts = []
        deParts = []
        for part in zhParts:
            name, sep, amount = part.rpartition("×")
            name = name.strip() if sep else part
            entry = self.loc.get(name)
            if entry is None:
                return
            suffix = ("×" + amount.strip()) if sep else ""
            enParts.append((entry.get("en") or name) + (" ×" + amount.strip() if sep else ""))
            deParts.append((entry.get("de") or name) + suffix)
        self.recordLoc(text, ", ".join(enParts), ", ".join(deParts))

    def describeEnemy(self, obj, tt):
        # 汇总这个敌人全部战斗组合里出现的敌人种类，等级取自敌人资产（SO_EnemyCharacter）的 level 字段
        found = OrderedDict()
        for entry in tt.get("battleData", []):
            battle = deref(obj.assets_file, entry)
            if battle is None:
                continue
            battleKey = (battle.assets_file.name, battle.path_id)
            if battleKey not in self.battleCache:
                self.battleCache[battleKey] = battle.read_typetree()
            for e in self.battleCache[battleKey].get("enemies", []):
                enemy = deref(battle.assets_file, e.get("enemy")) if isinstance(e, dict) else None
                if enemy is None:
                    continue
                ett = enemy.read_typetree()
                key = ett.get("nameKey") or ett.get("m_Name", "?")
                found.setdefault(key, (int(ett.get("level", 0)), int(ett.get("boss", 0))))
        if not found:
            return "敌人", ""
        names = []
        enNames = []
        deNames = []
        for key in found:
            localized = self.enemyByKey.get(key, {})
            zh = localized.get("zh") or localized.get("de") or key
            names.append(zh)
            enNames.append(localized.get("en") or zh)
            deNames.append(localized.get("de") or zh)
        joined = "、".join(names)
        self.recordLoc(joined, ", ".join(enNames), ", ".join(deNames))
        levels = sorted({v[0] for v in found.values() if v[0]})
        detail = ""
        if len(levels) == 1:
            detail = f"Lv.{levels[0]}"
        elif levels:
            detail = f"Lv.{levels[0]}–{levels[-1]}"
        if any(v[1] for v in found.values()):
            detail += " · Boss"
        return joined, detail

    def getItemNames(self, item):
        # 物品的三语名：{zh, en, de}。物品资产里名为 xxxName 的本地化字段指向物品名表；查不到时用资产原名
        key = (item.assets_file.name, item.path_id)
        if key not in self.itemNames:
            tt = item.read_typetree()
            names = {"zh": tt.get("m_Name", "?"), "en": "", "de": ""}
            for fieldName, value in tt.items():
                fieldNameLower = fieldName.lower()
                if "name" not in fieldNameLower or "desc" in fieldNameLower or not isinstance(value, dict):
                    continue
                reference = value.get("m_TableEntryReference")
                if not isinstance(reference, dict):
                    continue
                entry = self.itemTable.get(reference.get("m_Key")) or self.itemById.get(reference.get("m_KeyId"))
                if entry:
                    names = {
                        "zh": entry.get("zh") or entry.get("de") or names["zh"],
                        "en": entry.get("en") or "",
                        "de": entry.get("de") or "",
                    }
                    break
            self.itemNames[key] = names
        return self.itemNames[key]

    def getItemName(self, item):
        return self.getItemNames(item)["zh"]

    def describeLoot(self, obj, tt):
        # 宝箱内容："物品名 ×数量"，中文用顿号连接，英文/德文用逗号连接并记录三语条目
        zhParts = []
        enParts = []
        deParts = []
        for entry in tt.get("items", []):
            item = deref(obj.assets_file, entry.get("item")) if isinstance(entry, dict) else None
            if item is None:
                continue
            amount = entry.get("amount", 1)
            names = self.getItemNames(item)
            zhParts.append(f"{names['zh']} ×{amount}")
            enParts.append(f"{names['en'] or names['zh']} ×{amount}")
            deParts.append(f"{names['de'] or names['zh']} ×{amount}")
        joined = "、".join(zhParts)
        self.recordLoc(joined, ", ".join(enParts), ", ".join(deParts))
        return joined

    def extractTeleports(self, g, objs):
        # 传送点：事件页里带 TeleportAction 的事件。“常规”传送默认显示：动作直接挂在页上，且事件名含 teleport，
        # 或触发方式是按键(0) / 玩家碰到(1)——走到出口按确认键传送，同样是玩家日常用的传送；
        # 其余归“剧情”传送，默认隐藏：自动 / 并行 / 脚本 / 道具触发的直接传送，以及藏在过场时间线里的位置搬迁
        result = []
        for o in objs:
            if o.type.name != "MonoBehaviour":
                continue
            tt = g.tt(o)
            if self.getScriptName(o, tt) != "Event":
                continue
            gid = tt["m_GameObject"]["m_PathID"]
            name = g.name(gid)
            named = "teleport" in name.lower()
            container = deref(o.assets_file, tt.get("events"))
            if container is None:
                continue
            # 先按页收集：direct = 传送动作直接挂在本页动作里的；
            # 藏在过场时间线或引用事件里的传送是剧情搬迁。
            # 同一个事件里只要有一页带直接传送（如龙岩8段"nach Süden"的常驻出口页），
            # 其余页里翻出来的间接传送就都算剧情搬迁，免得同一坐标冒出指向不同的常驻传送
            pageInfos = []
            hasDirect = False
            for ref in container.read_typetree().get("eventPages", []):
                page = deref(container.assets_file, ref)
                if page is None:
                    continue
                ptt = page.read_typetree()
                direct = []
                for a in ptt.get("_actions", []):
                    t = deref(page.assets_file, a)
                    if t is not None and self.getScriptName(t, t.read_typetree()) == "TeleportAction":
                        direct.append(t.read_typetree())
                if direct:
                    walkable = named or ptt.get("_triggerType") in TRIGGER_WALKABLE
                    hasDirect = True
                    isDirect = True
                else:
                    walkable = named
                    direct = self.findTeleports(page)
                    isDirect = False
                pageInfos.append((direct, walkable, isDirect))
            for found, walkable, isDirect in pageInfos:
                # 有直接传送页的事件，间接翻出来的传送一律算剧情搬迁
                s = 0 if (walkable and (isDirect or not hasDirect)) else 1
                for t in found:
                    wx, wy, _, _, _ = g.world(gid)
                    target = self.guidToScene.get(t["map"]["m_AssetGUID"])
                    result.append({
                        "x": wx, "y": wy, "n": name,
                        "guid": t["map"]["m_AssetGUID"],
                        "to": target[len(MAP_ROOT):-6] if target and target.startswith(MAP_ROOT) else None,
                        "tx": t["position"]["x"], "ty": t["position"]["y"],
                        "s": s,
                    })
        # 同一坐标、同名、同目标的重复条目只留一条；常规(s=0)优先于剧情(s=1)
        best = {}
        for t in result:
            key = (round(t["x"], 2), round(t["y"], 2), t["n"], t["to"], round(t["tx"], 3), round(t["ty"], 3))
            if key not in best or t["s"] < best[key]["s"]:
                best[key] = t
        return list(best.values())

    def roomAssemblyBroken(self, g, layers, pois, teleports):
        # 探测"物件在原位、瓦片层被翻转跑偏"的坏装配（如 2463年前的洛朗 6：作者先摆好
        # 书架/传送点，之后才旋转瓦片层）：锚点（常规传送点 + 可交互 POI）几乎全部悬空，
        # 附近 2 格内既没有地面瓦片也没有碰撞瓦片
        anchors = [(t["x"], t["y"]) for t in teleports if t["s"] == 0]
        anchors += [(p["x"], p["y"]) for p in pois if p["k"] in ("npc", "chest", "save", "fastTravel")]
        if len(anchors) < 4:
            return False
        cells = set()
        for L in layers:
            if L["kind"] not in ("map", "collision"):
                continue
            for (lx, ly, w, h, _) in L["tiles"]:
                cells.add((int(round(lx + w / 2)), int(round(ly + h / 2))))
        covered = 0
        for ax, ay in anchors:
            cx, cy = int(round(ax)), int(round(ay))
            if any((cx + dx, cy + dy) in cells for dx in (-2, -1, 0, 1, 2) for dy in (-2, -1, 0, 1, 2)):
                covered += 1
        return covered < 0.4 * len(anchors)

    def computeBase(self, layers, props, teleports, pois):
        # 输出包围盒：地形层为主体，只并入邻近的物件 / 传送点 / 固定设施；远处孤立的物体不纳入
        base = None
        for L in layers:
            if L["kind"] in ("map", "overlay"):
                for (lx, ly, w, h, _) in L["tiles"]:
                    base = unionBounds(base, (lx, ly, lx + w, ly + h))
        extra = [(p["lx"], p["ly"], p["lx"] + p["w"], p["ly"] + p["h"]) for p in props
                 if p["root"] == PROP_CATEGORY_INDEX["map"] and not p.get("backdrop")]
        extra += [(t["x"] - 1, t["y"] - 1, t["x"] + 1, t["y"] + 1) for t in teleports if t["s"] == 0]
        extra += [(p["x"] - 1, p["y"] - 1, p["x"] + 1, p["y"] + 1) for p in pois if p["k"] in ("save", "fastTravel", "chest")]
        if base is None and extra:
            base = list(extra.pop(0))
        if base is None:
            for L in layers:
                for (lx, ly, w, h, _) in L["tiles"]:
                    base = unionBounds(base, (lx, ly, lx + w, ly + h))
        if base is None:
            return None
        mergeNearBounds(base, extra, NEAR_GAP_CELLS)
        return base

    def extractScene(self, objs, forceRawAssembly=False):
        g = SceneGraph(objs)
        self.playableRect = None
        self.includeRuntimeContent = bool(forceRawAssembly)
        g.forceRaw = bool(forceRawAssembly)
        self.lastFlagged = False
        blockers = set()
        layers = self.extractLayers(g, objs, blockers)
        self.tileMinKey = min((L["sortKey"] for L in layers), default=None)
        self.rasterizeEdges(g, objs, blockers)
        props = self.extractProps(g, objs)
        teleports = self.extractTeleports(g, objs)
        pois = self.extractPois(g, objs)
        inferBounds = None
        flagged = False
        if not forceRawAssembly and self.roomAssemblyBroken(g, layers, pois, teleports):
            # 房间装配坏图（作者先摆物件、后旋转/挪动了瓦片层，游戏运行时再拼装）：
            # 本轮先按游戏序列化状态提取（保证全游戏传送配对的评分输入一致），
            # 主流程随后会对这类场景做"原始帧装配"的二次提取与拼接
            flagged = True
            self.lastFlagged = True
            self.stats["rawRoomAssembly"] += 1
            inferBounds = self.computeBase(layers, props, teleports, pois)
        if forceRawAssembly:
            # 原始帧装配：把游戏定义的可行走范围读出来，供裁剪使用
            controller = findMapController(g, objs)
            if controller:
                size = controller.get("<MapSize>k__BackingField") or {}
                off = controller.get("mapOffset") or {}
                if size.get("x") and size.get("y"):
                    self.playableRect = [off.get("x", 0.0), off.get("y", 0.0),
                                         off.get("x", 0.0) + size["x"], off.get("y", 0.0) + size["y"]]
        base = self.computeBase(layers, props, teleports, pois)
        if base is None:
            return None
        if inferBounds is None:
            inferBounds = base
        # 坏装配场景：可行走矩形并入裁剪范围（活动区的美术/物件/POI 由此保住）
        if self.playableRect is not None:
            base = unionBounds(base, self.playableRect)
            mergeNearBounds(base, [tuple(self.playableRect)], NEAR_GAP_CELLS)
        x0 = math.floor(base[0]) - MARGIN_CELLS
        y0 = math.floor(base[1]) - MARGIN_CELLS
        x1 = math.ceil(base[2]) + MARGIN_CELLS
        y1 = math.ceil(base[3]) + MARGIN_CELLS
        def overlaps(lx, ly, w, h):
            return lx < x1 and ly < y1 and lx + w > x0 and ly + h > y0

        layers = [L for L in layers if any(overlaps(lx, ly, w, h) for (lx, ly, w, h, _) in L["tiles"])]
        for L in layers:
            L["tiles"] = [t for t in L["tiles"] if overlaps(t[0], t[1], t[2], t[3])]
        props = [p for p in props if overlaps(p["lx"], p["ly"], p["w"], p["h"])]
        teleports = [t for t in teleports if overlaps(t["x"] - 1, t["y"] - 1, 2, 2)]
        pois = [p for p in pois if overlaps(p["x"] - 1, p["y"] - 1, 2, 2)]
        blockers = {(cx, cy) for (cx, cy) in blockers if overlaps(cx, cy, 1, 1)}

        def toPx(lx, ly, h):
            return int(round((lx - x0) * PIXELS_PER_CELL)), int(round((y1 - ly - h) * PIXELS_PER_CELL))

        # 绘制顺序：tile 层与装饰物组按排序层/排序值统一排序
        drawItems = []
        outLayers = []
        propGroups = defaultdict(list)
        for L in layers:
            flat = []
            if L["scaled"]:
                # 缩放过的图层：格子按缩放后的尺寸绘制，每个格子多存目标宽高（像素）
                for (lx, ly, w, h, sid) in L["tiles"]:
                    px, py = toPx(lx, ly, h)
                    flat.extend([px, py, sid, round(w * PIXELS_PER_CELL), round(h * PIXELS_PER_CELL)])
                outLayers.append({"n": L["name"], "k": L["kind"], "s": 1, "t": flat})
            else:
                for (lx, ly, w, h, sid) in L["tiles"]:
                    px, py = toPx(lx, ly, h)
                    flat.extend([px, py, sid])
                outLayers.append({"n": L["name"], "k": L["kind"], "t": flat})
            drawItems.append((L["sortKey"], 0, len(outLayers) - 1))
        for p in sorted(props, key=lambda p: (p["sortKey"], -p["ly"])):
            px, py = toPx(p["lx"], p["ly"], p["h"])
            item = [px, py, p["id"], p["flip"]]
            sprite = self.sprites[p["id"]]
            dw, dh = round(p["w"] * PIXELS_PER_CELL), round(p["h"] * PIXELS_PER_CELL)
            if abs(dw - sprite["w"]) > 1 or abs(dh - sprite["h"]) > 1:
                # 缩放过的物件：多存绘制宽高（像素），网页按这个尺寸画
                item.extend([dw, dh])
            propGroups[(p["sortKey"], p["root"])].append(item)
        outGroups = []
        # 全部地形层的最低排序键：排序比它还低的物件组，游戏里画在地面之下
        tileKeys = [L["sortKey"] for L in layers]
        tileMinKey = min(tileKeys) if tileKeys else None
        for (sortKey, root), items in propGroups.items():
            # 地图装饰里排序低于全部地形层的超大图（如卡桑山脉山顶火山口的天空底图）：
            # 游戏中画在地面之下、从地形镂空处露出；归入 back 通道，网页先画它再画地形
            if (root == PROP_CATEGORY_INDEX["map"] and tileMinKey is not None and sortKey < tileMinKey
                    and any(self.propItemCells(item) > OVERSIZE_PROP_CELLS for item in items)):
                root = PROP_CATEGORY_INDEX["back"]
            outGroups.append({"r": root, "t": items})
            drawItems.append((sortKey, 1, len(outGroups) - 1))
        drawItems.sort(key=lambda item: (item[0], item[1]))
        flatBlockers = []
        for (cx, cy) in sorted(blockers):
            flatBlockers.extend([(cx - x0) * PIXELS_PER_CELL, (y1 - cy - 1) * PIXELS_PER_CELL])
        return {
            "w": (x1 - x0) * PIXELS_PER_CELL,
            "h": (y1 - y0) * PIXELS_PER_CELL,
            "x0": x0, "y1": y1,
            "layers": outLayers,
            "groups": outGroups,
            "draw": [[t, i] for (_, t, i) in drawItems],
            "blockers": flatBlockers,
            # 推断用的范围：坏装配场景保持第一次推导结果（与其它版本评分输入一致）
            "_bounds": tuple(inferBounds),
            "_rawAssembly": flagged,
            "teleports": [
                {
                    "x": toPx(t["x"], t["y"], 0)[0], "y": toPx(t["x"], t["y"], 0)[1],
                    "n": t["n"], "guid": t["guid"], "to": t["to"], "tx": t["tx"], "ty": t["ty"], "s": t["s"],
                }
                for t in teleports
            ],
            "pois": [
                {
                    "x": toPx(p["x"], p["y"], 0)[0], "y": toPx(p["x"], p["y"], 0)[1],
                    "k": p["k"], "n": p["n"], "d": p["d"],
                }
                for p in pois
            ],
        }

# ---------- 图集 ----------

def restoreSpriteSize(source, sprite, width, height):
    # 游戏打包时会把贴图四周的透明边裁掉，并记下裁剪后的小图在原始尺寸里的位置；这里把它放回原处
    if source.size == (width, height):
        return source
    offsetX, offsetY = sprite.m_RD.textureRectOffset.x, sprite.m_RD.textureRectOffset.y
    px = int(round(offsetX))
    py = int(round(height - offsetY - source.height))
    if px < 0 or py < 0 or px + source.width > width or py + source.height > height:
        return source.resize((width, height), Image.NEAREST)
    full = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    full.alpha_composite(source, (px, py))
    return full


def buildAtlas(sprites, atlasDir, dollImages=None):
    # 合成贴图图集。贴图按实际像素内容去重：逐个 Sprite 对象取图，补回裁掉的透明边并着色后计算摘要，
    # 像素完全相同的贴图共用图集里的一个位置。不同图集里坐标相同的格子是不同图案，不能按坐标合并。
    # sprites 里带 "doll" 的是 NPC 纸娃娃合成贴图，图像从 dollImages（合成缓存）里取
    dollImages = dollImages or {}
    byLoc = defaultdict(list)
    textureBundles = defaultdict(set)
    for i, sp in enumerate(sprites):
        if sp.get("doll"):
            continue
        byLoc[tuple(sp["loc"])].append(i)
        textureBundles[sp["loc"][0]].add(sp["texBundle"])
    uniqueImages = []
    uniqueIndex = {}
    slotOf = [0] * len(sprites)
    failed = 0

    def addImage(img, i, tint):
        if tint:
            img = ImageChops.multiply(img, Image.new("RGBA", img.size, tint))
        digest = hashlib.blake2b(img.tobytes(), digest_size=16).digest()
        key = (img.size, digest)
        index = uniqueIndex.get(key)
        if index is None:
            index = len(uniqueImages)
            uniqueIndex[key] = index
            uniqueImages.append(img)
        slotOf[i] = index

    for i, sp in enumerate(sprites):
        if not sp.get("doll"):
            continue
        img = dollImages.get(tuple(sp["doll"]))
        if img is None:
            # --from-cache 重建时合成贴图不在缓存里，用透明占位（正常全量提取不受影响）
            img = Image.new("RGBA", (sp["w"], sp["h"]), (0, 0, 0, 0))
        addImage(img, i, sp.get("color"))
    for spriteBundle in sorted(textureBundles):
        # 纹理可能位于另一个依赖包：把贴图所在的包和它用到的纹理包一起加载进同一个环境
        loadNames = [spriteBundle] + sorted(b for b in textureBundles[spriteBundle] if b and b != spriteBundle)
        env = UnityPy.load(*[os.path.join(BUNDLE_DIR, name) for name in loadNames if name])
        fileIndex = {}
        for bundleFile in env.files.values():
            for name, sf in bundleFile.files.items():
                if hasattr(sf, "objects"):
                    fileIndex[name] = sf
        for (bundle, fileName, pathId), ids in byLoc.items():
            if bundle != spriteBundle:
                continue
            sf = fileIndex.get(fileName)
            obj = sf.objects.get(pathId) if sf is not None else None
            if obj is None:
                failed += len(ids)
                continue
            try:
                sprite = obj.read()
                source = sprite.image
            except Exception as e:
                failed += len(ids)
                print(f"  贴图读取失败 {fileName[:12]}/{pathId}: {repr(e)[:80]}")
                continue
            if source.mode != "RGBA":
                source = source.convert("RGBA")
            for i in ids:
                img = restoreSpriteSize(source, sprite, sprites[i]["w"], sprites[i]["h"])
                addImage(img, i, sprites[i].get("color"))
        env = None
    # shelf 打包：按高度分组逐行摆放
    sheets = [Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 0))]
    layout = [None] * len(uniqueImages)
    x = y = shelfHeight = 0
    for index in sorted(range(len(uniqueImages)), key=lambda k: (-uniqueImages[k].height, -uniqueImages[k].width)):
        img = uniqueImages[index]
        w, h = img.size
        if x + w + 1 > ATLAS_SIZE:
            x = 0
            y += shelfHeight + 1
            shelfHeight = 0
        if y + h + 1 > ATLAS_SIZE:
            sheets.append(Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 0)))
            x = y = shelfHeight = 0
        layout[index] = (len(sheets) - 1, x, y, w, h)
        sheets[layout[index][0]].alpha_composite(img, (x, y))
        x += w + 1
        shelfHeight = max(shelfHeight, h)
    os.makedirs(atlasDir, exist_ok=True)
    for name in os.listdir(atlasDir):
        if name.endswith(".png"):
            os.remove(os.path.join(atlasDir, name))
    sheetNames = []
    for i, sheet in enumerate(sheets):
        name = f"atlas_{i}.png"
        sheet.save(os.path.join(atlasDir, name), compress_level=6)
        sheetNames.append("atlas/" + name)
    return {"size": ATLAS_SIZE, "sheets": sheetNames, "sprites": [list(layout[slot]) for slot in slotOf], "failed": failed}

# ---------- 输出 ----------

def writeJs(path, functionName, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(functionName + "(")
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))
        f.write(");\n")


# ---------- 不在地址簿里的场景：按传送落点推断对应关系 ----------

# 方向词根 -> 到达目标地图时的位置（w 左边缘、e 右边缘、s 下边缘、n 上边缘）
DIRECTION_WORDS = (("ost", "w"), ("west", "e"), ("nord", "s"), ("süd", "n"), ("sued", "n"))
# 竖直方向：向下走到达下面地图的上边缘，向上走到达上面地图的下边缘
VERTICAL_WORDS = {"runter": "n", "hinab": "n", "herunter": "n", "unten": "n", "hoch": "s", "hinauf": "s", "rauf": "s", "empor": "s"}
COMPLEMENT_EDGE = {"w": "e", "e": "w", "s": "n", "n": "s"}
EDGE_FRACTION = 0.25  # 落点落在目标地图对应一侧 25% 的范围内视为方向吻合
RETURN_TOLERANCE = 2.5  # 返回出口的落点与原出口相距不超过这么多格视为往返对应
INFER_MIN_SCORE = 4.0
INFER_LEAD = 1.5
FLOOR_PATTERN = re.compile(r"(?:ins|zum|zur|nach)[_\s]*(eg|og|ug)(?![a-z])")
# 出口名字里不作为地名匹配的词
NAME_STOP_WORDS = {"event", "teleporter", "transport", "auslöser", "ausloeser", "nach", "zu", "zum", "zur", "in", "ins", "den", "die", "der", "das", "aus", "von", "draußen", "draussen", "hinein", "hinaus", "eingang", "übergang", "uebergang", "richtung"}


def directionEdges(name):
    # 'Event_Teleporter_nach_Osten' -> {'w'}；'Teleporter_Darm_Hoch_4' -> {'s'}；地名等非方向词返回空集
    edges = set()
    words = re.split(r"[_\s]+", name.lower())
    for i, word in enumerate(words):
        if word == "nach" and i + 1 < len(words):
            target = words[i + 1]
            for key, edge in DIRECTION_WORDS:
                if key in target:
                    edges.add(edge)
            if target in VERTICAL_WORDS:
                edges.add(VERTICAL_WORDS[target])
        elif word in VERTICAL_WORDS and word not in ("unten", "oben"):
            edges.add(VERTICAL_WORDS[word])
    return edges


def isNearEdge(edge, tx, ty, bounds):
    # 落点落在目标地图对应一侧（占边长 25%，很小的地图至少 3 格）视为方向吻合
    bx0, by0, bx1, by1 = bounds
    reachX = max((bx1 - bx0) * EDGE_FRACTION, 3.0)
    reachY = max((by1 - by0) * EDGE_FRACTION, 3.0)
    if edge == "w":
        return tx <= bx0 + reachX
    if edge == "e":
        return tx >= bx1 - reachX
    if edge == "s":
        return ty <= by0 + reachY
    return ty >= by1 - reachY


def isInsideBounds(x, y, bounds, tolerance=2.0):
    return bounds[0] - tolerance <= x <= bounds[2] + tolerance and bounds[1] - tolerance <= y <= bounds[3] + tolerance


def getNameSupport(teleportName, targetFile):
    # 出口名字里的地名出现在目标地图文件名里，如 in_die_Kathedrale -> 03-Kliffheim-Past (Kathedrale)；
    # 楼层出口 ins_EG / ins_OG 对应文件名里的 (EG) / (OG)
    lowered = teleportName.lower()
    target = targetFile.lower()
    floor = FLOOR_PATTERN.search(lowered)
    if floor and f"({floor.group(1)})" in target:
        return 3.0
    keywords = [w for w in re.split(r"[_\s]+", lowered) if len(w) >= 4 and w not in NAME_STOP_WORDS]
    if not keywords:
        return 0.0
    return 3.0 if any(k in target for k in keywords) else 0.0


def scoreSceneGuid(target, source, teleport, guidToScene, scenePathOf):
    # 假设 teleport（source -> 某目标）的落点在 target 地图里，返回这条传送的支持度；不可能返回 None
    bounds = target["data"]["_bounds"]
    tx, ty = teleport["tx"], teleport["ty"]
    if source is target or not isInsideBounds(tx, ty, bounds):
        return None
    score = 1.0
    edges = directionEdges(teleport["n"])
    score += 5.0 * sum(1 for e in edges if isNearEdge(e, tx, ty, bounds))
    score += getNameSupport(teleport["n"], target["file"])
    # 往返对应：从 source 的这个出口传送到 target，target 的返回出口落点应紧挨着 source 的这个出口
    triggerX = source["data"]["x0"] + teleport["x"] / PIXELS_PER_CELL
    triggerY = source["data"]["y1"] - teleport["y"] / PIXELS_PER_CELL
    sourcePath = scenePathOf(source)
    bestBack = 0.0
    for back in target["data"]["teleports"]:
        if back["s"] != 0:
            continue
        known = guidToScene.get(back["guid"])
        if known is not None and known != sourcePath:
            continue
        distance = max(abs(back["tx"] - triggerX), abs(back["ty"] - triggerY))
        backEdges = directionEdges(back["n"])
        if distance <= RETURN_TOLERANCE:
            bestBack = max(bestBack, 4.0 + (1.0 if any(COMPLEMENT_EDGE[e] in backEdges for e in edges) else 0.0))
        elif known == sourcePath:
            # 对方确实有出口回到本图，只是不紧挨着这个出口：弱证据
            bestBack = max(bestBack, 1.5)
    return score + bestBack


def resolveSelfTeleports(maps, guidToScene, scenePathOf):
    # 地图内传送：一张地图里有 3 个以上出口指向同一个目标、落点都落在本地图范围内，
    # 说明那个目标就是这张地图自己（多层地图用传送点在层间移动）。返回认出的 GUID 数。
    # 但如果存在另一张地图同样包含这些落点、并且它有出口的落点紧挨着本图的这些出口，
    # 那更可能是“返回出口”而不是层间传送，这种情况留给按得分的推断去判断
    edgesByGuid = defaultdict(list)
    for m in maps:
        for t in m["data"]["teleports"]:
            if t["s"] == 0 and t["guid"] not in guidToScene:
                edgesByGuid[t["guid"]].append((m, t))
    accepted = 0
    for guid, edges in edgesByGuid.items():
        count = Counter(id(m) for m, _ in edges)
        ownerId, ownEdges = count.most_common(1)[0]
        if ownEdges < 3:
            continue
        owner = next(m for m, _ in edges if id(m) == ownerId)
        bounds = owner["data"]["_bounds"]
        if not all(isInsideBounds(t["tx"], t["ty"], bounds) for _, t in edges):
            continue
        rival = None
        ownerPath = scenePathOf(owner)
        for m2 in maps:
            if m2 is owner:
                continue
            otherBounds = m2["data"]["_bounds"]
            if not all(isInsideBounds(t["tx"], t["ty"], otherBounds) for _, t in edges):
                continue
            for _, t in edges:
                triggerX = owner["data"]["x0"] + t["x"] / PIXELS_PER_CELL
                triggerY = owner["data"]["y1"] - t["y"] / PIXELS_PER_CELL
                for back in m2["data"]["teleports"]:
                    if back["s"] != 0:
                        continue
                    known = guidToScene.get(back["guid"])
                    if known is not None and known != ownerPath:
                        continue
                    if max(abs(back["tx"] - triggerX), abs(back["ty"] - triggerY)) <= RETURN_TOLERANCE:
                        rival = m2
                        break
                if rival:
                    break
            if rival:
                break
        if rival:
            print(f"  地图内传送存疑：{guid}（{len(edges)} 个出口来自 {owner['file']}）更像返回出口，目标可能是 {rival['file']}，交给推断评分")
            continue
        guidToScene[guid] = ownerPath
        accepted += 1
    return accepted


def inferGuidMapping(maps, guidToScene):
    # 对地址簿里没有的场景，用"传送落点落在目标地图范围内 + 出口方向与到达边缘一致 + 往返方向互补"推断
    # 每个场景对应的 GUID，结果写回 guidToScene。返回推断出的场景数。
    # 运行时拼装的图照常参与推断：它们的推断用范围取的是序列化状态下的结果（见 extractScene），
    # 与其它地图口径一致。不要按 _rawAssembly 把它们排除出候选——试过一次，未知目标从 10 个涨到 38 个：
    # 这几张图是很多传送的真实目的地，排除后整条贪心配对链都会断
    scenePathOf = lambda m: MAP_ROOT + m["id"] + ".unity"
    accepted = resolveSelfTeleports(maps, guidToScene, scenePathOf)
    unresolved = [m for m in maps if scenePathOf(m) not in guidToScene.values()]
    if not unresolved:
        return accepted
    edgesByGuid = defaultdict(list)
    for m in maps:
        for t in m["data"]["teleports"]:
            if t["s"] == 0 and t["guid"] not in guidToScene:
                edgesByGuid[t["guid"]].append((m, t))
    guids = sorted(edgesByGuid)
    if not guids:
        return accepted

    def computeScores():
        # 每采纳一个配对就重算：已确定的对应关系会让往返证据变得更明确
        matrix = []
        for target in unresolved:
            row = []
            for guid in guids:
                values = []
                for source, t in edgesByGuid[guid]:
                    s = scoreSceneGuid(target, source, t, guidToScene, scenePathOf)
                    if s is None:
                        values = None
                        break
                    values.append(s)
                if values is None:
                    row.append(None)
                else:
                    # 取各条入边的平均分：只靠"地图大、落点碰巧都在范围内"堆不出高分；入口多略微加分
                    row.append(sum(values) / len(values) + min(0.1 * (len(values) - 1), 1.0))
            matrix.append(row)
        return matrix

    if os.environ.get("ED_DEBUG_INFER"):
        # 调试：打印 场景 x 目标GUID 的得分矩阵
        debugMatrix = computeScores()
        print("推断矩阵 列:", [g[:8] for g in guids])
        for i, m in enumerate(unresolved):
            print(f"  {m['file'][:28]:<28}", ["   -" if v is None else f"{v:4.1f}" for v in debugMatrix[i]])
    # 每一轮只采纳一个配对：得分够高，且同时领先本行（其它候选目标）和本列（其它候选场景）
    matchedRows = set()
    matchedCols = set()
    inferred = 0
    while True:
        scores = computeScores()
        best = None
        for i in range(len(unresolved)):
            if i in matchedRows:
                continue
            for j in range(len(guids)):
                if j in matchedCols or scores[i][j] is None:
                    continue
                value = scores[i][j]
                rivals = [scores[i][k] for k in range(len(guids)) if k != j and k not in matchedCols and scores[i][k] is not None]
                rivals += [scores[k][j] for k in range(len(unresolved)) if k != i and k not in matchedRows and scores[k][j] is not None]
                lead = value - max(rivals + [0.0])
                ok = (value >= INFER_MIN_SCORE and lead > 0) or lead >= INFER_LEAD
                rank = (1 if ok else 0, lead, value)
                if best is None or rank > best[0]:
                    best = (rank, i, j, ok)
        if best is None or not best[3]:
            break
        _, i, j, _ = best
        guidToScene[guids[j]] = scenePathOf(unresolved[i])
        matchedRows.add(i)
        matchedCols.add(j)
        inferred += 1
    return accepted + inferred


def applyTeleportTargets(data, guidToScene):
    for t in data["teleports"]:
        target = guidToScene.get(t["guid"])
        t["to"] = target[len(MAP_ROOT):-6] if target and target.startswith(MAP_ROOT) else None


def stripInternal(data):
    data.pop("_bounds", None)
    data.pop("_rawAssembly", None)
    for t in data["teleports"]:
        t.pop("guid", None)

def findMapController(g, objs):
    for o in objs:
        if o.type.name == "MonoBehaviour":
            tt = g.tt(o)
            if "mapName" in tt:
                return tt
    return None


def loadSceneObjects(scenePath):
    # 按场景路径重新加载场景对象（坏装配图的"原始帧装配"二次提取用）
    for bundleName, info in _bundleIndex.items():
        if scenePath in info["scenes"]:
            break
    else:
        return None
    _pinned.add(bundleName)
    env = loadBundle(bundleName)
    sceneHashes = {}
    for o in env.objects:
        if o.type.name == "AssetBundle":
            sceneHashes = dict(o.read_typetree()["m_SceneHashes"])
    files = {}
    for o in env.objects:
        files.setdefault(o.assets_file.name, []).append(o)
    objs = files.get(sceneHashes.get(scenePath))
    return objs

def main():
    parser = argparse.ArgumentParser(description="提取 Elements Destiny 地图数据")
    parser.add_argument("--region", action="append", help="只处理路径包含该子串的地区，可重复给出，如 --region 21-Klarf")
    parser.add_argument("--from-cache", action="store_true", help="跳过提取，用上一次保存在 .cache 里的结果")
    parser.add_argument("--out", default=None, help="数据输出到这个目录而不是 _地图册（调试用）")
    args = parser.parse_args()
    global DATA_DIR
    if args.out:
        DATA_DIR = os.path.abspath(args.out)
    mapNames = buildIndexes()
    print(f"索引就绪：bundle {len(_bundleIndex)}，CAB {len(_cabIndex)}，地图名 {len(mapNames)}")

    allScenes = sorted({k for info in _bundleIndex.values() for k in info["scenes"]})
    # 测试图在 Assets/Scenes/Maps/_TestMaps/ 下，不在地图目录里，自然被排除
    mapScenes = [k for k in allScenes if k.startswith(MAP_ROOT)]
    if args.region:
        mapScenes = [k for k in mapScenes if any(part in k for part in args.region)]
    wantedSet = set(mapScenes)
    guidToScene = buildGuidToScene(allScenes)
    print(f"地图场景 {len(mapScenes)}，GUID 对应已解析 {sum(1 for k in mapScenes if k in guidToScene.values())}")

    extractor = Extractor(guidToScene, mapNames, loadLocalizationTables())
    statePath = os.path.join(CACHE_DIR, "last_extract.pkl")
    flaggedIds = set()
    if args.from_cache and os.path.exists(statePath):
        # 跳过提取，直接用上一次的结果，调试后处理时不用重跑
        with open(statePath, "rb") as f:
            saved = pickle.load(f)
        maps = saved["maps"]
        extractor.sprites = saved["sprites"]
        extractor.stats.update(saved["stats"])
        # NPC 纸娃娃合成贴图（doll）在提取时合成、只在内存里；不恢复它图集就会缺这批立绘
        extractor.npcDollImages = saved.get("dolls") or {}
        if not extractor.npcDollImages:
            print("  警告：缓存里没有 NPC 立绘合成贴图（旧版缓存），图集将缺少立绘；请重新全量提取一次")
        # 缓存里的地图记录是旧版结构、没有 en 字段，按 Mapnames 键回填英文名
        keyToNames = {n.get("key"): n for n in mapNames.values() if n.get("key")}
        for m in maps:
            if "en" not in m:
                m["en"] = keyToNames.get(m.get("key"), {}).get("en")
        flaggedIds = {m["id"] for m in maps if m["data"].get("_rawAssembly")}
        mapScenes = [MAP_ROOT + m["id"] + ".unity" for m in maps]
        guidToScene = buildGuidToScene(allScenes)
        print(f"已从缓存载入 {len(maps)} 张地图")
    else:
        maps = []
        for bundleName, info in _bundleIndex.items():
            wanted = [k for k in info["scenes"] if k in wantedSet]
            if not wanted:
                continue
            _pinned.add(bundleName)
            env = loadBundle(bundleName)
            sceneHashes = {}
            for o in env.objects:
                if o.type.name == "AssetBundle":
                    sceneHashes = dict(o.read_typetree()["m_SceneHashes"])
            files = {}
            for o in env.objects:
                files.setdefault(o.assets_file.name, []).append(o)
            for scenePath in wanted:
                cab = sceneHashes.get(scenePath)
                objs = files.get(cab)
                if not objs:
                    print("  找不到场景文件:", scenePath)
                    continue
                try:
                    data = extractor.extractScene(objs)
                except Exception as e:
                    print("  场景失败:", scenePath, repr(e)[:120])
                    continue
                if data is None:
                    print("  空场景（没有可绘制内容）:", scenePath)
                    continue
                g = SceneGraph(objs)
                controller = findMapController(g, objs)
                keyId = controller["mapName"]["m_TableEntryReference"]["m_KeyId"] if controller else None
                names = mapNames.get(keyId, {})
                relative = scenePath[len(MAP_ROOT):-6]
                # 标记留在数据里：推断阶段靠它把运行时拼装的图排除出候选，写盘前才由 stripInternal 删除。
                # 提前取走的话缓存里就没有标记，--from-cache 时既不做二次提取、又把这些图当成推断目标
                if data.get("_rawAssembly"):
                    flaggedIds.add(relative)
                folder, fileName = relative.rsplit("/", 1)
                data["id"] = relative
                maps.append({
                    "id": relative,
                    "region": folder,
                    "file": fileName,
                    "zh": names.get("zh") or names.get("de") or fileName,
                    "de": names.get("de"),
                    "en": names.get("en"),
                    "key": names.get("key"),
                    "interior": controller["isInteriorMap"] if controller else 0,
                    "w": data["w"],
                    "h": data["h"],
                    "nTele": len(data["teleports"]),
                    "data": data,
                })
            _pinned.discard(bundleName)
            print(f"  {bundleName[:12]} 完成，累计地图 {len(maps)}，贴图 {len(extractor.sprites)}")

        if args.out is None:
            # 指定了 --out 的调试运行不覆盖缓存，免得把上一次的完整结果冲掉
            with open(statePath, "wb") as f:
                pickle.dump({"maps": maps, "sprites": extractor.sprites, "stats": dict(extractor.stats), "dolls": extractor.npcDollImages}, f)
    def sortKey(record):
        # 先按顶级地区排；嵌在地区目录下的子地区（如 洛朗城堡/废弃档案）排在父地区之后
        parts = record["id"].split("/")
        return (parts[0], len(parts), parts[-1])

    maps.sort(key=sortKey)
    unresolvedBefore = sum(1 for k in mapScenes if k not in guidToScene.values())
    inferred = inferGuidMapping(maps, guidToScene)
    for m in maps:
        applyTeleportTargets(m["data"], guidToScene)
        stripInternal(m["data"])
    print(f"传送目标：地址簿直接解析 {len(mapScenes) - unresolvedBefore} 个场景，按落点推断出 {inferred} 个，仍未知 {sum(1 for k in mapScenes if k not in guidToScene.values())}")
    # 步行连接：A→X 的常规传送若没有 X→A 的常规回程（游戏里靠步行折返），
    # 在 X 里补一条步行连接（s=2），否则像"卡桑山脉·山谷下方"这类只进不出的图没有入口标记
    walkAdded = 0
    byMapId = {m["id"]: m for m in maps}
    for m in maps:
        regular = {}
        for t in m["data"]["teleports"]:
            if t.get("s") == 0 and t.get("to") in byMapId:
                regular.setdefault(t["to"], []).append(t)
        for target, ts in regular.items():
            back = [t for t in byMapId[target]["data"]["teleports"] if t.get("to") == m["id"] and t.get("s") == 0]
            if back:
                continue
            lst = byMapId[target]["data"]["teleports"]
            targetData = byMapId[target]["data"]
            for t in ts:
                if any(w.get("to") == m["id"] and abs(w.get("tx", -999) - t["tx"]) < 2 for w in lst):
                    continue
                # 同时算出落点在本图里的像素坐标，网页端据此画出标记；
                # 本图若是运行时拼装的图，稍后重新装配时会按新裁剪框把这个坐标再换算一次
                lst.append({
                    "n": "步行连接", "to": m["id"], "tx": t["tx"], "ty": t["ty"], "s": 2,
                    "x": int(round((t["tx"] - targetData["x0"]) * PIXELS_PER_CELL)),
                    "y": int(round((targetData["y1"] - t["ty"]) * PIXELS_PER_CELL)),
                })
                walkAdded += 1
    if walkAdded:
        print(f"步行连接：补 {walkAdded} 条（单向传送的入口侧）")
    # 坏装配场景收尾：按"原始帧装配"重新提取这几张图并整体替换数据。
    # 传送/步行链接沿用上面的解析结果（世界坐标不变，只换算像素），保证链接不丢。
    for mid in sorted(flaggedIds):
        mrec = next((m for m in maps if m["id"] == mid), None)
        if mrec is None:
            continue
        scenePath = MAP_ROOT + mid + ".unity"
        objs = loadSceneObjects(scenePath)
        if objs is None:
            print(f"  原始帧装配失败（找不到场景）：{mid}")
            continue
        rawData = extractor.extractScene(objs, forceRawAssembly=True)
        if rawData is None:
            print(f"  原始帧装配失败（空数据）：{mid}")
            continue
        oldTele = mrec["data"]["teleports"]
        oldX0, oldY1 = mrec["data"]["x0"], mrec["data"]["y1"]
        x0n, y1n = rawData["x0"], rawData["y1"]
        for t in oldTele:
            if "x" in t:
                wx = t["x"] / PIXELS_PER_CELL + oldX0
                wy = oldY1 - t["y"] / PIXELS_PER_CELL
            else:
                wx, wy = t.get("tx", 0.0), t.get("ty", 0.0)
            t["x"] = int(round((wx - x0n) * PIXELS_PER_CELL))
            t["y"] = int(round((y1n - wy) * PIXELS_PER_CELL))
        rawData["teleports"] = oldTele
        rawData["id"] = mid
        mrec["w"], mrec["h"] = rawData["w"], rawData["h"]
        mrec["nTele"] = len(rawData["teleports"])
        mrec["data"] = rawData
        print(f"  原始帧装配：{mid}")
    atlas = buildAtlas(extractor.sprites, os.path.join(DATA_DIR, "atlas"), extractor.npcDollImages)
    for i, m in enumerate(maps):
        m["f"] = f"maps/m_{i:04d}.js"
    # --from-cache 载入的数据里组合名（多敌名、宝箱内容）没经过提取流程，按拼接规则离线补全三语条目
    for m in maps:
        for p in m["data"].get("pois", []):
            extractor.rebuildLocFor(p.get("n"))
            extractor.rebuildLocFor(p.get("d"))
    regions = OrderedDict()
    for m in maps:
        region = regions.setdefault(m["region"], {"id": m["region"], "zh": None, "de": None, "en": None, "maps": []})
        region["maps"].append(m)
        region["zh"] = region["zh"] or m["zh"]
        region["de"] = region["de"] or m.get("de")
        region["en"] = region["en"] or m.get("en")
    # 每张地图的中文名 = 游戏里的地区中文（zh 字段）+ 翻译表里的地点（mapname_zh.json，键为文件名）
    translations = {}
    transPath = os.path.join(TOOLS_DIR, "mapname_zh.json")
    if os.path.exists(transPath):
        with open(transPath, encoding="utf-8") as f:
            translations = json.load(f)
    regionZh = {r["id"]: r["zh"] for r in regions.values()}
    # 英文地点翻译表（tools/mapname_en.json，键同 mapname_zh.json）；德文地点直接用文件名（文件名本身是德文）
    translationsEn = {}
    transEnPath = os.path.join(TOOLS_DIR, "mapname_en.json")
    if os.path.exists(transEnPath):
        with open(transEnPath, encoding="utf-8") as f:
            translationsEn = json.load(f)
    regionEn = {r["id"]: r["en"] or "" for r in regions.values()}
    regionDe = {r["id"]: r["de"] or "" for r in regions.values()}
    missing = 0
    for m in maps:
        location = translations.get(m["file"])
        if location is None:
            missing += 1
        base = regionZh.get(m["region"], "")
        if location is None:
            pass  # 没有翻译时 m["zhMap"] 留空，网页端回退到 zh·file 显示
        elif not location:
            m["zhMap"] = base
        elif re.search(r"[\u3400-\u9fff]", base):
            m["zhMap"] = f"{base}·{location}"
        else:
            m["zhMap"] = location
        # 英文/德文显示名组装规则与中文一致：有地区名则"地区 · 地点"，否则只用地点；
        # 德文文件名大多自带地区名（如 "Kliffheim (Wald)"），与地区名重复时不再加前缀
        locationEn = translationsEn.get(m["file"])
        locationDe = re.sub(r"^\d+-", "", m["file"])
        baseEn = regionEn.get(m["region"], "")
        baseDe = regionDe.get(m["region"], "")
        if baseEn and locationEn and locationEn.lower().startswith(baseEn.lower()):
            baseEn = ""
        if baseDe and locationDe.lower().startswith(baseDe.lower()):
            baseDe = ""
        if locationEn is None:
            m["enMap"] = None
        elif not locationEn:
            m["enMap"] = baseEn or None
        elif baseEn:
            m["enMap"] = f"{baseEn} · {locationEn}"
        else:
            m["enMap"] = locationEn
        if not locationDe:
            m["deMap"] = baseDe or None
        elif baseDe:
            m["deMap"] = f"{baseDe} · {locationDe}"
        else:
            m["deMap"] = locationDe
    if missing:
        print(f"  没有翻译的地图名 {missing} 个（将显示德文）")
    summary = {
        "maps": [{k: v for k, v in m.items() if k != "data"} for m in maps],
        "regions": [{"id": r["id"], "zh": r["zh"], "en": r["en"], "de": r["de"], "maps": [m["id"] for m in r["maps"]]} for r in regions.values()],        # 全局传送边：[来源地图, 目标地图, 目标 x, 目标 y]
        "links": [[m["id"], t["to"], t["tx"], t["ty"]] for m in maps for t in m["data"]["teleports"] if t["to"]],
    }
    mapsDir = os.path.join(DATA_DIR, "maps")
    os.makedirs(mapsDir, exist_ok=True)
    for name in os.listdir(mapsDir):
        if name.endswith(".js"):
            os.remove(os.path.join(mapsDir, name))
    for m in maps:
        writeJs(os.path.join(DATA_DIR, m["f"]), "__edMap", m["data"])
    writeJs(os.path.join(DATA_DIR, "atlas.js"), "__edAtlas", atlas)
    writeJs(os.path.join(DATA_DIR, "loc.js"), "__edLoc", extractor.loc)
    writeJs(os.path.join(DATA_DIR, "index.js"), "__edIndex", summary)
    print(f"完成：地图 {len(maps)}，图集 {len(atlas['sheets'])} 张，贴图 {len(atlas['sprites'])}（读取失败 {atlas['failed']}），统计 {dict(extractor.stats)}")

if __name__ == "__main__":
    main()
