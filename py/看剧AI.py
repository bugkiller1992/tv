"""
@header({
  searchable: 1,
  filterable: 1,
  quickSearch: 1,
  title: '看剧AI',
  lang: 'hipy',
})
"""
# -*- coding: utf-8 -*-
"""
看剧AI · TVBox / hipy 通用 py 源 v1
原站 https://kanju.ai （Vite SPA + 自有 /v1 JSON API，非 MacCMS），
机制按海阔视界小程序「看剧AI」探站笔记对表，2026-12-18 实站复验：
签名密钥未轮换，build-version 已轮换到 2026.12.14.1 版（见下），
客户端头名现行 x-ai-movie-* 形式；feed 现 8 板块×12 卡；详情现
一次返回全部可播集（仍按 has_more 翻页兜底）；电影 resolve 现
43 条线（11 官方 + 32 第三方）。

签名（全部 /v1/ 请求必需，否则 401）：
  HMAC-SHA256，key 为前端 bundle 写死的 64 位 hex 串（ASCII 当 key），
  消息 = METHOD + "\\n" + pathname+search + "\\n" + timestamp_ms
         + "\\n" + nonce(16 随机字节 hex)，
  头 x-ai-movie-timestamp / -nonce / -signature + 客户端四头
  （client-name=dianyingtiantang-frontend、client-version=1.0.0、
   build-version=dianyingtiantang-v2026.12.14.1-…-web、
   protocol-version=2026-07-05.library-v2.playback-v1）
  + X-AI-Movie-Site-Host。纯标准库 hashlib/hmac 实现，零第三方依赖
  （禁 requests，与星帆影视.py / Pektino.py 同口径）。

数据链路：
  首页推荐  GET /v1/feed/home（8 板块×12 卡，homeVideoContent 取
            首板块「大家都在看」）
  浏览/搜索 GET /v1/browse/catalog?kind=&genre=&exclude_genres=&
            area=&language=&year=/year_gte=/year_lte=&
            sort=heat_desc|updated_desc|trending(+window=day)&
            hot_list_key=&q=&page=&limit=
            -> {cards[], pagination{page,limit,total(上限1000),
               has_more,next_page}}
  周表      GET /v1/watch-calendar?week=current|next&kind=&
            weekday=&sort=heat|year&limit=&cursor=
            （kind=all 只给当天 4 类各 6 条 preview；单类才有
             limit + 游标翻页，游标走 more_url 原样请求）
  详情      GET /v1/catalog/{id} -> episodes + episode_pagination
            {has_more}；不足时 GET /v1/catalog/{id}/episodes?
            offset=&limit= 续取（只认 has_more，total_count 不可信）
  播放      GET /v1/playback/resolve/{episode_token}
            -> line_options[]（约 33-43 条，selected 为站方轮换的
               默认线，不写死、详情里排第一，其余全暴露）
            官方线 url=resolve://<ticket>，须第二步
            POST /v1/playback/resolve-line?view=compact {ticket}
            -> 字节跳动直链（MP4，可能是 .jpg/.image 后缀走图片
               CDN，首字节 ftypisom，parse=0 交壳子按内容播）；
            第三方线 url 即直链 m3u8。
            电影官方线需匿名会话：POST /v1/users/anonymous
            {anonymous_id} 得 ai_movie_session cookie（只在
            cookie 里），无会话 resolve-line 401，带会话 201，
            ticket 可复用。剧集不需要，但本源统一预建会话，
            401 时清会话重建并重试同一 ticket 一次。

分类：AI找剧（板块筛选：大家都在看/韩剧在追/日剧上新/美剧续看/
国产新剧/高分电影/电影热播/院线热映，走各板块 browse 参数分页）/
最近更新 / 电视剧 / 电影 / 动漫 / 综艺 / 短剧 / 纪录片 / 体育 /
追剧周表。adult 不收；纪录片/体育 2026-12-18 实测均有内容故收
（站方 bootstrap 无其筛选 taxonomy，只给地区/语言/年份/排序）。
筛选 taxonomy 按 bootstrap 现行值（短剧「真人剧」=
exclude_genres=AI漫剧、「漫剧」=genre=AI漫剧；短剧 status/
orientation 两行站方 enabled=false，接口不支持，不做）。
周表在 py 形态的近似：分类 + 筛选（本周/下周、星期、种类、
热度/年份）；「全部」种类只有当天每类 6 条 preview（接口形态
所限，选具体种类可游标翻全量）；星期默认今天（下周默认周一，
由筛选 init 给出，壳子不认 init 时默认周一）。

播放头：2026-12-18 实测官方 MP4 与第三方 m3u8 带 UA、带
UA+Referer(kanju.ai) 均 206 可播，故 header 给 UA+Referer
（与 Pektino 的 twimg 禁 Referer 相反，勿套）。playerContent
现解析：按详情选的线 id 在新 resolve 里对线（playback_source_id
跨 resolve 稳定），失败有界切下一线（指定线 -> selected ->
官方线 -> 第三方线，上限 5 次探活，Range 探首字节/清单，
probe=0 可关）。全部失败时回退任一直链 m3u8，再不行返回空。

extend 可选配置（JSON 字符串或 dict，中英文键名兼容，非法钳制）：
  {"base":"https://kanju.ai","timeout":15,"probe":1}
  base 换镜像域名时签名照旧（X-AI-Movie-Site-Host 跟随 base 主机）；
  timeout 钳制 4-30 秒；probe=0 不探活直接给指定线。

TVBox 配置片段（filterable 必须为 1 才能选类型/地区/年份等筛选）：
  {"key":"kanjuai","name":"看剧AI","type":3,"api":"看剧AI.py",
   "searchable":1,"quickSearch":1,"filterable":1}
"""
import gzip
import hashlib
import hmac
import html as html_lib
import http.cookiejar
import json
import os
import re
import ssl
import time
import urllib.request
import uuid
import zlib
from urllib.parse import quote, urlparse

try:
    from base.spider import Spider as BaseSpider
except Exception:
    class BaseSpider(object):
        pass

ROOT = "https://kanju.ai"
UA = ("Mozilla/5.0 (Linux; Android 13; OPPO Find N3) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36")
SIGN_KEY = b"557d0e4ae929f438da6bd84412374e6086b8af09b3fed54bf22601d5bf8c54a0"
CLIENT_HEADERS = {
    "x-ai-movie-client-name": "dianyingtiantang-frontend",
    "x-ai-movie-client-version": "1.0.0",
    "x-ai-movie-build-version":
        "dianyingtiantang-v2026.12.14.1-liquid-player-tab-width-0202308ff4a3-web",
    "x-ai-movie-protocol-version": "2026-07-05.library-v2.playback-v1",
}
PAGE_SIZE = 24
VIDEO_RE = re.compile(r"(?i)\.(?:mp4|m3u8|flv|mkv|mov|mpd|ts)(?:[?#].*)?$")

# 分类：(tid, 名称)；tid 即站方 kind，recommend/updates/calendar 为特殊类
CATS = [
    ("recommend", "AI找剧"),
    ("updates", "最近更新"),
    ("series", "电视剧"),
    ("movie", "电影"),
    ("anime", "动漫"),
    ("variety", "综艺"),
    ("short_drama", "短剧"),
    ("documentary", "纪录片"),
    ("sports", "体育"),
    ("calendar", "追剧周表"),
]
KINDS = ("series", "movie", "anime", "variety", "short_drama",
         "documentary", "sports")
KIND_NAME = {"series": "电视剧", "movie": "电影", "anime": "动漫",
             "variety": "综艺", "short_drama": "短剧",
             "documentary": "纪录片", "sports": "体育"}

# AI找剧板块：(筛选值, 名称, browse 参数)——与 feed 板块 browse 对表
SECTIONS = [
    ("trending", "大家都在看", {"sort": "trending", "window": "day"}),
    ("tv_korean", "韩剧在追", {"hot_list_key": "tv_korean"}),
    ("tv_japanese", "日剧上新", {"hot_list_key": "tv_japanese"}),
    ("tv_american", "美剧续看", {"hot_list_key": "tv_american"}),
    ("tv_domestic", "国产新剧", {"hot_list_key": "tv_domestic"}),
    ("movie_high_score", "高分电影", {"hot_list_key": "movie_high_score"}),
    ("movie_hot", "电影热播", {"hot_list_key": "movie_hot"}),
    ("movie_nowplaying", "院线热映",
     {"hot_list_key": "movie_nowplaying", "include_unavailable": "true"}),
]

# 筛选 taxonomy（bootstrap 2026-12-18 现行值）：genre 值带 ! 前缀
# 表示 exclude_genres（短剧「真人剧」）
GENRES = {
    "movie": ["喜剧", "爱情", "动作", "犯罪", "科幻", "奇幻", "冒险",
              "灾难", "恐怖", "惊悚", "剧情", "战争", "歌舞", "经典",
              "悬疑", "动画", "同性", "网络电影"],
    "series": ["偶像", "爱情", "言情", "古装", "历史", "玄幻", "谍战",
               "历险", "都市", "科幻", "军旅", "喜剧", "武侠", "江湖",
               "罪案", "青春", "家庭", "战争", "悬疑", "穿越", "宫廷",
               "神话", "商战", "警匪", "动作", "惊悚", "剧情", "同性",
               "奇幻"],
    "anime": ["热血", "格斗", "机战", "少女", "竞技", "科幻", "魔幻",
              "爆笑", "推理", "冒险", "恋爱", "校园", "治愈", "泡面",
              "穿越", "灵异", "耽美", "剧场版"],
    "variety": ["真人秀", "选秀", "网综", "脱口秀", "搞笑", "竞技",
                "情感", "访谈", "演唱会", "晚会"],
    "short_drama": [("真人剧", "!AI漫剧"), ("漫剧", "AI漫剧"), "偶像",
                    "爱情", "言情", "古装", "历史", "玄幻", "谍战",
                    "都市", "历险", "科幻", "军旅", "喜剧", "武侠",
                    "江湖", "罪案", "青春", "家庭", "战争", "悬疑",
                    "穿越", "宫廷", "神话", "商战", "警匪", "动作",
                    "惊悚", "剧情", "同性", "奇幻", "女性", "系统",
                    "逆袭", "无敌", "乡村", "古风", "赘婿", "萌宝",
                    "种田", "犯罪", "年代", "志怪", "战神", "婚姻",
                    "现言", "宫斗", "友情", "职场", "民国", "法律",
                    "抗战", "时空", "反转", "仙侠", "末世", "体育",
                    "刑侦", "成长", "游戏", "脑洞", "冒险", "恐怖",
                    "古代", "医疗", "推理", "灾难", "搞笑", "玄学",
                    "轻喜剧", "家族", "超凡", "日常", "伦理", "重生",
                    "经营", "温情"],
}
AREAS = [("大陆", "中国大陆"), ("香港", "中国香港"), ("台湾", "中国台湾"),
         ("日本", "日本"), ("韩国", "韩国"), ("欧美", "欧美"),
         ("英国", "英国"), ("泰国", "泰国")]
LANGUAGES = ["国语", "粤语", "英语", "韩语", "日语", "西班牙语", "法语",
             "德语", "意大利语", "泰国语"]
SORTS = [("heat_desc", "最热"), ("updated_desc", "最新"),
         ("trending", "热播")]

# 安全过滤：adult 类不收；标题/类型命中红词的条目丢弃（动漫「少女」
# 是站方正常 taxonomy，不入红词；只拦未成年人性化/非自愿等）
RED_WORDS = ["萝莉", "幼女", "学生妹", "teen", "loli", "underage",
             "未成年", "乱伦", "incest", "偷拍", "candid", "强奸",
             "rape", "处女", "virgin-girl", "17岁", "16岁", "15岁",
             "14岁", "13岁", "12岁", "童颜", "小学生", "初中生",
             "高中生", "jk制服", "adult"]


def _is_red(text):
    t = str(text or "").lower()
    return any(w in t for w in RED_WORDS)


def _to_int(v):
    try:
        return int(float(v))
    except Exception:
        return 0


def _clean(v):
    return html_lib.unescape(re.sub(r"<[^>]+>", "", str(v or ""))).strip()


def _join(v):
    if isinstance(v, (list, tuple)):
        return " ".join(_clean(x) for x in v if _clean(x))
    return _clean(v)


class Spider(BaseSpider):
    def __init__(self):
        self.base = ROOT
        self.timeout = 15
        self.probe = True
        self.ctx = ssl.create_default_context()
        self.ctx.check_hostname = False
        self.ctx.verify_mode = ssl.CERT_NONE
        self.jar = http.cookiejar.CookieJar()
        self._session_ok = False
        self._anon_id = "kjpy-" + uuid.uuid4().hex
        self._cursor_cache = {}  # (week,kind,weekday,sort,page) -> more_url

    # ---------- 基础 ----------
    def getName(self):
        return "看剧AI"

    def init(self, extend=""):
        cfg = {}
        if isinstance(extend, dict):
            cfg = extend
        else:
            text = str(extend or "").strip()
            if text.startswith("{"):
                try:
                    cfg = json.loads(text)
                except Exception:
                    cfg = {}
            elif text.startswith("http"):
                cfg = {"base": text}

        def pick(*keys):
            for k in keys:
                if cfg.get(k) not in (None, ""):
                    return cfg.get(k)
            return None

        base = str(pick("base", "api", "域名", "地址") or "").rstrip("/")
        if base:
            if not base.startswith("http"):
                base = "https://" + base
            if base != self.base:
                self.base = base
                self.jar = http.cookiejar.CookieJar()
                self._session_ok = False
        try:
            self.timeout = max(4, min(30, int(pick("timeout", "超时") or 15)))
        except Exception:
            self.timeout = 15
        if str(pick("probe", "探活")) in ("0", "false", "False"):
            self.probe = False
        return self

    def isVideoFormat(self, url):
        return bool(VIDEO_RE.search(str(url or "")))

    def manualVideoCheck(self):
        return False

    # ---------- 签名 API 层 ----------
    def _api(self, method, path, body=None):
        """签名请求 /v1/ 接口，返回 (status, dict)。网络错误/5xx
        重试（实验室实测偶发 SSL EOF），4xx 不重试。每试重签
        （timestamp/nonce 不复用）。cookie jar 统一携带匿名会话。"""
        last = None
        for attempt in range(3):
            ts = str(int(time.time() * 1000))
            nonce = os.urandom(16).hex()
            msg = "%s\n%s\n%s\n%s" % (method, path, ts, nonce)
            sig = hmac.new(SIGN_KEY, msg.encode("utf-8"),
                           hashlib.sha256).hexdigest()
            headers = {
                "User-Agent": UA,
                "Accept": "application/json",
                "Accept-Language": "zh-CN,zh;q=0.9",
                "Accept-Encoding": "gzip, deflate",
                "Referer": self.base + "/",
                "x-ai-movie-timestamp": ts,
                "x-ai-movie-nonce": nonce,
                "x-ai-movie-signature": sig,
                "X-AI-Movie-Site-Host":
                    urlparse(self.base).netloc or "kanju.ai",
            }
            headers.update(CLIENT_HEADERS)
            data = None
            if body is not None:
                data = json.dumps(body).encode("utf-8")
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(self.base + path, data=data,
                                         headers=headers, method=method)
            opener = urllib.request.build_opener(
                urllib.request.HTTPSHandler(context=self.ctx),
                urllib.request.HTTPCookieProcessor(self.jar))
            try:
                with opener.open(req, timeout=self.timeout) as r:
                    status, raw = r.status, r.read()
                    enc = (r.headers.get("Content-Encoding") or "").lower()
            except urllib.error.HTTPError as e:
                status, raw = e.code, e.read()
                enc = (e.headers.get("Content-Encoding") or "").lower() \
                    if e.headers else ""
            except Exception as e:
                last = e
                if attempt < 2:
                    time.sleep(0.6)
                continue
            if enc == "gzip" or raw[:2] == b"\x1f\x8b":
                try:
                    raw = gzip.decompress(raw)
                except Exception:
                    pass
            elif enc == "deflate":
                try:
                    raw = zlib.decompress(raw)
                except Exception:
                    pass
            if status >= 500 and attempt < 2:
                last = RuntimeError("HTTP %d" % status)
                time.sleep(0.6)
                continue
            try:
                return status, json.loads(raw.decode("utf-8", "ignore"))
            except Exception:
                return status, {}
        raise RuntimeError("服务不可达: %s" % last)

    def _ensure_session(self, force=False):
        """匿名会话（电影官方线必需）。凭证只在 cookie 里。"""
        if self._session_ok and not force:
            return True
        if force:
            self.jar = http.cookiejar.CookieJar()
            self._session_ok = False
        try:
            status, _r = self._api("POST", "/v1/users/anonymous",
                                   {"anonymous_id": self._anon_id})
            self._session_ok = status in (200, 201)
        except Exception:
            self._session_ok = False
        return self._session_ok

    @staticmethod
    def _qs(params):
        parts = []
        for k, v in params.items():
            if v in (None, ""):
                continue
            parts.append("%s=%s" % (k, quote(str(v), safe="")))
        return ("?" + "&".join(parts)) if parts else ""

    # ---------- 卡片 ----------
    def _card(self, c):
        if not isinstance(c, dict):
            return None
        vid = str(c.get("id") or "").strip()
        title = _clean(c.get("title"))
        kind = str(c.get("content_kind") or "")
        if not vid or not title or kind == "adult":
            return None
        if _is_red(title) or _is_red(_join(c.get("genres"))):
            return None
        remarks = _clean(c.get("remarks") or
                         c.get("latest_episode_label") or "")
        year = _to_int(c.get("year"))
        return {
            "vod_id": vid,
            "vod_name": title,
            "vod_pic": str(c.get("poster_url") or c.get("carousel_url")
                           or ""),
            "vod_remarks": remarks,
            "vod_year": str(year) if year else "",
            "vod_area": _clean(c.get("area")),
            "vod_lang": _clean(c.get("language")),
            "vod_actor": _join(c.get("actors")),
            "vod_director": _join(c.get("directors")),
            "vod_content": _clean(c.get("description")),
            "type_name": KIND_NAME.get(kind, ""),
        }

    def _cards(self, raw_list):
        out, seen = [], set()
        for c in raw_list or []:
            card = self._card(c)
            if card and card["vod_id"] not in seen:
                seen.add(card["vod_id"])
                out.append(card)
        return out

    def _browse(self, params, pg):
        """GET /v1/browse/catalog -> (cards, pagecount, total)"""
        p = dict(params)
        p["page"] = pg
        p["limit"] = PAGE_SIZE
        status, r = self._api("GET", "/v1/browse/catalog" + self._qs(p))
        if status != 200 or not isinstance(r, dict):
            return [], 0, 0
        cards = self._cards(r.get("cards"))
        pag = r.get("pagination") or {}
        total = _to_int(pag.get("total"))
        if pag.get("has_more"):
            pagecount = pg + 1
            if total > 0:
                pagecount = max(pagecount,
                                (total + PAGE_SIZE - 1) // PAGE_SIZE)
        else:
            pagecount = pg
            if not total:
                total = (pg - 1) * PAGE_SIZE + len(cards)
        return cards, pagecount, total

    # ---------- 目录 / 筛选 ----------
    @staticmethod
    def _opts(pairs, all_label=None):
        vals = []
        if all_label is not None:
            vals.append({"n": all_label, "v": ""})
        for item in pairs:
            if isinstance(item, (list, tuple)):
                vals.append({"n": item[0], "v": item[1]})
            else:
                vals.append({"n": item, "v": item})
        return vals

    def _year_opts(self):
        y = time.localtime().tm_year
        return [("全部年份", ""), ("今年", "y0"), ("去年", "y1"),
                ("更早", "older"), ("90年代", "90s"), ("80年代", "80s"),
                ("1980年以前", "pre80")]

    @staticmethod
    def _year_params(code):
        y = time.localtime().tm_year
        return {
            "y0": {"year": y},
            "y1": {"year": y - 1},
            "older": {"year_lte": y - 2},
            "90s": {"year_gte": 1990, "year_lte": 1999},
            "80s": {"year_gte": 1980, "year_lte": 1989},
            "pre80": {"year_lte": 1979},
        }.get(code, {})

    def _kind_filters(self, kind):
        rows = []
        if kind in GENRES:
            rows.append({"key": "genre", "name": "类型",
                         "value": self._opts(GENRES[kind], "全部类型")})
        rows.append({"key": "area", "name": "地区",
                     "value": self._opts(AREAS, "全部地区")})
        rows.append({"key": "language", "name": "语言",
                     "value": self._opts(LANGUAGES, "全部语言")})
        rows.append({"key": "year", "name": "年份",
                     "value": self._opts(self._year_opts())})
        rows.append({"key": "sort", "name": "排序",
                     "value": [{"n": n, "v": v} for v, n in SORTS]})
        return rows

    def _filters(self):
        f = {}
        f["recommend"] = [{
            "key": "section", "name": "板块",
            "value": [{"n": n, "v": v} for v, n, _p in SECTIONS]}]
        f["updates"] = [
            {"key": "kind", "name": "种类",
             "value": self._opts(
                 [(KIND_NAME[k], k) for k in KINDS], "全部种类")},
            {"key": "area", "name": "地区",
             "value": self._opts(AREAS, "全部地区")},
            {"key": "year", "name": "年份",
             "value": self._opts(self._year_opts())},
        ]
        for kind in KINDS:
            f[kind] = self._kind_filters(kind)
        today = time.localtime().tm_wday + 1  # 周一=1
        f["calendar"] = [
            {"key": "week", "name": "周次",
             "value": [{"n": "本周", "v": "current"},
                       {"n": "下周", "v": "next"}]},
            {"key": "weekday", "name": "星期", "init": str(today),
             "value": [{"n": n, "v": str(i + 1)} for i, n in enumerate(
                 ["周一", "周二", "周三", "周四", "周五", "周六",
                  "周日"])]},
            {"key": "kind", "name": "种类",
             "value": [{"n": "全部", "v": "all"},
                       {"n": "电视剧", "v": "series"},
                       {"n": "动漫", "v": "anime"},
                       {"n": "综艺", "v": "variety"},
                       {"n": "电影", "v": "movie"}]},
            {"key": "sort", "name": "排序",
             "value": [{"n": "热度", "v": "heat"},
                       {"n": "年份", "v": "year"}]},
        ]
        return f

    def homeContent(self, filter):
        try:
            classes = [{"type_id": tid, "type_name": name}
                       for tid, name in CATS]
            return {"class": classes, "filters": self._filters()}
        except Exception:
            return {"class": [], "filters": {}}

    def homeVideoContent(self):
        try:
            status, r = self._api("GET", "/v1/feed/home")
            if status == 200 and isinstance(r, dict):
                for sec in r.get("sections") or []:
                    cards = self._cards(sec.get("cards"))
                    if cards:
                        return {"list": cards}
            cards, _pc, _t = self._browse(
                {"sort": "trending", "window": "day"}, 1)
            return {"list": cards}
        except Exception:
            return {"list": []}

    # ---------- 分类 ----------
    @staticmethod
    def _ext(ext, *keys):
        for k in keys:
            v = (ext or {}).get(k)
            if v not in (None, ""):
                return str(v)
        return ""

    def categoryContent(self, tid, pg, filter, extend):
        pg = max(1, _to_int(pg) or 1)
        tid = str(tid or "").strip()
        empty = {"list": [], "page": pg, "pagecount": 0,
                 "limit": PAGE_SIZE, "total": 0}
        try:
            ext = extend or {}
            if tid == "calendar":
                return self._calendar(pg, ext)
            if tid == "recommend":
                section = self._ext(ext, "section", "板块") or "trending"
                params = None
                for v, _n, p in SECTIONS:
                    if v == section:
                        params = dict(p)
                        break
                if params is None:
                    params = {"sort": "trending", "window": "day"}
            elif tid == "updates":
                params = {"sort": "updated_desc"}
                kind = self._ext(ext, "kind", "种类")
                if kind in KINDS:
                    params["kind"] = kind
                area = self._ext(ext, "area", "地区")
                if area in dict((v, v) for _n, v in AREAS):
                    params["area"] = area
                params.update(self._year_params(
                    self._ext(ext, "year", "年份")))
            elif tid in KINDS:
                params = {"kind": tid}
                genre = self._ext(ext, "genre", "类型", "分类")
                valid = set()
                for item in GENRES.get(tid, []):
                    valid.add(item[1] if isinstance(item, (list, tuple))
                              else item)
                if genre and genre in valid:
                    if genre.startswith("!"):
                        params["exclude_genres"] = genre[1:]
                    else:
                        params["genre"] = genre
                area = self._ext(ext, "area", "地区")
                if area in dict((v, v) for _n, v in AREAS):
                    params["area"] = area
                lang = self._ext(ext, "language", "语言")
                if lang in LANGUAGES:
                    params["language"] = lang
                params.update(self._year_params(
                    self._ext(ext, "year", "年份")))
                sort = self._ext(ext, "sort", "排序") or "heat_desc"
                if sort not in dict(SORTS):
                    sort = "heat_desc"
                params["sort"] = sort
                if sort == "trending":
                    params["window"] = "day"
            else:
                return empty
            cards, pagecount, total = self._browse(params, pg)
            return {"list": cards, "page": pg,
                    "pagecount": pagecount if cards else pg,
                    "limit": PAGE_SIZE, "total": total}
        except Exception:
            return empty

    def _calendar(self, pg, ext):
        week = self._ext(ext, "week", "周次")
        if week not in ("current", "next"):
            week = "current"
        weekday = _to_int(self._ext(ext, "weekday", "星期"))
        if not 1 <= weekday <= 7:
            weekday = (time.localtime().tm_wday + 1
                       if week == "current" else 1)
        kind = self._ext(ext, "kind", "种类") or "all"
        if kind not in ("all", "series", "anime", "variety", "movie"):
            kind = "all"
        sort = self._ext(ext, "sort", "排序")
        if sort not in ("heat", "year"):
            sort = "heat"
        empty = {"list": [], "page": pg, "pagecount": pg,
                 "limit": PAGE_SIZE, "total": 0}
        if kind == "all":
            # 接口形态：不带 kind 时 weekday/limit 被忽略，只给当天
            # 4 类各 6 条 preview；合并成一页，选具体种类看全量
            if pg > 1:
                return empty
            status, r = self._api(
                "GET", "/v1/watch-calendar" + self._qs(
                    {"week": week, "sort": sort}))
            if status != 200 or not isinstance(r, dict):
                return empty
            day = None
            for d in r.get("days") or []:
                if _to_int(d.get("weekday")) == weekday:
                    day = d
                    break
            if day is None:
                return empty
            raw = []
            for k in ("series", "anime", "variety", "movie"):
                raw.extend(((day.get("groups") or {}).get(k) or {})
                           .get("preview") or [])
            cards = self._cards(raw)
            return {"list": cards, "page": 1, "pagecount": 1,
                    "limit": PAGE_SIZE, "total": len(cards)}
        # 单类：limit + 游标翻页（more_url 原样请求，游标自带签名）
        cache_key = (week, kind, weekday, sort)
        path = None
        if pg > 1:
            path = self._cursor_cache.get(cache_key + (pg,))
            if not path:
                # 壳子跳页/重启后无游标：从第一页有界走游标补齐
                for p in range(1, pg):
                    _c, _pc, _t, nxt = self._calendar_page(
                        week, kind, weekday, sort, p)
                    if not nxt:
                        return empty
                path = self._cursor_cache.get(cache_key + (pg,))
                if not path:
                    return empty
        cards, pagecount, total, _nxt = self._calendar_page(
            week, kind, weekday, sort, pg, path)
        return {"list": cards, "page": pg, "pagecount": pagecount,
                "limit": PAGE_SIZE, "total": total}

    def _calendar_page(self, week, kind, weekday, sort, pg, path=None):
        if not path:
            path = "/v1/watch-calendar" + self._qs({
                "week": week, "kind": kind, "weekday": weekday,
                "sort": sort, "limit": PAGE_SIZE})
        status, r = self._api("GET", path)
        if status != 200 or not isinstance(r, dict):
            return [], pg, 0, None
        day = (r.get("days") or [{}])[0]
        group = ((day.get("groups") or {}).get(kind) or {})
        cards = self._cards(group.get("preview"))
        detail = r.get("detail") or {}
        total = _to_int(detail.get("total") or group.get("total"))
        more_url = group.get("more_url") or ""
        nxt = None
        if detail.get("has_more") and more_url.startswith("/v1/"):
            nxt = more_url
            self._cursor_cache[(week, kind, weekday, sort, pg + 1)] = nxt
        pagecount = pg + 1 if nxt else pg
        if total > 0:
            pagecount = max(pagecount,
                            (total + PAGE_SIZE - 1) // PAGE_SIZE)
        return cards, pagecount, total, nxt

    # ---------- 搜索 ----------
    def searchContent(self, key, quick, pg="1"):
        pg = max(1, _to_int(pg) or 1)
        kw = str(key or "").strip().lstrip("@")
        empty = {"list": [], "page": pg, "pagecount": 0,
                 "limit": PAGE_SIZE, "total": 0}
        if not kw or _is_red(kw):
            return empty
        try:
            cards, pagecount, total = self._browse({"q": kw}, pg)
            return {"list": cards, "page": pg,
                    "pagecount": pagecount if cards else pg,
                    "limit": PAGE_SIZE, "total": total}
        except Exception:
            return empty

    # ---------- 详情 ----------
    @staticmethod
    def _parse_vod_id(raw):
        """vod_id 即 catalog id（av_…，无斜杠）；兼容旧形态
        catalog/{id} 与带域名整链。"""
        s = str(raw or "").strip()
        if s.startswith("http"):
            s = urlparse(s).path
        s = s.strip("/")
        if s.startswith("catalog/"):
            s = s[len("catalog/"):]
        if "/" in s:
            s = s.rsplit("/", 1)[-1]
        return s

    def _all_episodes(self, vid, detail):
        eps = list(detail.get("episodes") or [])
        pag = detail.get("episode_pagination") or {}
        # 只认 has_more（total_count 不可信），空页即停，有界翻页
        guard = 0
        while pag.get("has_more") and guard < 40:
            guard += 1
            offset = len(eps)
            path = "/v1/catalog/%s/episodes" % quote(vid, safe="")
            path += self._qs({"offset": offset, "limit": 96})
            try:
                status, r = self._api("GET", path)
            except Exception:
                break
            if status != 200 or not isinstance(r, dict):
                break
            more = r.get("episodes") or []
            if not more:
                break
            eps.extend(more)
            pag = r.get("episode_pagination") or {}
        out, seen = [], set()
        for e in eps:
            if not isinstance(e, dict):
                continue
            token = str(e.get("token") or e.get("id") or "").strip()
            if not token or token in seen:
                continue
            seen.add(token)
            title = _clean(e.get("title")) or (
                "第%s集" % e.get("number") if e.get("number") else "正片")
            out.append((title.replace("$", "").replace("#", ""), token))
        return out

    def _resolve_lines(self, token):
        """GET resolve -> line_options，selected 排第一，其余保持
        站方顺序全暴露。失败返回 []。"""
        status, r = self._api(
            "GET", "/v1/playback/resolve/" + quote(token, safe=""))
        if status != 200 or not isinstance(r, dict):
            return []
        lines = [L for L in (r.get("line_options") or [])
                 if isinstance(L, dict) and L.get("url")]
        lines.sort(key=lambda L: 0 if L.get("selected") else 1)
        return lines

    @staticmethod
    def _line_key(line):
        """playback_source_id（playback:yj:<hex>）-> hex 段；
        跨 resolve 稳定，选集 id 用 token@hex（无斜杠）。"""
        sid = str(line.get("playback_source_id") or line.get("id") or "")
        key = sid.rsplit(":", 1)[-1].strip()
        return re.sub(r"[^A-Za-z0-9_-]", "", key)

    def detailContent(self, ids):
        try:
            raw = ids[0] if isinstance(ids, (list, tuple)) and ids else ids
            vid = self._parse_vod_id(raw)
            if not vid:
                return {"list": []}
            status, d = self._api(
                "GET", "/v1/catalog/" + quote(vid, safe=""))
            if status != 200 or not isinstance(d, dict) or not d.get("id"):
                return {"list": []}
            if str(d.get("content_kind") or "") == "adult" or \
                    _is_red(d.get("title")):
                return {"list": []}
            episodes = self._all_episodes(vid, d)
            if not episodes:
                return {"list": []}
            # 预热匿名会话（电影官方线必需），失败不挡详情
            self._ensure_session()
            lines = []
            try:
                lines = self._resolve_lines(episodes[0][1])
            except Exception:
                lines = []
            play_from, play_url = [], []
            if lines:
                used_names = {}
                for line in lines:
                    name = _clean(line.get("label") or
                                  line.get("display_label") or
                                  line.get("provider_name") or "线路")
                    name = name.replace("$", "").replace("#", "") or "线路"
                    if name in used_names:
                        used_names[name] += 1
                        name = "%s·%d" % (name, used_names[name])
                    else:
                        used_names[name] = 1
                    key = self._line_key(line)
                    eps = ["%s$%s@%s" % (t, token, key)
                           for t, token in episodes]
                    play_from.append(name)
                    play_url.append("#".join(eps))
            else:
                # resolve 失败兜底：自动线，点播时再现解析选默认线
                play_from.append("自动")
                play_url.append("#".join(
                    "%s$%s" % (t, token) for t, token in episodes))
            year = _to_int(d.get("year"))
            vod = {
                "vod_id": vid,
                "vod_name": _clean(d.get("title")),
                "vod_pic": str(d.get("poster_url") or
                               d.get("carousel_url") or ""),
                "vod_remarks": _clean(d.get("remarks") or
                                      d.get("episode_progress_text")),
                "vod_year": str(year) if year else "",
                "vod_area": _clean(d.get("area")),
                "vod_lang": _clean(d.get("language")),
                "vod_actor": _join(d.get("actors")),
                "vod_director": _join(d.get("directors")),
                "vod_content": _clean(d.get("description")),
                "type_name": KIND_NAME.get(
                    str(d.get("content_kind") or ""), ""),
                "vod_play_from": "$$$".join(play_from),
                "vod_play_url": "$$$".join(play_url),
            }
            return {"list": [vod]}
        except Exception:
            return {"list": []}

    # ---------- 播放 ----------
    def _resolve_line_url(self, line):
        """一条线 -> 直链。官方线 resolve:// 走 resolve-line
        （带匿名会话；401 清会话重建重试同一 ticket 一次）；
        第三方线 url 即直链。失败返回 ''。"""
        url = str(line.get("url") or "")
        if url.startswith("http"):
            return url
        if not url.startswith("resolve://"):
            return ""
        ticket = url[len("resolve://"):]
        self._ensure_session()
        for attempt in range(2):
            try:
                status, r = self._api(
                    "POST", "/v1/playback/resolve-line?view=compact",
                    {"ticket": ticket})
            except Exception:
                return ""
            if status == 401 and attempt == 0:
                if self._ensure_session(force=True):
                    continue
                return ""
            if status in (200, 201) and isinstance(r, dict):
                got = str((r.get("line") or {}).get("url") or "")
                return got if got.startswith("http") else ""
            return ""
        return ""

    def _probe_url(self, url):
        """Range 探首字节：206/200 且像视频（ftyp / #EXTM3U /
        video 或 mpegurl 类型）算可播。带 UA+Referer（实测可播）。"""
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": UA, "Referer": self.base + "/",
                "Range": "bytes=0-1023"})
            opener = urllib.request.build_opener(
                urllib.request.HTTPSHandler(context=self.ctx))
            with opener.open(req, timeout=min(6, self.timeout)) as r:
                if r.status not in (200, 206):
                    return False
                head = r.read(1024)
                ctype = (r.headers.get("Content-Type") or "").lower()
            if b"ftyp" in head[:16] or head.lstrip().startswith(b"#EXTM3U"):
                return True
            return "video" in ctype or "mpegurl" in ctype or \
                "octet-stream" in ctype
        except Exception:
            return False

    def playerContent(self, flag, id, vipFlags):
        headers = {"User-Agent": UA, "Referer": self.base + "/"}
        raw = str(id or "").strip()
        if raw.startswith("http") and self.isVideoFormat(raw):
            return {"parse": 0, "url": raw, "header": headers}
        # 选集 id：token@linehex（现行）/ token/linehex（旧形态）/
        # 裸 token（自动线）
        token, want_key = raw, ""
        if "@" in raw:
            token, want_key = raw.rsplit("@", 1)
        elif "/" in raw:
            token, want_key = raw.rsplit("/", 1)
        token = token.strip()
        if not token:
            return {"parse": 0, "url": "", "header": headers}
        try:
            lines = self._resolve_lines(token)
        except Exception:
            lines = []
        if not lines:
            return {"parse": 0, "url": "", "header": headers}
        # 候选顺序：指定线 -> selected -> 官方线 -> 第三方直链
        def rank(line):
            if want_key and self._line_key(line) == want_key:
                return 0
            if flag and _clean(line.get("label")) == _clean(flag):
                return 0
            if line.get("selected"):
                return 1
            if str(line.get("url") or "").startswith("resolve://"):
                return 2
            return 3
        candidates = sorted(lines, key=rank)
        fallback = ""
        attempts = 0
        for line in candidates:
            if attempts >= 5:
                break
            url = self._resolve_line_url(line)
            if not url:
                continue
            if not fallback:
                fallback = url
            attempts += 1
            if not self.probe or self._probe_url(url):
                # .jpg/.image 后缀的 MP4 也 parse=0，壳子按内容播
                return {"parse": 0, "url": url, "header": headers}
        if fallback:
            return {"parse": 0, "url": fallback, "header": headers}
        # 最后兜底：任一已解析直链（哪怕后缀不像视频，如 .image MP4）
        for line in candidates:
            url = str(line.get("url") or "")
            if url.startswith("http"):
                return {"parse": 0, "url": url, "header": headers}
        return {"parse": 0, "url": "", "header": headers}

    def localProxy(self, param):
        return [404, "text/plain", "", None]

    def destroy(self):
        pass
