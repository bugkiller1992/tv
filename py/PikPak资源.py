# coding=utf-8
"""
PikPak分享 v3：合集站分类 + 分享收藏 + 搜索

数据来源：
  分类：https://share.pikpak.fans/?lang=zh
        全量目录在 /data.js（反转 + Base64 + UTF-8 + JSON），
        再用 /api/blocked-shares 剔除站方已屏蔽的分享，与网页一致。
  搜索：https://search.pikpak.fans/?lang=zh 本质走 Google Programmable
        Search（CSE element/v1，cx 见下方常量），脚本直连该接口，
        cse_tok 运行时从 cse.js 自动刷新；CSE 不通时才回退合集站内搜索。
  分享收藏：用户自己维护的 PikPak 分享链接，持久化在手机
        Download/PikPak分享收藏.txt，读取也从该文件读。

用法：
  - 分类页签：全部 / 最近更新 / AI短剧 / MyFans/CandFans / OnlyFans /
    FC2 PPV / Twitter福利姬 / Cosplay同人 / 华语名优 / 日本AV / 分享收藏
  - 分享收藏分类带固定筛选「收藏管理」：切到「收藏管理」后列表只剩
    一条「点击管理Pikpak分类链接」，点击弹出多行编辑，保存后写入
    Download/PikPak分享收藏.txt 并刷新列表。
  - 分享收藏搜索：先点「点击搜索 PikPak 分享」设置关键字，再把筛选
    切到「查看搜索结果」才执行 Google 搜索；壳子全局搜索走同一逻辑。
  - 收藏文件每行一条：可写「标题,链接」（中英文逗号均可），
    也可只写链接不要标题。# 开头为注释，链接可带 ?pwd=提取码。

配置建议：searchable=1, quickSearch=1, filterable=1，ext 可省略。
"""
import base64
import gzip
import hashlib
import html as _html
import json
import os
import re
import time
import urllib.parse
import urllib.request

try:
    from base.spider import Spider as _BaseSpider
except Exception:
    class _BaseSpider(object):
        def getCache(self, key):
            return None

        def setCache(self, key, value):
            pass


# ---------------- PikPak 分享接口常量（沿用 v2） ----------------
_CLIENT_ID = "YNxT9w7GMdWvEOKa"
_VERSION = "1.53.2"
_PACKAGE = "com.pikcloud.pikpak"
_ALGOS = ["SOP04dGzk0TNO7t7t9ekDbAmx+eq0OI1ovEx",
          "nVBjhYiND4hZ2NCGyV5beamIr7k6ifAsAbl",
          "Ddjpt5B/Cit6EDq2a6cXgxY9lkEIOw4yC1GDF28KrA",
          "VVCogcmSNIVvgV6U+AochorydiSymi68YVNGiz",
          "u5ujk5sM62gpJOsB/1Gu/zsfgfZO",
          "dXYIiBOAHZgzSruaQ2Nhrqc2im",
          "z5jUTBSIpBN9g4qSJGlidNAutX6",
          "KJE2oveZ34du/g1tiimm"]
_VIDEO_EXT = (".mp4", ".mkv", ".avi", ".mov", ".ts", ".m2ts", ".wmv",
              ".flv", ".rmvb", ".webm", ".m4v")

# ---------------- 合集站 / 搜索站 ----------------
_SHARE_BASE = "https://share.pikpak.fans"
_SEARCH_BASE = "https://search.pikpak.fans"
# search.pikpak.fans 的搜索本质是 Google Programmable Search (CSE)
_CSE_CX = "5792f4cad1c9e4e22"
_CSE_LIBV = "dc6f600a0d4404e5"
# 抓包得到的 cse_tok，仅作兜底；正常运行时从 cse.js 自动刷新
_CSE_TOKEN_FALLBACK = "AGPd2kXvF_apj84rGEhCXi_7O0Sg:1797248672309"
_CATALOG_URL = _SHARE_BASE + "/data.js"
_BLOCKED_URL = _SHARE_BASE + "/api/blocked-shares"
_LOGO = _SHARE_BASE + "/pikpaklogo.png"
_PAGE_SIZE = 48          # 与合集站网页一致
_CATALOG_TTL = 1800      # 目录缓存 30 分钟
_RECENT_MS = 7 * 24 * 60 * 60 * 1000

# 顺序与合集站图1页签一致，末尾加「分享收藏」
_CATEGORIES = [
    ("all", "全部"),
    ("recent", "最近更新"),
    ("aidrama", "AI短剧"),
    ("myfans", "MyFans/CandFans"),
    ("onlyfans", "OnlyFans"),
    ("fc2", "FC2 PPV"),
    ("twitter", "Twitter福利姬"),
    ("cosplay", "Cosplay同人"),
    ("cn", "华语名优"),
    ("jav", "日本AV"),
    ("favorites", "分享收藏"),
]
_CAT_LABEL = dict(_CATEGORIES)

# ---------------- 分享收藏持久化 ----------------
_FAV_FILE_NAME = "PikPak分享收藏.txt"
_FAV_DIRS = ["/sdcard/Download", "/storage/emulated/0/Download"]
_DEFAULT_FAV_TEXT = (
    "# 每行一条：标题,链接（中英文逗号均可），也可只写链接（# 开头为注释）\n"
    "分享1,https://mypikpak.com/s/VOzS7c4Lpa03GLt4goIM2zZSo2\n"
    "分享2,https://mypikpak.com/s/VOzyIoM3UyD0TGdtRl6EXC8do2\n"
)

_BROWSER_UA = ("Mozilla/5.0 (Linux; Android 13; M2004J7AC) "
               "AppleWebKit/537.36 (KHTML, like Gecko) "
               "Chrome/124.0.0.0 Mobile Safari/537.36")


class Spider(_BaseSpider):
    # ================= 基础 =================
    def getName(self):
        return "PikPak分享"

    def getDependence(self):
        return []

    def init(self, extend=""):
        self._fav_path_override = ""
        self._seed_text = _DEFAULT_FAV_TEXT
        # ext 兼容：JSON 里可给 fav_file/download_dir；纯链接文本作收藏种子
        ext_obj = extend
        if isinstance(extend, str) and extend.strip()[:1] in "[{":
            try:
                ext_obj = json.loads(extend)
            except Exception:
                ext_obj = extend
        if isinstance(ext_obj, dict):
            path = (ext_obj.get("fav_file") or ext_obj.get("favFile")
                    or ext_obj.get("收藏文件") or "")
            folder = (ext_obj.get("download_dir")
                      or ext_obj.get("downloadDir") or "")
            if path:
                self._fav_path_override = str(path)
            elif folder:
                self._fav_path_override = os.path.join(
                    str(folder), _FAV_FILE_NAME)
            seed = (ext_obj.get("ext") or ext_obj.get("links")
                    or ext_obj.get("shares") or "")
            if seed:
                self._seed_text = self._seed_from_ext(seed)
        elif isinstance(extend, str) and "mypikpak.com/s/" in extend:
            self._seed_text = self._seed_from_ext(extend)
        self._fav_path = ""
        self.search_keyword = ""
        self._catalog_cache = None
        self._catalog_time = 0
        self._pass_tokens = {}
        self._search_candidates = None
        self._search_endpoint = ""
        self._cse_token = ""
        self._cse_token_time = 0
        self._cse_libv = _CSE_LIBV
        self.device = hashlib.md5(b"pikpak-fans-spider").hexdigest()
        self.token = ""
        self._ua = self._build_ua()

    def _ensure_state(self):
        if not hasattr(self, "search_keyword"):
            self.init("")

    @staticmethod
    def _seed_from_ext(seed):
        if isinstance(seed, (list, tuple)):
            seed = "\n".join(str(x) for x in seed)
        text = str(seed or "").strip()
        if not text:
            return _DEFAULT_FAV_TEXT
        # ext 里 | 是多链接分隔符，落盘时一行一个
        lines = [p.strip() for p in re.split(r"[|\r\n;]+", text) if p.strip()]
        return "\n".join(lines) + "\n"

    # ================= 首页 / 分类 =================
    def homeContent(self, filter):
        self._ensure_state()
        return {
            "class": [{"type_id": tid, "type_name": name}
                      for tid, name in _CATEGORIES],
            # 固定筛选（协议综合演示的 filters 写法）：只挂在分享收藏分类
            "filters": {
                "favorites": [
                    {
                        "key": "mode",
                        "name": "收藏管理",
                        "value": [
                            {"n": "分享列表", "v": "list"},
                            {"n": "查看搜索结果", "v": "search"},
                            {"n": "收藏管理", "v": "manage"},
                        ],
                    }
                ]
            },
            "list": [],
        }

    def homeVideoContent(self):
        # 目录全量较大，首页不预拉，进分类时再加载并缓存
        return {"list": []}

    def categoryContent(self, tid, pg, filter, extend):
        self._ensure_state()
        pg = self._safe_page(pg)
        tid = str(tid or "all")
        extend = self._safe_extend(extend)
        try:
            if tid == "favorites":
                return self._favorites_content(pg, extend)
            if tid.startswith("share|"):
                share_id, pass_code, _name = self._parse_pack_id(tid)
                files = self._root_files(share_id, pass_code)
                cards = [c for c in (self._file_card(share_id, pass_code, f)
                                     for f in files) if c]
                return self._page(cards, 1, 1, len(cards))
            if tid.startswith("dir|"):
                share_id, pass_code, parent_id = self._parse_dir_id(tid)
                files = self._list_dir(share_id, pass_code, parent_id)
                cards = [c for c in (self._file_card(share_id, pass_code, f)
                                     for f in files) if c]
                return self._page(cards, 1, 1, len(cards))
            slug = "all" if tid == "root" else tid
            if slug in _CAT_LABEL:
                items = self._catalog_items(slug)
                total = len(items)
                pagecount = max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE)
                chunk = items[(pg - 1) * _PAGE_SIZE: pg * _PAGE_SIZE]
                return self._page([self._catalog_card(it) for it in chunk],
                                  pg, pagecount, total)
            return self._page([], pg, 1, 0)
        except Exception as e:
            return self._page([{
                "vod_id": "err",
                "vod_name": "加载失败: %s" % type(e).__name__,
                "vod_pic": _LOGO,
                "vod_remarks": str(e)[:80],
                "vod_tag": "file",
            }], 1, 1, 1)

    def detailContent(self, ids):
        self._ensure_state()
        vid = str(ids[0]) if ids else ""
        if vid.startswith("share|"):
            share_id, pass_code, name = self._parse_pack_id(vid)
            episodes = []
            try:
                for f in self._root_files(share_id, pass_code):
                    card = self._file_card(share_id, pass_code, f)
                    if card and card.get("vod_tag") == "file":
                        label = re.sub(r"[$#]", " ", card["vod_name"])
                        episodes.append(label + "$" + card["vod_id"])
            except Exception:
                episodes = []
            if not episodes:
                episodes = ["打开分享目录$" + vid]
            return {"list": [{
                "vod_id": vid,
                "vod_name": name or "PikPak分享",
                "vod_pic": _LOGO,
                "vod_play_from": "PikPak",
                "vod_play_url": "#".join(episodes),
            }]}
        _sid, _pwd, _fid, name = self._parse_file_id(vid)
        return {"list": [{
            "vod_id": vid,
            "vod_name": name or "PikPak",
            "vod_pic": "",
            "vod_play_from": "PikPak",
            "vod_play_url": "播放$" + vid,
        }]}

    def searchContent(self, key, quick, pg="1"):
        self._ensure_state()
        pg = self._safe_page(pg)
        cards, total, pagecount, _source = self._search(str(key or ""), pg)
        return self._page(cards, pg, pagecount, total)

    def playerContent(self, flag, id, vipFlags):
        self._ensure_state()
        share_id, pass_code, file_id, _name = self._parse_file_id(id)
        if not share_id or not file_id:
            return {"parse": 0, "jx": 0, "url": "", "header": {}}
        try:
            if not self.token:
                self._refresh_captcha("GET:/drive/v1/share/file_info")
            pass_token = self._pass_tokens.get(share_id, "")
            if not pass_token:
                try:
                    self._share_root(share_id, pass_code)
                    pass_token = self._pass_tokens.get(share_id, "")
                except Exception:
                    pass
            qs = urllib.parse.urlencode({
                "share_id": share_id, "file_id": file_id,
                "pass_code_token": pass_token})
            j = self._req(
                "https://api-drive.mypikpak.net/drive/v1/share/file_info?"
                + qs)
            info = (j or {}).get("file_info") or {}
            url = info.get("web_content_link") or ""
            if not url and info.get("medias"):
                url = (info["medias"][0].get("link") or {}).get("url") or ""
            if url:
                return {"parse": 0, "jx": 0, "url": url,
                        "header": {"User-Agent": self._ua}}
        except Exception:
            pass
        return {"parse": 0, "jx": 0, "url": "", "header": {}}

    # ================= Action（道长 action 测试的写法） =================
    def action(self, action_str):
        self._ensure_state()
        try:
            obj = json.loads(action_str)
            act = obj.get("action", action_str)
            value = obj.get("value", "")
        except (TypeError, ValueError):
            act, value = action_str, ""

        if act in ("管理收藏", "多行编辑"):
            return self._handle_manage(value)
        if act in ("收藏搜索", "输入刷新列表"):
            return self._handle_search_input(value)
        if act == "清除搜索":
            self.search_keyword = ""
            return {"toast": "已清除搜索关键字"}
        return "py动作: %s" % act

    def _handle_manage(self, value):
        """多行编辑：无值时返回 edit 弹窗，有值时落盘到 Download 并刷新。"""
        text, submitted = self._extract_value(
            value, ("content", "text", "value", "links"))
        if not submitted:
            return {"action": self._manage_config(self._read_fav_text())}
        try:
            path = self._write_fav_text(text)
        except Exception as e:
            return {"toast": "保存失败: %s" % e}
        self.search_keyword = ""
        return {
            "action": {"actionId": "__refresh_list__"},
            "toast": "已保存到 %s" % path,
        }

    def _handle_search_input(self, value):
        """先设置搜索关键字；不刷新列表，避免宿主跳回第一分类。
        设置后切换筛选到「查看搜索结果」才真正执行搜索。"""
        keyword, submitted = self._extract_value(
            value, ("keyword", "q", "wd", "text", "refresh_text"))
        if not submitted:
            return {"action": self._search_config()}
        self.search_keyword = keyword.strip()
        if not self.search_keyword:
            return {"toast": "已清除搜索关键字"}
        return {"toast": "已设置搜索关键字：%s，请切换筛选到「查看搜索结果」"
                % self.search_keyword}

    @staticmethod
    def _extract_value(value, keys):
        """返回 (文本, 是否为提交)。dict 带字段即提交（哪怕清空）。"""
        if isinstance(value, dict):
            for k in keys:
                if k in value:
                    return str(value.get(k) or ""), True
            return "", False
        if isinstance(value, str):
            s = value.strip()
            if s[:1] == "{":
                try:
                    obj = json.loads(s)
                    if isinstance(obj, dict):
                        return Spider._extract_value(obj, keys)
                except Exception:
                    pass
            return value, bool(s)
        if value:
            return str(value), True
        return "", False

    # ================= 分享收藏 =================
    @staticmethod
    def _list_style(item):
        # 协议综合演示的 style 写法：分享收藏整个分类用 list 样式，
        # 每个 item 都要带，宿主按 item 的 style 决定展示样式。
        item = dict(item)
        item["style"] = {"type": "list", "ratio": 1.0}
        return item

    def _search_list_content(self, pg):
        cards, total, pagecount, source = self._search(
            self.search_keyword, pg)
        header = []
        if pg == 1:
            header = [self._search_item(source)]
            if not cards:
                header.append({
                    "vod_id": "no-result",
                    "vod_name": "没有搜到「%s」" % self.search_keyword,
                    "vod_pic": _LOGO,
                    "vod_remarks": source,
                    "vod_tag": "file",
                })
        items = [self._list_style(x) for x in header + cards]
        return self._page(items, pg, pagecount, total + len(header))

    def _favorites_content(self, pg, extend):
        mode = str(extend.get("mode") or extend.get("manage") or "list")
        if mode in ("manage", "收藏管理", "1", "true"):
            # 收藏管理筛选下只显示一条管理项
            return self._page([self._manage_item()], 1, 1, 1)
        if mode in ("search", "查看搜索结果"):
            if not self.search_keyword:
                cards = [self._search_item("Google搜索"), {
                    "vod_id": "no-keyword",
                    "vod_name": "请先设置搜索关键字，再查看搜索结果",
                    "vod_pic": _LOGO,
                    "vod_remarks": "Google搜索",
                    "vod_tag": "file",
                }]
                cards = [self._list_style(x) for x in cards]
                return self._page(cards, 1, 1, len(cards))
            return self._search_list_content(pg)
        if pg > 1:
            return self._page([], pg, 1, 0)
        cards = [self._search_item("Google搜索")]
        favs = self._favorite_cards()
        cards.extend(favs)
        if not favs:
            cards.append({
                "vod_id": "no-fav",
                "vod_name": "暂无收藏链接，请切换上方筛选到「收藏管理」添加",
                "vod_pic": _LOGO,
                "vod_remarks": "Download/" + _FAV_FILE_NAME,
                "vod_tag": "file",
            })
        cards = [self._list_style(x) for x in cards]
        return self._page(cards, 1, 1, len(cards))

    def _manage_config(self, text):
        return {
            "actionId": "管理收藏",
            "type": "edit",
            "id": "content",
            "title": "点击管理Pikpak分类链接",
            "msg": ("每行一条：标题,链接（中英文逗号均可），也可只写链接\n"
                    "保存后写入手机 Download/%s" % _FAV_FILE_NAME),
            "tip": "每行一条：标题,链接",
            "value": text,
            "height": 400,
        }

    def _manage_item(self):
        return {
            "vod_id": json.dumps(
                self._manage_config(self._read_fav_text()),
                ensure_ascii=False),
            "vod_name": "点击管理Pikpak分类链接",
            "vod_pic": _LOGO,
            "vod_remarks": "Download/" + _FAV_FILE_NAME,
            "vod_tag": "action",
            "style": {"type": "list", "ratio": 1.0},
        }

    def _search_config(self):
        return {
            "actionId": "收藏搜索",
            "id": "keyword",
            "type": "input",
            "title": "搜索 PikPak 分享",
            "tip": "请输入关键词，如创作者名 / 番号 / @账号",
            "value": self.search_keyword,
            "msg": "设置关键字后，切换筛选到「查看搜索结果」执行搜索",
        }

    def _search_item(self, source=""):
        name = "点击搜索 PikPak 分享"
        if self.search_keyword:
            name += "：" + self.search_keyword
        return {
            "vod_id": json.dumps(self._search_config(),
                                 ensure_ascii=False),
            "vod_name": name,
            "vod_pic": _LOGO,
            "vod_remarks": source or "Google搜索",
            "vod_tag": "action",
            "style": {"type": "list", "ratio": 1.0},
        }

    @staticmethod
    def _clear_search_item():
        return {
            "vod_id": "清除搜索",
            "vod_name": "✕ 清除搜索",
            "vod_pic": _LOGO,
            "vod_remarks": "",
            "vod_tag": "action",
            "style": {"type": "list", "ratio": 1.0},
        }

    def _favorite_cards(self):
        cards = []
        for sh in self._parse_fav_text(self._read_fav_text()):
            link = sh.get("url") or (
                "https://mypikpak.com/s/" + sh["share_id"])
            cards.append(self._pack_card(
                sh["name"] or "PikPak分享", sh["share_id"],
                sh["pass_code"], _LOGO, link))
        return cards

    def _parse_fav_text(self, text):
        shares = []
        for line in str(text or "").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            one = self._parse_fav_line(line)
            if one:
                shares.append(one)
        for i, sh in enumerate(shares):
            if not sh["name"]:
                sh["name"] = "分享%d" % (i + 1)
        return shares

    def _parse_fav_line(self, line):
        """一行收藏：标题,链接 / 标题，链接 / 纯链接 / 裸 share_id。"""
        # 链接出现的位置决定标题边界，标题里带逗号也不怕
        m = re.search(r"https?://\S+|mypikpak\.com/s/\S+", line)
        if m:
            title = line[:m.start()].strip().rstrip(",，@").strip()
            return self._parse_one(m.group(0), title)
        # 无完整链接：标题,share_id$$$提取码 或纯 share_id
        parts = re.split(r"[,，]", line, maxsplit=1)
        if len(parts) == 2 and parts[1].strip():
            return self._parse_one(parts[1].strip(), parts[0].strip())
        return self._parse_one(line)

    # ---- Download 持久化 ----
    def _fav_candidates(self):
        if self._fav_path_override:
            return [self._fav_path_override]
        paths = [os.path.join(d, _FAV_FILE_NAME) for d in _FAV_DIRS]
        if not (os.path.isdir("/sdcard")
                or os.path.isdir("/storage/emulated/0")):
            paths.append(os.path.join("Download", _FAV_FILE_NAME))
        return paths

    def _read_fav_text(self):
        for path in self._fav_candidates():
            try:
                if os.path.isfile(path):
                    with open(path, "r", encoding="utf-8",
                              errors="ignore") as f:
                        self._fav_path = path
                        return f.read()
            except Exception:
                continue
        # 文件不存在：用内置/种子链接，并尝试落盘到 Download
        text = self._seed_text
        try:
            self._write_fav_text(text)
        except Exception:
            pass
        return text

    def _write_fav_text(self, text):
        text = str(text or "")
        if text and not text.endswith("\n"):
            text += "\n"
        candidates = self._fav_candidates()
        if self._fav_path and self._fav_path not in candidates:
            candidates.insert(0, self._fav_path)
        last_err = None
        for path in candidates:
            folder = os.path.dirname(path)
            # 不在非安卓环境里硬造 /sdcard
            if path.startswith("/sdcard/") and not os.path.isdir("/sdcard"):
                continue
            if (path.startswith("/storage/")
                    and not os.path.isdir("/storage/emulated/0")):
                continue
            try:
                if folder and not os.path.isdir(folder):
                    os.makedirs(folder, exist_ok=True)
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(text)
                os.replace(tmp, path)
                self._fav_path = path
                return path
            except Exception as e:
                last_err = e
                continue
        raise last_err or IOError("Download 目录不可写")

    # ================= 合集站目录 =================
    def _catalog_items(self, slug):
        items = self._catalog()
        if slug == "all":
            return items
        if slug == "recent":
            cutoff = int(time.time() * 1000) - _RECENT_MS
            return [it for it in items if it["activity_ms"] >= cutoff]
        return [it for it in items if it["category"] == slug]

    def _catalog(self):
        now = time.time()
        if (self._catalog_cache is not None
                and now - self._catalog_time < _CATALOG_TTL):
            return self._catalog_cache
        try:
            raw = self._http_get_text(
                _CATALOG_URL, _SHARE_BASE + "/?lang=zh", timeout=25)
            resources = self._decode_catalog(raw)
            blocked = self._blocked_share_ids()
            items = []
            for res in resources:
                item = self._normalize_resource(res, blocked)
                if item:
                    items.append(item)
            items.sort(key=lambda x: x["activity_ms"], reverse=True)
        except Exception:
            if self._catalog_cache is not None:
                return self._catalog_cache
            raise
        self._catalog_cache = items
        self._catalog_time = now
        return items

    def _blocked_share_ids(self):
        try:
            j = self._http_get_json(
                _BLOCKED_URL, _SHARE_BASE + "/?lang=zh", timeout=10)
            blocked = (j or {}).get("blocked") or []
            return set(str(x) for x in blocked)
        except Exception:
            return set()

    @staticmethod
    def _decode_catalog(raw):
        text = str(raw or "")
        payloads = re.findall(
            r"decodePayload\(\s*['\"]([^'\"]+)['\"]\s*\)", text)
        if not payloads:
            payloads = [s for s in re.findall(r"['\"]([^'\"]{1000,})['\"]",
                                              text)]
        for payload in payloads:
            try:
                decoded = base64.b64decode(
                    payload[::-1] + "=" * (-len(payload) % 4))
                data = json.loads(decoded.decode("utf-8", "ignore"))
                if isinstance(data, list):
                    return data
                if isinstance(data, dict):
                    for v in data.values():
                        if isinstance(v, list):
                            return v
            except Exception:
                continue
        # 兜底：data.js 若改成明文 JSON
        try:
            data = json.loads(text)
            if isinstance(data, list):
                return data
        except Exception:
            pass
        m = re.search(r"DEMO_RESOURCES\s*=\s*(\[.*\])\s*;?\s*$",
                      text, re.S)
        if m:
            return json.loads(m.group(1))
        raise ValueError("合集站目录解析失败")

    def _normalize_resource(self, res, blocked):
        if not isinstance(res, dict):
            return None
        urls = (res.get("encodedUrls") or res.get("urls")
                or res.get("links") or [])
        if isinstance(urls, str):
            urls = [urls]
        single = (res.get("encodedUrl") or res.get("url")
                  or res.get("link") or res.get("shareUrl") or "")
        if single:
            urls = list(urls) + [single]
        share = None
        for enc in urls:
            url = self._decode_share_url(enc)
            one = self._parse_one(url)
            if one and not self._is_blocked(one["share_id"], blocked):
                share = one
                break
        if not share:
            return None
        title = self._resource_title(res)
        if not title:
            title = share["share_id"]
        thumb = str(res.get("thumb") or res.get("thumbnail")
                    or res.get("pic") or res.get("image") or "")
        if thumb and not thumb.startswith("http"):
            thumb = _SHARE_BASE + "/" + thumb.lstrip("/")
        search_parts = []
        st = res.get("searchTitles")
        if isinstance(st, (list, tuple)):
            search_parts.extend(str(x) for x in st)
        titles = res.get("titles")
        if isinstance(titles, dict):
            search_parts.extend(str(v) for v in titles.values())
        search_parts.append(str(res.get("original") or ""))
        search_parts.append(title)
        return {
            "title": title,
            "category": str(res.get("category") or ""),
            "activity_ms": self._activity_ms(res.get("activityAt")),
            "thumb": thumb or _LOGO,
            "share_id": share["share_id"],
            "pass_code": share["pass_code"],
            "search_text": " ".join(search_parts).lower(),
        }

    @staticmethod
    def _resource_title(res):
        titles = res.get("titles")
        if isinstance(titles, dict):
            for key in ("zh", "zh-CN", "zh_CN", "cn", "en", "ja"):
                if titles.get(key):
                    return str(titles[key]).strip()
            for v in titles.values():
                if v:
                    return str(v).strip()
        return str(res.get("original") or res.get("title")
                   or res.get("name") or "").strip()

    @staticmethod
    def _activity_ms(value):
        try:
            n = float(value)
        except (TypeError, ValueError):
            return 0
        if n > 1e12:
            return int(n)
        if n > 1e9:
            return int(n * 1000)
        return 0

    @staticmethod
    def _is_blocked(share_id, blocked):
        if not blocked:
            return False
        variants = {share_id, share_id + "o2"}
        if share_id.endswith("o2"):
            variants.add(share_id[:-2])
        return bool(variants & blocked)

    @staticmethod
    def _decode_share_url(enc):
        s = str(enc or "").strip()
        if not s:
            return ""
        if s.startswith("http"):
            return s
        try:
            return base64.b64decode(
                s[::-1] + "=" * (-len(s) % 4)).decode("utf-8", "ignore")
        except Exception:
            return ""

    def _catalog_card(self, item):
        remarks = _CAT_LABEL.get(item["category"], item["category"])
        rel = self._relative_date(item["activity_ms"])
        if rel:
            remarks = (remarks + " · " + rel) if remarks else rel
        return self._pack_card(item["title"], item["share_id"],
                               item["pass_code"], item["thumb"], remarks)

    @staticmethod
    def _relative_date(ms):
        if not ms:
            return ""
        diff = int(time.time() * 1000) - ms
        day = 24 * 60 * 60 * 1000
        if diff < day:
            return "今天"
        if diff < 2 * day:
            return "昨天"
        if diff < 30 * day:
            return "%d天前" % (diff // day)
        return time.strftime("%Y-%m-%d", time.localtime(ms / 1000))

    # ================= 搜索 =================
    def _search(self, keyword, pg):
        keyword = str(keyword or "").strip()
        if not keyword:
            return [], 0, 1, ""
        # 主搜索：Google CSE（search.pikpak.fans 实际走的就是它）
        cse = self._search_cse(keyword, pg)
        if cse is not None:
            cards, total, pagecount = cse
            return cards, total, pagecount, "Google搜索"
        remote = self._search_remote(keyword, pg)
        if remote:
            cards, total, pagecount = remote
            if cards:
                return cards, total, pagecount, "Google搜索"
        # 最后回退：合集站全量目录站内搜索
        try:
            items = self._catalog()
        except Exception:
            return [], 0, 1, "搜索失败"
        kw = keyword.lower().lstrip("@")
        tokens = [t for t in re.split(r"\s+", kw) if t]
        matched = [it for it in items
                   if all(t in it["search_text"] for t in tokens)]
        total = len(matched)
        pagecount = max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE)
        chunk = matched[(pg - 1) * _PAGE_SIZE: pg * _PAGE_SIZE]
        return ([self._catalog_card(it) for it in chunk],
                total, pagecount, "合集站内搜索")

    # ---- Google CSE（search.pikpak.fans 的实际搜索后端） ----
    def _search_cse(self, keyword, pg):
        """直连 cse.google.com/cse/element/v1。

        返回 (cards, total, pagecount)；CSE 明确返回 0 条也算成功。
        接口不通/解析失败返回 None，交给上层回退。
        """
        for attempt in range(2):
            try:
                token = self._cse_token_value(force=attempt > 0)
                params = {
                    "rsz": "filtered_cse",
                    "num": 10,
                    "hl": "zh-CN",
                    "source": "gcsc",
                    "start": (pg - 1) * 10,
                    "cselibv": self._cse_libv,
                    "cx": _CSE_CX,
                    "q": keyword,
                    "safe": "off",
                    "cse_tok": token,
                    "sort": "",
                    "exp": "cc,apo",
                    "callback": "google.search.cse.api1192",
                    "rurl": _SEARCH_BASE + "/?lang=zh",
                }
                url = ("https://cse.google.com/cse/element/v1?"
                       + urllib.parse.urlencode(params))
                text = self._http_get_text(
                    url, _SEARCH_BASE + "/?lang=zh", timeout=15)
                data = self._parse_jsonp(text)
                if not isinstance(data, dict) or "results" not in data:
                    continue
                return self._cse_cards(data, pg)
            except Exception:
                continue
        return None

    def _cse_token_value(self, force=False):
        now = time.time()
        if (not force and self._cse_token
                and now - self._cse_token_time < 600):
            return self._cse_token
        try:
            js = self._http_get_text(
                "https://cse.google.com/cse.js?cx=" + _CSE_CX,
                _SEARCH_BASE + "/?lang=zh", timeout=12)
            m = re.search(
                r"cse_token[\"']?\s*[:=]\s*[\"']([^\"']+)[\"']", js)
            if not m:
                m = re.search(
                    r"cse_token.{0,40}?([A-Za-z0-9_\-]{10,}:\d{10,})",
                    js, re.S)
            if not m:
                m = re.search(r"cse_tok=([^&\"'\\]+)", js)
            if m:
                self._cse_token = urllib.parse.unquote(m.group(1))
                self._cse_token_time = now
            libv = re.search(
                r"cselib(?:v|Version)[\"']?\s*[:=]\s*[\"']([^\"']+)[\"']",
                js)
            if libv:
                self._cse_libv = libv.group(1)
        except Exception:
            pass
        return self._cse_token or _CSE_TOKEN_FALLBACK

    @staticmethod
    def _parse_jsonp(text):
        s = str(text or "").strip()
        m = re.search(r"\((\{.*\})\)\s*;?\s*$", s, re.S)
        if m:
            s = m.group(1)
        return json.loads(s)

    def _cse_cards(self, data, pg):
        cards = []
        seen = set()
        for item in data.get("results") or []:
            if not isinstance(item, dict):
                continue
            url = str(item.get("unescapedUrl") or item.get("url") or "")
            share = self._parse_one(url)
            if not share or url in seen:
                continue
            seen.add(url)
            title = str(item.get("titleNoFormatting")
                        or item.get("title") or "").strip()
            title = _html.unescape(re.sub(r"<[^>]+>", "", title)).strip()
            if title.endswith(" - PikPak"):
                title = title[:-len(" - PikPak")].strip()
            rich = item.get("richSnippet") or {}
            pic = ""
            for key in ("cseThumbnail", "cseImage"):
                node = rich.get(key) or {}
                if isinstance(node, dict) and node.get("src"):
                    pic = str(node["src"])
                    break
            if not pic:
                pic = str((rich.get("metatags") or {}).get("ogImage")
                          or _LOGO)
            snippet = str(item.get("contentNoFormatting")
                          or item.get("content") or "").strip()
            snippet = _html.unescape(
                re.sub(r"<[^>]+>", "", snippet))
            snippet = re.sub(r"\s+", " ", snippet).strip()
            cards.append(self._pack_card(
                title or share["share_id"], share["share_id"],
                share["pass_code"], pic, snippet[:80] or "PikPak 分享"))
        cursor = data.get("cursor") or {}
        total = 0
        for key in ("estimatedResultCount", "resultCount"):
            try:
                total = int(cursor.get(key))
                break
            except (TypeError, ValueError):
                continue
        if total < len(cards):
            total = len(cards)
        pagecount = min(10, max(pg, (total + 9) // 10)) if total else 1
        return cards, total, pagecount

    def _search_remote(self, keyword, pg):
        """尝试直连 search.pikpak.fans 的搜索接口，失败返回 None。"""
        try:
            if self._search_endpoint:
                result = self._try_search_endpoint(
                    self._search_endpoint, keyword, pg)
                if result and result[0]:
                    return result
            if self._search_candidates is None:
                self._search_candidates = self._discover_search_endpoints()
            for endpoint in self._search_candidates[:6]:
                if endpoint == self._search_endpoint:
                    continue
                result = self._try_search_endpoint(endpoint, keyword, pg)
                if result and result[0]:
                    self._search_endpoint = endpoint
                    return result
        except Exception:
            return None
        return None

    def _discover_search_endpoints(self):
        """从搜索站页面与脚本里找 fetch/API 地址（不写死猜测路径）。"""
        texts = []
        try:
            html = self._http_get_text(
                _SEARCH_BASE + "/?lang=zh", _SEARCH_BASE + "/", timeout=12)
            texts.append(html)
            srcs = re.findall(
                r"<script[^>]+src=[\"']([^\"']+)[\"']", html, re.I)
            fetched = 0
            for src in srcs:
                if fetched >= 3:
                    break
                url = urllib.parse.urljoin(_SEARCH_BASE + "/", src)
                if not url.startswith(_SEARCH_BASE):
                    continue
                try:
                    texts.append(self._http_get_text(
                        url, _SEARCH_BASE + "/?lang=zh", timeout=8))
                    fetched += 1
                except Exception:
                    continue
        except Exception:
            return []
        found = []
        seen = set()
        patterns = [
            r"fetch\(\s*[`'\"]([^`'\"]+)[`'\"]",
            r"axios\.(?:get|post)\(\s*[`'\"]([^`'\"]+)[`'\"]",
            r"[`'\"](https?://[^`'\"\s]+)[`'\"]",
            r"[`'\"](/[^`'\"\s]+)[`'\"]",
        ]
        skip = ("analytics", "gtag", "manifest", "favicon", "telegram",
                "discord", "blocked", "hot-keyword", "upload",
                "recognize", "captcha", "share.pikpak.fans",
                "mypikpak.com", ".css", ".png", ".jpg", ".svg",
                ".ico", ".woff", "fonts.g")
        for text in texts:
            for pattern in patterns:
                for raw in re.findall(pattern, text):
                    ep = raw.replace("\\/", "/").strip()
                    low = ep.lower()
                    if any(s in low for s in skip):
                        continue
                    if not any(k in low for k in
                               ("api", "search", "query", "cse",
                                "customsearch")):
                        continue
                    if ep.endswith(".js"):
                        continue
                    # 模板字符串占位符：分页类换 {page}，其余换 {q}
                    ep = re.sub(
                        r"((?:page|pg|start|offset)=)\$\{[^}]*\}",
                        r"\1{page}", ep, flags=re.I)

                    def _placeholder(m):
                        inner = m.group(0).lower()
                        if any(k in inner for k in
                               ("page", "pg", "start", "offset")):
                            return "{page}"
                        return "{q}"
                    ep = re.sub(r"\$\{[^}]*\}", _placeholder, ep)
                    if ep not in seen:
                        seen.add(ep)
                        found.append(ep)
        found.sort(key=lambda e: (
            0 if "search" in e.lower() else
            1 if "query" in e.lower() else 2, len(e)))
        return found

    def _try_search_endpoint(self, endpoint, keyword, pg):
        url = urllib.parse.urljoin(_SEARCH_BASE + "/", endpoint)
        has_placeholder = any(p in url for p in
                              ("{q}", "{keyword}", "{page}"))
        if has_placeholder:
            url = url.replace("{q}", urllib.parse.quote(keyword))
            url = url.replace("{keyword}", urllib.parse.quote(keyword))
            url = url.replace("{page}", str(pg))
        else:
            sep = "&" if "?" in url else "?"
            url += sep + urllib.parse.urlencode({
                "q": keyword, "page": pg, "lang": "zh",
                "start": (pg - 1) * 10 + 1})
        for method in ("GET", "POST"):
            try:
                if method == "POST" and has_placeholder:
                    continue
                body = None
                headers = {"Accept": "application/json"}
                if method == "POST":
                    body = json.dumps(
                        {"q": keyword, "keyword": keyword,
                         "page": pg, "lang": "zh"}).encode()
                    headers["Content-Type"] = "application/json"
                text = self._http_request_text(
                    url, _SEARCH_BASE + "/?lang=zh", timeout=12,
                    method=method, body=body, extra_headers=headers)
                result = self._extract_search_results(text, pg, keyword)
                if result and result[0]:
                    return result
            except Exception:
                continue
        return None

    def _extract_search_results(self, text, pg, keyword=""):
        cards = []
        seen = set()
        total = 0
        try:
            data = json.loads(text)
        except Exception:
            data = None
        if data is not None:
            stack = [data]
            while stack:
                node = stack.pop()
                if isinstance(node, dict):
                    for key in ("totalResults", "total", "count",
                                "total_count"):
                        try:
                            n = int(node.get(key))
                            if n > total:
                                total = n
                        except (TypeError, ValueError):
                            pass
                    card = self._search_card_from_dict(node, seen)
                    if card:
                        cards.append(card)
                    stack.extend(node.values())
                elif isinstance(node, list):
                    stack.extend(node)
        elif keyword and keyword.lower() in text.lower():
            # HTML 兜底：页面含关键词时才提取分享链接，避免误抓示例链接
            for m in re.finditer(
                    r"https://mypikpak\.com/s/([A-Za-z0-9_\-]+)", text):
                sid = m.group(1)
                if sid in seen:
                    continue
                seen.add(sid)
                cards.append(self._pack_card(
                    sid, sid, "", _LOGO, "PikPak 分享"))
        if not cards:
            return None
        if total < len(cards):
            total = len(cards)
        pagecount = max(pg, (total + 9) // 10) if total > len(cards) else pg
        return cards, total, pagecount

    def _search_card_from_dict(self, node, seen):
        link = ""
        for key in ("link", "url", "shareUrl", "share_url", "href"):
            v = node.get(key)
            if isinstance(v, str) and "mypikpak.com/s/" in v:
                link = v
                break
        share = self._parse_one(link) if link else None
        if not share:
            sid = node.get("share_id") or node.get("shareId")
            if sid and (node.get("title") or node.get("name")):
                share = {"share_id": str(sid), "pass_code": ""}
        if not share or share["share_id"] in seen:
            return None
        seen.add(share["share_id"])
        title = str(node.get("title") or node.get("name") or "").strip()
        title = _html.unescape(re.sub(r"<[^>]+>", "", title)).strip()
        pic = ""
        for key in ("thumbnail", "thumb", "pic", "image", "poster"):
            v = node.get(key)
            if isinstance(v, str) and v.startswith("http"):
                pic = v
                break
        if not pic:
            pagemap = node.get("pagemap") or {}
            thumbs = pagemap.get("cse_thumbnail") or []
            if thumbs and isinstance(thumbs[0], dict):
                pic = str(thumbs[0].get("src") or "")
        snippet = str(node.get("snippet") or node.get("desc")
                      or node.get("description") or "").strip()
        snippet = _html.unescape(re.sub(r"<[^>]+>", "", snippet))
        return self._pack_card(title or share["share_id"],
                               share["share_id"], share["pass_code"],
                               pic or _LOGO, snippet[:60] or "PikPak 分享")

    # ================= HTTP =================
    def _http_get_text(self, url, referer="", timeout=20):
        return self._http_request_text(url, referer, timeout)

    def _http_get_json(self, url, referer="", timeout=20):
        return json.loads(self._http_get_text(url, referer, timeout))

    @staticmethod
    def _http_request_text(url, referer="", timeout=20, method="GET",
                           body=None, extra_headers=None):
        headers = {
            "User-Agent": _BROWSER_UA,
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        if referer:
            headers["Referer"] = referer
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(url, data=body, headers=headers,
                                     method=method)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            encoding = (r.headers.get("Content-Encoding") or "").lower()
        if encoding == "gzip" or raw[:2] == b"\x1f\x8b":
            try:
                raw = gzip.decompress(raw)
            except Exception:
                pass
        return raw.decode("utf-8", "ignore")

    # ================= 分享链接解析（沿用 v2） =================
    def _parse_one(self, item, name=""):
        if isinstance(item, dict):
            name = str(item.get("name") or name or "")
            pwd = str(item.get("pass_code") or item.get("pwd")
                      or item.get("password") or "")
            raw = str(item.get("url") or item.get("link")
                      or item.get("share_id") or item.get("id") or "")
            one = self._parse_one(raw, name)
            if one and pwd and not one["pass_code"]:
                one["pass_code"] = pwd
            return one
        s = str(item or "").strip()
        if not s:
            return None
        if "@@" in s:
            head, tail = s.split("@@", 1)
            if "://" not in head and tail.strip():
                name = head.strip() or name
                s = tail.strip()
        share_id, pass_code = "", ""
        m = re.search(r"/s/([A-Za-z0-9_\-]+)", s)
        if m:
            share_id = m.group(1)
            pm = re.search(r"[?&](?:pwd|pass_code|password)=([^&]+)", s)
            if pm:
                pass_code = urllib.parse.unquote(pm.group(1))
        else:
            parts = s.split("$$$", 1)
            share_id = parts[0].strip()
            if len(parts) > 1:
                pass_code = parts[1].strip()
        if not share_id or " " in share_id:
            return None
        url = s if s.startswith("http") else (
            "https://mypikpak.com/s/" + share_id
            + (("?pwd=" + urllib.parse.quote(pass_code))
               if pass_code else ""))
        return {"name": name, "share_id": share_id,
                "pass_code": pass_code, "pass_token": "", "url": url}

    def _parse_shares(self, extend):
        items = []
        if isinstance(extend, dict):
            if any(extend.get(k) for k in ("url", "link", "share_id", "id")):
                one = self._parse_one(extend)
                return [one] if one else []
            for k in ("shares", "links", "urls", "url", "link", "ext"):
                if extend.get(k):
                    return self._parse_shares(extend[k])
            for k, v in extend.items():
                one = self._parse_one(v, str(k))
                if one:
                    items.append(one)
            return items
        if isinstance(extend, (list, tuple)):
            for it in extend:
                items.extend(self._parse_shares(it)
                             if isinstance(it, (list, tuple, dict))
                             else [x for x in [self._parse_one(it)] if x])
            return items
        s = str(extend or "").strip()
        if not s:
            return items
        if s[0] in "[{":
            try:
                return self._parse_shares(json.loads(s))
            except Exception:
                pass
        for part in re.split(r"[|\r\n;]+", s):
            one = self._parse_one(part)
            if one:
                items.append(one)
        return items

    # ================= ID 编解码 =================
    @staticmethod
    def _pack_card(name, share_id, pass_code, pic, remarks):
        return {
            "vod_id": "share|%s|%s|%s" % (share_id, pass_code or "", name),
            "vod_name": name,
            "vod_pic": pic or _LOGO,
            "vod_remarks": remarks or "",
            "vod_tag": "folder",
        }

    @staticmethod
    def _parse_pack_id(tid):
        parts = str(tid).split("|", 3)
        share_id = parts[1] if len(parts) > 1 else ""
        pass_code = parts[2] if len(parts) > 2 else ""
        name = parts[3] if len(parts) > 3 else ""
        return share_id, pass_code, name

    @staticmethod
    def _parse_dir_id(tid):
        parts = str(tid).split("|", 3)
        share_id = parts[1] if len(parts) > 1 else ""
        pass_code = parts[2] if len(parts) > 2 else ""
        parent_id = parts[3] if len(parts) > 3 else ""
        return share_id, pass_code, parent_id

    @staticmethod
    def _parse_file_id(vid):
        parts = str(vid or "").split("|", 4)
        if parts and parts[0] == "file":
            share_id = parts[1] if len(parts) > 1 else ""
            pass_code = parts[2] if len(parts) > 2 else ""
            file_id = parts[3] if len(parts) > 3 else ""
            name = parts[4] if len(parts) > 4 else ""
            return share_id, pass_code, file_id, name
        return "", "", "", str(vid or "")

    def _file_card(self, share_id, pass_code, f):
        name = str(f.get("name") or "")
        if f.get("kind") == "drive#folder":
            return {
                "vod_id": "dir|%s|%s|%s" % (share_id, pass_code or "",
                                             f.get("id") or ""),
                "vod_name": name,
                "vod_pic": f.get("thumbnail_link") or "",
                "vod_remarks": "目录",
                "vod_tag": "folder",
            }
        if not name.lower().endswith(_VIDEO_EXT):
            return None
        size = int(f.get("size") or 0)
        remark = ("%.1fGB" % (size / 1024 ** 3) if size >= 1024 ** 3
                  else "%dMB" % (size / 1024 ** 2))
        return {
            "vod_id": "file|%s|%s|%s|%s" % (share_id, pass_code or "",
                                             f.get("id") or "", name),
            "vod_name": name,
            "vod_pic": f.get("thumbnail_link") or "",
            "vod_remarks": remark,
            "vod_tag": "file",
        }

    # ================= PikPak 分享 API（沿用 v2，改为按 share_id） =================
    def _build_ua(self):
        sha = hashlib.sha1(
            (self.device + _PACKAGE + "1appkey").encode()).hexdigest()
        sign = "div101." + self.device + hashlib.md5(
            sha.encode()).hexdigest()
        return ("ANDROID-%s/%s protocolVersion/200 accesstype/ "
                "clientid/%s clientversion/%s action_type/ "
                "networktype/WIFI sessionid/ deviceid/%s "
                "providername/NONE devicesign/%s refresh_token/ "
                "sdkversion/2.0.6.206003 datetime/%d usrno/ "
                "appname/android-%s session_origin/ grant_type/ appid/ "
                "clientip/ devicename/Xiaomi_M2004j7ac osversion/13 "
                "platformversion/10 accessmode/ devicemodel/M2004J7AC"
                % (_PACKAGE, _VERSION, _CLIENT_ID, _VERSION, self.device,
                   sign, int(time.time() * 1000), _PACKAGE))

    def _req(self, url, method="GET", body=None, retry=True):
        headers = {"User-Agent": self._ua, "X-Client-ID": _CLIENT_ID,
                   "X-Device-ID": self.device,
                   "X-Captcha-Token": self.token,
                   "Content-Type": "application/json"}
        req = urllib.request.Request(url, data=body, headers=headers,
                                     method=method)
        with urllib.request.urlopen(req, timeout=20) as r:
            j = json.loads(r.read().decode("utf-8", "ignore"))
        if isinstance(j, dict) and j.get("error_code") == 9 and retry:
            path = urllib.parse.urlparse(url).path
            self._refresh_captcha(method + ":" + path)
            return self._req(url, method, body, retry=False)
        return j

    def _refresh_captcha(self, action):
        ts = str(int(time.time() * 1000))
        s = _CLIENT_ID + _VERSION + _PACKAGE + self.device + ts
        for a in _ALGOS:
            s = hashlib.md5((s + a).encode()).hexdigest()
        body = json.dumps({
            "action": action, "captcha_token": self.token,
            "client_id": _CLIENT_ID, "device_id": self.device,
            "meta": {"client_version": _VERSION, "package_name": _PACKAGE,
                     "user_id": "", "timestamp": ts,
                     "captcha_sign": "1." + s}}).encode()
        j = self._req("https://user.mypikpak.net/v1/shield/captcha/init",
                      "POST", body, retry=False)
        self.token = (j or {}).get("captcha_token") or ""

    def _share_root(self, share_id, pass_code):
        if not self.token:
            self._refresh_captcha("GET:/drive/v1/share")
        files, page_token = [], ""
        for _ in range(10):
            params = {"share_id": share_id, "pass_code": pass_code or "",
                      "thumbnail_size": "SIZE_LARGE", "limit": "100"}
            if page_token:
                params["page_token"] = page_token
            j = self._req("https://api-drive.mypikpak.net/drive/v1/share?"
                          + urllib.parse.urlencode(params))
            token = (j or {}).get("pass_code_token") or ""
            if token:
                self._pass_tokens[share_id] = token
            files.extend((j or {}).get("files") or [])
            page_token = (j or {}).get("next_page_token") or ""
            if not page_token:
                break
        return files

    def _list_dir(self, share_id, pass_code, parent_id):
        if not self.token:
            self._refresh_captcha("GET:/drive/v1/share/detail")
        if not self._pass_tokens.get(share_id):
            try:
                self._share_root(share_id, pass_code)
            except Exception:
                pass
        files, page_token, refreshed = [], "", False
        for _ in range(20):
            qs = urllib.parse.urlencode({
                "parent_id": parent_id, "share_id": share_id,
                "thumbnail_size": "SIZE_LARGE", "with_audit": "true",
                "limit": "100",
                "filters": '{"phase":{"eq":"PHASE_TYPE_COMPLETE"},'
                           '"trashed":{"eq":false}}',
                "page_token": page_token,
                "pass_code_token": self._pass_tokens.get(share_id, "")})
            j = self._req(
                "https://api-drive.mypikpak.net/drive/v1/share/detail?"
                + qs)
            if (j or {}).get("share_status") not in ("OK", None, ""):
                if refreshed:
                    break
                refreshed = True
                self._share_root(share_id, pass_code)
                continue
            files.extend((j or {}).get("files") or [])
            page_token = (j or {}).get("next_page_token") or ""
            if not page_token:
                break
        return files

    def _root_files(self, share_id, pass_code):
        files = self._share_root(share_id, pass_code)
        if len(files) == 1 and files[0].get("kind") == "drive#folder":
            files = self._list_dir(share_id, pass_code, files[0].get("id"))
        return files

    # ================= 工具 =================
    @staticmethod
    def _safe_page(pg):
        try:
            return max(1, int(pg or 1))
        except (TypeError, ValueError):
            return 1

    @staticmethod
    def _safe_extend(extend):
        if isinstance(extend, dict):
            return extend
        try:
            value = json.loads(extend or "{}")
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}

    @staticmethod
    def _page(items, pg, pagecount, total):
        return {"list": items, "page": pg, "pagecount": pagecount,
                "limit": len(items), "total": total}

    def destroy(self):
        pass

    def isVideoFormat(self, url):
        pass

    def manualVideoCheck(self):
        pass

    def localProxy(self, param):
        pass
