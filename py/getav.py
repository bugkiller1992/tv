# -*- coding: utf-8 -*-
"""别催了 TVBox · Python 爬虫：GetAV（getav.co/zh）

站点：Next.js（App Router + Turbopack）SSR，Cloudflare 前置但直连可达，
      页面正文数据在 RSC 流（self.__next_f.push）里，另有公开 JSON API。

- 首页/列表：/zh/latest?sort=uploadDate&page=N（40 条/页，共 1600+ 页）
             /zh/hot（24 条/页）、/zh/new-releases、/zh/uncensored、
             /zh/4k、/zh/subtitle?type=refined、/zh/censored?source=uc&sort=latest
             标签：/zh/genres/<id>?page=N（索引页 433 个，源内取热度前 48 个）
             注：sort=uploadDate 是「收录时间」排序，date 字段（发行日期）会忽新忽旧，不是 bug
- 列表数据：RSC 流里 `"movies":[...]`（含 id/title/localImg/subtitleLanguages/isCracked 等），
             紧随其后的 `"total"/"page"/"limit"/"totalPages"` 就是分页信息
- 详情/播放：公开 API `GET /api/movies/<番号>`（无需登录、无需 Cookie），
             返回 videoSources：raw_4k/raw_1080p/raw_720p/raw_480p（240p 已在源内过滤）、
             无码版 uc-u_1080p/uc-u_720p/...，url 就是 HLS 清单（.txt 后缀，
             Content-Type=application/vnd.apple.mpegurl，AES-128 + 分片伪装成 .woff2）
- 搜索：/zh/search?q=<词>&page=N（24 条/页，分页有效）
- 封面：static.worldstatic.com/images/cover/<名>.jpg 明文 JPEG，无需图床/解密

播放：清单、AES key、分片全在 static.worldstatic.com，实测均 200，不校验 Referer。
      清单地址带 t=/e= 签名，e 有效期为 2028 年，本源仍选择 playerContent 现场取，
      避免把长 URL 塞进 vod_play_url。

别催了壳导入：
  1. 本文件放到配置根目录 py/ 下
  2. 配置加：
     {"key":"getav","name":"GetAV","type":4,"api":"getav",
      "searchable":1,"quickSearch":0,"filterable":0}
"""

import html as _html
import json
import re
import ssl
import threading
import urllib.parse
import urllib.request

BASE = "https://getav.co"
STATIC = "https://static.worldstatic.com"
UA = ("Mozilla/5.0 (Linux; Android 10) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Mobile Safari/537.36")
HTML_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
JSON_ACCEPT = "application/json, text/plain, */*"
TIMEOUT = 30
PER_PAGE = 40

# 固定分类：tid -> (名称, URL 模板)
CATS = [
    ("latest", "最新"),
    ("hot", "热门"),
    ("new", "新作"),
    ("uc", "无码"),
    ("4k", "4K"),
    ("sub", "中文字幕"),
    ("cen", "有码"),
]

CAT_URL = {
    "latest": BASE + "/zh/latest?sort=uploadDate&page=%d",
    "hot": BASE + "/zh/hot?page=%d",
    "new": BASE + "/zh/new-releases?page=%d",
    "uc": BASE + "/zh/uncensored?page=%d",
    "4k": BASE + "/zh/4k?page=%d",
    "sub": BASE + "/zh/subtitle?type=refined&page=%d",
    "cen": BASE + "/zh/censored?source=uc&sort=latest&page=%d",
}

# 标签索引抓不到时的兜底（按热度前 20）
FALLBACK_GENRES = [
    ("148", "内射"), ("1", "巨乳"), ("35", "已婚妇女"), ("24", "出轨"),
    ("187", "熟女"), ("3", "多P"), ("18", "苗条"), ("229", "淫乱真实"),
    ("28", "口交"), ("16", "潮吹"), ("25", "剧情"), ("8", "乳交"),
    ("36", "女上位"), ("43", "荡妇"), ("59", "颜射"), ("21", "女教师"),
    ("239", "妹妹"), ("57", "制服"), ("71", "主观视角"), ("61", "母亲"),
]

GENRE_LIMIT = 48

try:
    _CTX = ssl.create_default_context()
    _CTX.check_hostname = False
    _CTX.verify_mode = ssl.CERT_NONE
except Exception:
    _CTX = None

_GENRE_CACHE = []
_TITLE_CACHE = {}


def _open(req, timeout=TIMEOUT):
    if _CTX is not None:
        return urllib.request.urlopen(req, timeout=timeout, context=_CTX)
    return urllib.request.urlopen(req, timeout=timeout)


def _http(url, retries=3, accept=HTML_ACCEPT, referer=BASE + "/zh"):
    last = None
    for _ in range(retries):
        try:
            headers = {"User-Agent": UA, "Accept": accept,
                       "Accept-Language": "zh-CN,zh;q=0.9"}
            if referer:
                headers["Referer"] = referer
            resp = _open(urllib.request.Request(url, headers=headers))
            return resp.read().decode("utf-8", errors="replace")
        except Exception as e:
            last = e
    if last is not None:
        raise last
    return ""


def _clean(s):
    s = _html.unescape(s or "")
    s = re.sub(r"<[^>]+>", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _static(url):
    """站点资源统一指向 static.worldstatic.com"""
    if not url:
        return ""
    if url.startswith("//"):
        return "https:" + url
    if url.startswith("http"):
        return url
    if url.startswith("/"):
        return STATIC + url
    return STATIC + "/" + url


# ---------------------------------------------------------------------------
# RSC 解析
# ---------------------------------------------------------------------------

_PUSH = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)', re.S)


def _rsc(page):
    """把 Next.js 流式 RSC 片段拼回一整串文本"""
    out = []
    for m in _PUSH.finditer(page):
        try:
            out.append(json.loads(m.group(1)))
        except Exception:
            pass
    return "".join(out)


def _list_page(url):
    """返回 (影片列表, 总页数)"""
    s = _rsc(_http(url))
    i = s.find('"movies":[')
    if i < 0:
        return [], 0
    j = s.find("[", i)
    try:
        arr, end = json.JSONDecoder().raw_decode(s[j:])
    except Exception:
        return [], 0
    tail = s[j + end:j + end + 400]
    m = re.search(r'"totalPages":\s*(\d+)', tail)
    pagecount = int(m.group(1)) if m else 0
    return (arr if isinstance(arr, list) else []), pagecount


def _api_movie(vid):
    url = "%s/api/movies/%s" % (BASE, urllib.parse.quote(str(vid)))
    txt = _http(url, accept=JSON_ACCEPT)
    if not txt:
        return {}
    try:
        j = json.loads(txt)
    except Exception:
        return {}
    if not j.get("success"):
        return {}
    return j.get("data") or {}


# ---------------------------------------------------------------------------
# 列表卡片
# ---------------------------------------------------------------------------

def _fmt_duration(sec):
    try:
        sec = int(sec or 0)
    except Exception:
        return ""
    if sec <= 0:
        return ""
    h, m = sec // 3600, (sec % 3600) // 60
    if h:
        return "%d小时%d分" % (h, m)
    return "%d分钟" % m


def _vod(item):
    mid = str(item.get("id") or "").strip()
    if not mid:
        return None
    title = _clean(item.get("title") or "") or mid
    if len(_TITLE_CACHE) > 800:
        _TITLE_CACHE.clear()
    _TITLE_CACHE[mid] = title
    pic = _static(item.get("localImg") or item.get("img") or "")

    flags = []
    langs = item.get("subtitleLanguages") or []
    if isinstance(langs, list) and ("zh" in langs or "zhtw" in langs or "zh-hk" in langs):
        flags.append("中字")
    if item.get("isCracked"):
        flags.append("无码")
    date = str(item.get("date") or "")[:10]
    dur = _fmt_duration(item.get("durationSeconds") or item.get("videoLength"))
    remarks = " ".join([date] + flags).strip()

    content = []
    if dur:
        content.append("时长：" + dur)
    if date:
        content.append("发行：" + date)
    views = item.get("views")
    if views:
        content.append("观看：%s" % views)

    return {
        "vod_id": mid,
        "vod_name": title,
        "vod_pic": pic,
        "vod_remarks": remarks,
        "vod_content": "\n".join(content),
    }


def _vods(items):
    out = []
    seen = set()
    for it in items:
        if not isinstance(it, dict):
            continue
        v = _vod(it)
        if v and v["vod_id"] not in seen:
            seen.add(v["vod_id"])
            out.append(v)
    return out


# ---------------------------------------------------------------------------
# 详情 / 播放
# ---------------------------------------------------------------------------

def _type_name(t):
    t = (t or "").strip()
    if not t:
        return "正片"
    try:
        if t.startswith("uc-u_"):
            return "无码" + t[len("uc-u_"):].upper()
        if t.startswith("raw_"):
            tail = t[len("raw_"):]
            return "4K" if tail.lower() == "4k" else tail.upper()
    except Exception:
        pass
    return t.upper()


_RES_RANK = {"4k": 200, "1080p": 4, "720p": 3, "480p": 2, "240p": 1}


def _rank(t):
    t = (t or "").lower()
    base = 100 if t.startswith("uc-u_") else 0
    return base + _RES_RANK.get(t.split("_")[-1], 0)


def _sources(data):
    out = []
    for v in (data.get("videoSources") or []):
        if not isinstance(v, dict):
            continue
        url = (v.get("url") or "").strip()
        if not url:
            continue
        t = (v.get("type") or "").strip()
        if t.lower().endswith("240p"):
            continue
        out.append((t, url))
    out.sort(key=lambda x: -_rank(x[0]))
    return out


def _page_meta(vid):
    """详情页 SSR 的 <title>/meta 是中文的（RSC 里是日文原名），补一层中文标题"""
    try:
        page = _http("%s/zh/videos/%s" % (BASE, urllib.parse.quote(str(vid))))
    except Exception:
        return {}
    out = {}
    m = re.search(r"(?s)<title>(.*?)</title>", page)
    if m:
        name = _clean(m.group(1))
        name = re.sub(r"\s*\|\s*GetAV\s*$", "", name).strip()
        name = re.sub(r"^\[[^\]]*\]\s*", "", name).strip()
        if name:
            out["title"] = name
    m = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]*)"', page)
    if m:
        out["description"] = _clean(m.group(1))
    m = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]*)"', page)
    if m:
        out["pic"] = _static(m.group(1))
    return out


def _detail(vid):
    data = _api_movie(vid)
    if not data:
        return None
    mid = str(data.get("id") or vid)
    try:
        meta = _page_meta(mid)
    except Exception:
        meta = {}
    name = _TITLE_CACHE.get(mid) or meta.get("title") or _clean(data.get("title") or "") or mid
    _TITLE_CACHE[mid] = name
    pic = _static(data.get("localImg") or data.get("img") or "") or meta.get("pic", "")

    lines = ["番号：" + mid]
    date = str(data.get("date") or "")[:10]
    if date:
        lines.append("发行：" + date)
    dur = _fmt_duration(data.get("durationSeconds") or data.get("videoLength"))
    if dur:
        lines.append("时长：" + dur)
    rating = data.get("rating")
    if rating:
        lines.append("评分：%s" % rating)
    stars = [s.get("name") for s in (data.get("stars") or []) if isinstance(s, dict) and s.get("name")]
    if stars:
        lines.append("出演：" + " / ".join(stars))
    genres = [g.get("name") for g in (data.get("genres") or []) if isinstance(g, dict) and g.get("name")]
    if genres:
        lines.append("类型：" + " / ".join(genres))
    studio = (data.get("publisher") or {}).get("name") if isinstance(data.get("publisher"), dict) else ""
    if studio:
        lines.append("片商：" + studio)
    desc = _clean(meta.get("description") or "") or _clean(data.get("description") or data.get("plot") or "")
    if desc:
        lines.append("")
        lines.append(desc)

    srcs = _sources(data)
    froms, urls = [], []
    for t, _ in srcs:
        froms.append(_type_name(t))
        urls.append("正片$%s|%s" % (mid, t))
    if not froms:
        preview = _static(data.get("previewVideoUrl") or "")
        if preview:
            froms.append("预告")
            urls.append("预告$" + preview)

    # 去重（同类型多源时保留优先级最高的一个）
    seen, f2, u2 = set(), [], []
    for f, u in zip(froms, urls):
        if f in seen:
            continue
        seen.add(f)
        f2.append(f)
        u2.append(u)

    return {
        "vod_id": vid,
        "vod_name": name,
        "vod_pic": pic,
        "vod_remarks": date,
        "vod_content": "\n".join(lines).strip(),
        "vod_play_from": "$$$".join(f2),
        "vod_play_url": "$$$".join(u2),
    }


def _resolve(pid):
    pid = (pid or "").strip()
    if not pid:
        return ""
    if pid.startswith("http"):
        return pid
    if "|" in pid:
        vid, want = pid.split("|", 1)
    else:
        vid, want = pid, ""
    vid, want = vid.strip(), want.strip()
    try:
        data = _api_movie(vid)
    except Exception:
        data = {}
    srcs = _sources(data)
    for t, u in srcs:
        if t == want:
            return u
    if srcs:
        return srcs[0][1]
    preview = _static(data.get("previewVideoUrl") or "")
    if preview:
        return preview
    return ""


# ---------------------------------------------------------------------------
# 分类
# ---------------------------------------------------------------------------

def _genres():
    """标签索引页按热度排序，取前 N 个"""
    global _GENRE_CACHE
    if _GENRE_CACHE:
        return _GENRE_CACHE
    out = []
    try:
        page = _http(BASE + "/zh/genres")
        seen = set()
        for m in re.finditer(r'href="/zh/genres/(\d+)"[^>]*>(.*?)</a>', page, re.S):
            gid = m.group(1)
            if gid in seen:
                continue
            inner = m.group(2)
            # 结构是 <span>名称</span><span>作品数</span>，只取第一段文字
            sm = re.search(r"<span[^>]*>(.*?)</span>", inner, re.S)
            name = _clean(sm.group(1) if sm else inner)
            name = re.sub(r"\s*[\d.]+\s*[万千]?$", "", name).strip()
            if not name:
                continue
            seen.add(gid)
            out.append((gid, name))
            if len(out) >= GENRE_LIMIT:
                break
    except Exception:
        out = []
    if not out:
        out = list(FALLBACK_GENRES)
    _GENRE_CACHE = out
    return out


def _classes():
    classes = [{"type_id": k, "type_name": n} for k, n in CATS]
    for gid, name in _genres():
        classes.append({"type_id": "g" + gid, "type_name": name})
    return classes


def _parallel(*fns):
    """首页要同时抓列表和标签索引，串行 5s 太久"""
    out = [None] * len(fns)

    def run(i, f):
        try:
            out[i] = f()
        except Exception:
            out[i] = None

    ts = [threading.Thread(target=run, args=(i, f)) for i, f in enumerate(fns)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(TIMEOUT + 10)
    return out


def _cat_url(tid, pg):
    if tid in CAT_URL:
        return CAT_URL[tid] % pg
    if tid.startswith("g") and tid[1:].isdigit():
        return BASE + "/zh/genres/%s?page=%d" % (tid[1:], pg)
    return CAT_URL["latest"] % pg


class Spider(object):

    def __init__(self):
        self.api = ""

    def init(self, *args, **kwargs):
        if args:
            self.api = args[0]

    def homeContent(self, *args, **kwargs):
        vlist = []
        res = _parallel(lambda: _list_page(CAT_URL["latest"] % 1), _genres)
        if isinstance(res[0], tuple) and res[0][0]:
            vlist = _vods(res[0][0])
        return {"class": _classes(), "filters": {}, "list": vlist}

    def homeVideoContent(self, *args, **kwargs):
        try:
            items, _ = _list_page(CAT_URL["latest"] % 1)
            return {"list": _vods(items)}
        except Exception:
            return {"list": []}

    def categoryContent(self, *args, **kwargs):
        tid = str(args[0] if args else kwargs.get("tid", "latest")).strip()
        try:
            pg = int(args[1] if len(args) > 1 else kwargs.get("pg", 1))
        except Exception:
            pg = 1
        if pg < 1:
            pg = 1
        vlist, pagecount = [], pg
        try:
            items, pagecount = _list_page(_cat_url(tid, pg))
            vlist = _vods(items)
        except Exception:
            pass
        if not pagecount:
            pagecount = pg if len(vlist) < PER_PAGE else pg + 1
        return {
            "page": pg,
            "pagecount": pagecount if pagecount >= pg else pg,
            "limit": len(vlist) or PER_PAGE,
            "total": pagecount * PER_PAGE if pagecount > 1 else len(vlist),
            "list": vlist,
        }

    def detailContent(self, *args, **kwargs):
        raw = args[0] if args else kwargs.get("ids", [])
        if isinstance(raw, (list, tuple)):
            raw = raw[0] if raw else ""
        vid = str(raw).strip()
        if not vid:
            return {"list": []}
        try:
            vod = _detail(vid)
        except Exception:
            vod = None
        if not vod:
            return {"list": []}
        return {"list": [vod]}

    def playerContent(self, *args, **kwargs):
        pid = str(args[1] if len(args) > 1 else kwargs.get("id", "")).strip()
        url = ""
        try:
            url = _resolve(pid)
        except Exception:
            url = ""
        return {"parse": 0, "playUrl": "", "url": url,
                "header": {"User-Agent": UA, "Referer": BASE + "/"},
                "flag": str(args[0]) if args else ""}

    def searchContent(self, *args, **kwargs):
        key = str(args[0] if args else kwargs.get("key", "")).strip()
        pg = 1
        # 壳实际按 searchContent(key, quick, pg) 调用，页码在 args[2]
        if len(args) >= 3:
            try:
                pg = int(args[2])
            except Exception:
                pg = 1
        elif len(args) == 2:
            try:
                pg = int(args[1])
            except Exception:
                pg = 1
        if pg < 1:
            pg = 1
        if not key:
            return {"page": pg, "pagecount": pg, "limit": 24, "total": 0, "list": []}
        url = "%s/zh/search?q=%s&page=%d" % (
            BASE, urllib.parse.quote(key.encode("utf-8")), pg)
        vlist, pagecount = [], 0
        try:
            items, pagecount = _list_page(url)
            vlist = _vods(items)
        except Exception:
            pass
        if not pagecount:
            pagecount = pg if len(vlist) < 24 else pg + 1
        return {
            "page": pg,
            "pagecount": pagecount if pagecount >= pg else pg,
            "limit": len(vlist) or 24,
            "total": pagecount * 24 if pagecount > 1 else len(vlist),
            "list": vlist,
        }

    def searchContentPage(self, *args, **kwargs):
        return self.searchContent(*args, **kwargs)
