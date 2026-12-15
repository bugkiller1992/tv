# -*- coding: utf-8 -*-
# TG交流群 https://t.me/hshsjk9
# 作者: 海豚佬

"""奇迹人生 TVBox/影视仓 Spider。

入口 https://qjrs4.xyz/，实测（2026-12-16）：
- 老版 MacCMS（?m= 形态）：一级 24 类 id 16-39（导航实测，
  见 CATEGORIES），无二级筛选（分类页只有「全部」）。
- 列表 /?m=vod-type-id-{tid}.html、第 n 页
  /?m=vod-type-id-{tid}-pg-{n}.html，每页 16 条，总页数取
  分页栏同分类最大页码。卡片 a.video-pic 的 data-original
  为封面、href 为详情，h5 标题，备注为日期。
- 详情 /?m=vod-detail-id-{id}.html：封面 img、类别/状态/
  日期/分辨率、介绍；播放按钮只有电脑版/手机版（同一地址）。
- 播放页 /?m=vod-play-id-{id}-src-1-num-1.html 内嵌
  mac_from（线路名，$$$ 分隔多线）与
  mac_url=unescape('集名$地址$$$集名$地址')，JS unescape
  形态（%uXXXX + %XX），解开即各线 m3u8 直链。
- 各分类播放源不同（逐类首条实测）：大奶子 dnzm3u8
  （voddadaizi7.com:52866，播放列表/分片 200/206，偶慢）、
  155m3u8（2612.v155p.com，全通）、黄色 hsckm3u8
  （hsm3.hwzcfz.com，全通）、杏吧 s8m3u8（picc.sex8sex855
  通，个别旧片 2607.xbv2026/pic6.sex8sex866 404）。
  日韩精品/精品探花等为双线，详情把实测更稳的线排前面、
  杏吧排后面保留，另加嗅探线兜底。
- 封面主机随源分化（imgdanaizi14-sss.com:61129、
  155p261111.com、img.omutf.com、杏吧系），逐簇实测均
  200 image/jpeg；大奶子封面偶慢。
- 搜索 /?m=vod-search-pg-{pg}-wd-{kw}.html，每页 16 条，
  分页栏给总页数。
- extend 可传 {"host": "https://新域名"} 覆盖入口域名；
  vod_id 只存相对路径，换域名不失效。
"""
import html as _html
import json
import re
import time
from urllib.parse import quote, unquote

try:
    import requests as _requests
except Exception:
    _requests = None


class Spider:
    NAME = "奇迹人生"
    HOST = "https://qjrs4.xyz"
    PAGE_SIZE = 16

    CATEGORIES = [
        {"type_id": "16", "type_name": "国产精品"},
        {"type_id": "17", "type_name": "日韩精品"},
        {"type_id": "18", "type_name": "自拍偷拍"},
        {"type_id": "19", "type_name": "日韩无码"},
        {"type_id": "20", "type_name": "欧美精品"},
        {"type_id": "21", "type_name": "动漫精品"},
        {"type_id": "22", "type_name": "中文字幕"},
        {"type_id": "23", "type_name": "人妻系列"},
        {"type_id": "24", "type_name": "伦理影片"},
        {"type_id": "25", "type_name": "制服诱惑"},
        {"type_id": "26", "type_name": "强奸乱伦"},
        {"type_id": "27", "type_name": "巨乳系列"},
        {"type_id": "28", "type_name": "SM重味"},
        {"type_id": "29", "type_name": "明星换脸"},
        {"type_id": "30", "type_name": "颜射系列"},
        {"type_id": "31", "type_name": "口交视频"},
        {"type_id": "32", "type_name": "自慰系列"},
        {"type_id": "33", "type_name": "黑料网曝"},
        {"type_id": "34", "type_name": "精品探花"},
        {"type_id": "35", "type_name": "精品网红"},
        {"type_id": "36", "type_name": "颜值正义"},
        {"type_id": "37", "type_name": "熟女少妇"},
        {"type_id": "38", "type_name": "国产传媒"},
        {"type_id": "39", "type_name": "教师学生"},
    ]

    # 线路名（playerconfig.js 实测 show 名）与排序优先级：
    # 实测更稳的源排前面，杏吧旧片偶有 404 排后面保留
    LINE_NAMES = {
        "dnzm3u8": "大奶子",
        "155m3u8": "155",
        "hsckm3u8": "黄色",
        "s8m3u8": "杏吧",
        "xxbm3u8": "香蕉",
        "Xm3u8": "幸资源",
        "dplayer": "DPlayer",
    }
    LINE_ORDER = {"155m3u8": 0, "dnzm3u8": 1, "hsckm3u8": 2,
                  "xxbm3u8": 3, "Xm3u8": 4, "s8m3u8": 5}

    def __init__(self):
        self.site = self.HOST
        self.name = self.NAME
        self.header = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
            "Referer": self.site + "/",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        self.s = self.session = self.sess = (
            _requests.Session() if _requests else None
        )
        self._extend = {}

    # ---------- 壳契约 ----------
    def getDependence(self):
        return []

    def manualVideoCheck(self):
        return False

    def isVideoFormat(self, url):
        if not url:
            return False
        return bool(re.search(r"\.(m3u8|mp4|flv|mkv)(\?|$)",
                              str(url), re.I))

    def init(self, extend=""):
        self._extend = {}
        if isinstance(extend, dict):
            self._extend = extend
        elif isinstance(extend, str) and extend.strip():
            try:
                e = json.loads(extend)
                if isinstance(e, dict):
                    self._extend = e
            except Exception:
                pass
        host = str(self._extend.get("host") or "").strip().rstrip("/")
        if host.startswith("http"):
            self.site = host
            self.header["Referer"] = self.site + "/"
        return self

    def action(self, action):
        return ""

    def destroy(self):
        return None

    # ---------- 抓取 ----------
    def _raw_get(self, url):
        for attempt in range(3):
            try:
                if self.s is not None:
                    r = self.s.get(url, headers=self.header, timeout=20)
                    if r.status_code < 400:
                        r.encoding = "utf-8"
                        return r.text
                else:
                    import urllib.request as _u
                    req = _u.Request(url, headers=self.header)
                    with _u.urlopen(req, timeout=20) as resp:
                        return resp.read().decode("utf-8", "ignore")
            except Exception:
                pass
            if attempt < 2:
                time.sleep(0.6)
        return ""

    def _get(self, path):
        path = str(path or "").strip()
        if path.startswith("http"):
            m = re.match(r"https?://[^/]+(/.*)$", path)
            path = m.group(1) if m else "/"
        if not path.startswith("/"):
            path = "/" + path
        return self._raw_get(self.site + path)

    @staticmethod
    def _clean(text):
        return re.sub(
            r"\s+", " ",
            _html.unescape(re.sub(r"<[^>]+>", " ", text or "")),
        ).replace("\xa0", " ").strip()

    # ---------- 列表解析 ----------
    def _items(self, html_text):
        items = []
        seen = set()
        for chunk in re.split(r'class="video-pic[\s"]', html_text or "")[1:]:
            m = re.search(r'href=["\'](/\?m=vod-detail-id-\d+\.html)["\']',
                          chunk)
            if not m or m.group(1) in seen:
                continue
            pic_m = re.search(r'data-original=["\']([^"\']+)["\']', chunk)
            pic = _html.unescape(pic_m.group(1)) if pic_m else ""
            if pic.startswith("//"):
                pic = "https:" + pic
            elif pic.startswith("/"):
                pic = self.site + pic
            title_m = re.search(
                r'<h5[^>]*>\s*<a[^>]+title=["\']([^"\']+)["\']', chunk, re.I)
            if not title_m:
                title_m = re.search(r'title=["\']([^"\']+)["\']', chunk)
            title = self._clean(title_m.group(1)) if title_m else ""
            if not title:
                continue
            date_m = re.search(
                r'font-size:12px;?["\']>\s*(\d{2}-\d{2})', chunk)
            seen.add(m.group(1))
            items.append({
                "vod_id": m.group(1),
                "vod_name": title,
                "vod_pic": pic,
                "vod_remarks": date_m.group(1) if date_m else "",
            })
        return items

    @staticmethod
    def _pagecount(html_text, pattern, pg, count, page_size=16):
        pagecount = pg
        for n in re.findall(pattern, html_text or ""):
            n = int(n)
            if pg < n < 100000:
                pagecount = max(pagecount, n)
        if pagecount == pg and count >= page_size:
            pagecount = pg + 1
        return pagecount

    # ---------- 首页 / 分类 ----------
    def homeContent(self, filter=False):
        return {"class": list(self.CATEGORIES), "filters": {}}

    def homeVideoContent(self):
        return {"list": self._items(self._get("/"))}

    def categoryContent(self, tid, pg, filter=False, extend=None):
        try:
            pg = max(1, int(pg))
        except Exception:
            pg = 1
        tid = str(tid)
        if pg == 1:
            path = "/?m=vod-type-id-%s.html" % tid
        else:
            path = "/?m=vod-type-id-%s-pg-%d.html" % (tid, pg)
        html_text = self._get(path)
        vod_list = self._items(html_text)
        pagecount = self._pagecount(
            html_text, r"vod-type-id-%s-pg-(\d+)" % re.escape(tid),
            pg, len(vod_list), self.PAGE_SIZE)
        return {
            "list": vod_list,
            "page": pg,
            "pagecount": pagecount,
            "limit": max(self.PAGE_SIZE, len(vod_list)),
            "total": pagecount * self.PAGE_SIZE,
        }

    # ---------- 播放线路解析 ----------
    @staticmethod
    def _js_unescape(text):
        text = re.sub(r"%u([0-9a-fA-F]{4})",
                      lambda m: chr(int(m.group(1), 16)), text or "")
        return unquote(text)

    def _lines(self, play_html):
        """返回 [(线路名, [(集名, 地址), ...]), ...]，稳的源在前。"""
        m = re.search(r"mac_from='([^']*)'.*?mac_url=unescape\('([^']*)'\)",
                      play_html or "", re.S)
        if not m:
            m2 = re.search(r"mac_url=unescape\('([^']*)'\)", play_html or "")
            if not m2:
                return []
            froms, raw = [""], m2.group(1)
        else:
            froms, raw = m.group(1).split("$$$"), m.group(2)
        groups = self._js_unescape(raw).split("$$$")
        lines = []
        for i, group in enumerate(groups):
            eps = []
            for ep in group.split("#"):
                if "$" in ep:
                    ep_name, ep_url = ep.split("$", 1)
                else:
                    ep_name, ep_url = "播放", ep
                ep_url = ep_url.strip()
                if ep_url.startswith("http"):
                    eps.append((ep_name.strip() or "播放", ep_url))
            if not eps:
                continue
            code = froms[i] if i < len(froms) else ""
            name = self.LINE_NAMES.get(code) or code or ("线路%d" % (i + 1))
            lines.append((self.LINE_ORDER.get(code, 9), i, name, eps))
        lines.sort(key=lambda x: (x[0], x[1]))
        return [(name, eps) for _, _, name, eps in lines]

    # ---------- 详情 ----------
    def detailContent(self, ids):
        url = ids[0] if isinstance(ids, (list, tuple)) and ids else ids
        path = str(url or "").strip()
        id_m = re.search(r"vod-detail-id-(\d+)", path)
        vid = id_m.group(1) if id_m else ""
        html_text = self._get(path) if path else ""

        title_m = re.search(
            r"vod-detail-id-%s\.html'>([^<]+)</a></h3>" % vid,
            html_text or "")
        title = self._clean(title_m.group(1)) if title_m else ""
        if not title:
            t_m = re.search(r"<title>([^<]+)</title>", html_text or "")
            title = self._clean(t_m.group(1)) if t_m else ""
            title = title.split(" - ")[0].strip()

        pic_m = re.search(
            r'<div class="col-md-9">\s*<img src=["\']([^"\']+)["\']',
            html_text or "")
        pic = _html.unescape(pic_m.group(1)) if pic_m else ""
        if pic.startswith("//"):
            pic = "https:" + pic
        elif pic.startswith("/"):
            pic = self.site + pic

        meta = {}
        for mm in re.finditer(
                r'<p><span class="header">([^<]+)</span>([\s\S]*?)</p>',
                html_text or ""):
            meta[mm.group(1).strip().rstrip("：:")] = self._clean(mm.group(2))
        intro_m = re.search(r'<p class="intro">([\s\S]*?)</p>',
                            html_text or "")
        intro = self._clean(intro_m.group(1)) if intro_m else ""
        intro = re.sub(r"^介绍：", "", intro)

        play_path = "/?m=vod-play-id-%s-src-1-num-1.html" % vid
        lines = self._lines(self._get(play_path)) if vid else []
        play_from, play_url = [], []
        for li, (line_name, eps) in enumerate(lines):
            play_from.append(line_name)
            play_url.append("#".join(
                "%s$%s|%d|%d" % (ep_name, vid, li, ei)
                for ei, (ep_name, _) in enumerate(eps)))
        play_from.append("嗅探")
        play_url.append("播放$%s|sniff|0" % vid)

        return {
            "list": [{
                "vod_id": "/?m=vod-detail-id-%s.html" % vid,
                "vod_name": title,
                "vod_pic": pic,
                "vod_remarks": meta.get("日期", ""),
                "vod_year": "",
                "type_name": meta.get("类别", ""),
                "vod_content": intro or (
                    "分辨率：" + meta.get("分辨率", "")
                    if meta.get("分辨率") else ""),
                "vod_play_from": "$$$".join(play_from),
                "vod_play_url": "$$$".join(play_url),
            }]
        }

    # ---------- 搜索 ----------
    def searchContent(self, key, quick=False, pg="1"):
        try:
            pg = max(1, int(pg))
        except Exception:
            pg = 1
        path = "/?m=vod-search-pg-%d-wd-%s.html" % (
            pg, quote(str(key or "")))
        html_text = self._get(path)
        vod_list = self._items(html_text)
        pagecount = self._pagecount(
            html_text, r"vod-search-pg-(\d+)", pg, len(vod_list),
            self.PAGE_SIZE)
        return {
            "list": vod_list,
            "page": pg,
            "pagecount": pagecount,
            "limit": max(self.PAGE_SIZE, len(vod_list)),
            "total": pagecount * self.PAGE_SIZE,
        }

    # ---------- 播放 ----------
    def playerContent(self, flag, ids, vipFlags=None):
        url = ids[0] if isinstance(ids, (list, tuple)) and ids else ids
        raw = str(url or "").strip()
        header = {
            "User-Agent": self.header["User-Agent"],
            "Referer": self.site + "/",
        }
        if self.isVideoFormat(raw) and raw.startswith("http"):
            return {"parse": 0, "url": raw, "header": header}
        parts = raw.split("|")
        vid = parts[0] if parts else ""
        play_path = "/?m=vod-play-id-%s-src-1-num-1.html" % vid
        if str(flag or "").strip() == "嗅探" or (
                len(parts) > 1 and parts[1] == "sniff"):
            return {"parse": 1, "url": self.site + play_path,
                    "header": header}
        lines = self._lines(self._get(play_path)) if vid else []
        # 先按集 id 里的线路下标取，取不到再按 flag 线路名匹配
        try:
            li, ei = int(parts[1]), int(parts[2])
            stream = lines[li][1][ei][1]
            return {"parse": 0, "url": stream, "header": header}
        except Exception:
            pass
        for line_name, eps in lines:
            if line_name == str(flag or "").strip() and eps:
                return {"parse": 0, "url": eps[0][1], "header": header}
        if lines and lines[0][1]:
            return {"parse": 0, "url": lines[0][1][0][1],
                    "header": header}
        return {"parse": 1, "url": self.site + play_path,
                "header": header}

    def localProxy(self, param):
        return [404, "text/plain", b"not found"]
