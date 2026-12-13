# -*- coding: utf-8 -*-
# TG交流群 https://t.me/hshsjk9
# 作者: 海豚佬

import re, json, base64
try:
    import requests as _requests
except Exception:
    _requests = None
try:
    from urllib.parse import quote as _quote
except Exception:
    _quote = None


def _html_unescape(s):
    import html as _h
    return _h.unescape(s) if s else s


def _q(v):
    if _quote is None:
        return str(v)
    return _quote(str(v), safe="")


class Spider:
    CATS = [("1", "国产传媒"), ("2", "自拍偷拍"), ("3", "日韩无码"), ("4", "国产主播"),
            ("5", "日韩精品"), ("6", "欧美劲爆"), ("7", "成人动漫"), ("8", "巨乳尤物"),
            ("9", "中文字幕"), ("10", "人妻系列"), ("11", "制服诱惑"), ("12", "强奸乱伦"),
            ("13", "AV明星"), ("14", "颜射系列"), ("15", "熟女少妇"), ("16", "教师学生"),
            ("17", "颜值正义")]
    LIMIT = 32
    SEARCH_LIMIT = 36
    HOSTS = ["https://xhytv955.biz", "https://xiaohuangya824.xyz"]

    def __init__(self):
        self.site = self.HOSTS[0]
        self.name = "小黄鸭"
        self.header = {
            "User-Agent": "Mozilla/5.0 (Linux; Android 13; SM-S9080) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36",
            "Referer": self.site,
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        self.s = self.session = self.sess = _requests.Session() if _requests else None
        self._extend = {}
        self._home = None

    def getName(self):
        return self.name

    def getDependence(self):
        return []

    def manualVideoCheck(self):
        return False

    def isVideoFormat(self, url):
        if not url:
            return False
        u = str(url).lower()
        return u.endswith((".m3u8", ".mp4", ".flv", ".mkv", ".ts", ".avi")) or "m3u8" in u

    def destroy(self):
        pass

    def action(self, action):
        return {}

    def _u(self, u):
        if not u:
            return u
        u = u.strip()
        if u.startswith("//"):
            return "https:" + u
        if u.startswith("http"):
            return u
        if u.startswith("/"):
            m = re.match(r"(https?://[^/]+)", self.site)
            return (m.group(1) if m else self.site) + u
        return self.site.rstrip("/") + "/" + u.lstrip("/")

    def _get(self, url, referer=None):
        h = dict(self.header)
        if referer:
            h["Referer"] = referer
        urls = [url]
        for host in self.HOSTS:
            if url.startswith(host):
                urls = [h2 + url[len(host):] for h2 in self.HOSTS]
                break
        for u in urls:
            if self.s is not None:
                try:
                    r = self.s.get(u, headers=h, timeout=12, allow_redirects=True)
                    if r.status_code < 400:
                        return r.text
                except Exception:
                    pass
            try:
                import urllib.request
                req = urllib.request.Request(u, headers=h)
                with urllib.request.urlopen(req, timeout=12) as resp:
                    return resp.read().decode("utf-8", "ignore")
            except Exception:
                pass
        return ""

    def _cat_url(self, tid, pg):
        t = str(tid)
        if t.startswith("http"):
            if pg <= 1:
                return t
            return re.sub(r"\.html$", "/page/%d.html" % pg, t)
        m = re.search(r"(\d+)", t)
        cid = m.group(1) if m else t
        if pg <= 1:
            return "%s/index.php/vod/type/id/%s.html" % (self.site, cid)
        return "%s/index.php/vod/type/id/%s/page/%d.html" % (self.site, cid, pg)

    def _cards(self, html):
        out = []
        seen = set()
        pat = re.compile(
            r'<div class="vod-img">\s*<a href="(/index\.php/vod/play/id/\d+/sid/\d+/nid/\d+\.html)"[^>]*>\s*'
            r'<img[^>]+(?:data-original|src)="([^"]+)"[^>]*>.*?</a>\s*</div>\s*'
            r'<div class="vod-txt">\s*<a href="/index\.php/vod/play/id/\d+/sid/\d+/nid/\d+\.html"[^>]*>([^<]+)</a>',
            re.S)
        for m in pat.finditer(html or ""):
            href, pic, name = m.group(1), m.group(2), m.group(3)
            vid = self._u(href)
            if vid in seen:
                continue
            seen.add(vid)
            name = _html_unescape(name).strip()
            if not name:
                continue
            out.append({
                "vod_id": vid,
                "vod_name": name,
                "vod_pic": self._u(pic),
                "vod_remarks": "",
            })
        return out

    def _pagecount(self, html, pg, n, limit):
        m = re.search(r'共\s*(\d+)\s*条数据', html or "")
        if m:
            total = int(m.group(1))
            pc = (total + limit - 1) // limit
            return max(pc, pg), total
        if n >= limit:
            return pg + 1, (pg + 1) * limit
        return pg, pg * limit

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

    def homeContent(self, filter=None):
        if self._home is None:
            self._home = self._get(self.site)
        cats = [{"type_id": "%s/index.php/vod/type/id/%s.html" % (self.site, tid),
                 "type_name": name} for tid, name in self.CATS]
        return {"class": cats, "list": self._cards(self._home)}

    def homeVideoContent(self):
        if self._home is None:
            self._home = self._get(self.site)
        return {"list": self._cards(self._home)}

    def categoryContent(self, tid, pg=1, filter=None, extend=None):
        try:
            pg = int(pg)
        except Exception:
            pg = 1
        url = self._cat_url(tid, pg)
        html = self._get(url)
        if not html:
            return {"list": [], "page": pg, "pagecount": 1, "limit": self.LIMIT, "total": 0}
        lst = self._cards(html)
        pc, total = self._pagecount(html, pg, len(lst), self.LIMIT)
        return {"list": lst, "page": pg, "pagecount": pc, "limit": self.LIMIT, "total": total}

    def _play_page(self, vid):
        url = self._u(vid) if str(vid).startswith(("/", "http")) else \
            "%s/index.php/vod/play/id/%s/sid/1/nid/1.html" % (self.site, vid)
        return self._get(url, referer=self.site), url

    def _player(self, html):
        m = re.search(r'var player_aaaa\s*=\s*(\{.*?\})\s*;?\s*</script>', html or "", re.S)
        if not m:
            return {}
        try:
            return json.loads(m.group(1))
        except Exception:
            return {}

    def detailContent(self, ids):
        vid = ids
        if isinstance(ids, (list, tuple)):
            vid = ids[0] if ids else ""
        vid = str(vid).strip()
        html, url = self._play_page(vid)
        if not html:
            return {"list": []}
        p = self._player(html)
        vd = p.get("vod_data") or {}
        name = vd.get("vod_name") or ""
        pic = ""
        for c in self._cards(html):
            if c["vod_id"] == url:
                pic = c["vod_pic"]
                if not name:
                    name = c["vod_name"]
                break
        if not pic:
            m = re.search(r'<img[^>]+data-original="(https?://[^"]+)"', html)
            pic = m.group(1) if m else ""
        vod = {
            "vod_id": url,
            "vod_name": name or vid,
            "vod_pic": pic,
            "type_name": vd.get("vod_class") or "",
            "vod_actor": vd.get("vod_actor") or "",
            "vod_director": vd.get("vod_director") or "",
            "vod_content": name or "",
            "vod_play_from": self.name,
            "vod_play_url": "播放$" + url,
        }
        return {"list": [vod]}

    def searchContent(self, key, quick=False, pg="1"):
        try:
            pg = int(pg)
        except Exception:
            pg = 1
        kw = _q(key)
        if pg <= 1:
            url = "%s/index.php/vod/search/wd/%s.html" % (self.site, kw)
        else:
            url = "%s/index.php/vod/search/page/%d/wd/%s.html" % (self.site, pg, kw)
        html = self._get(url)
        if not html:
            return {"list": []}
        lst = self._cards(html)
        pc, total = self._pagecount(html, pg, len(lst), self.SEARCH_LIMIT)
        return {"list": lst, "page": pg, "pagecount": pc, "limit": self.SEARCH_LIMIT, "total": total}

    def playerContent(self, flag, ids, vipFlags=None):
        url = ids
        if isinstance(ids, (list, tuple)):
            url = ids[0] if ids else ""
        url = str(url or "").strip()
        if "$" in url:
            url = url.rsplit("$", 1)[1]
        if not url:
            return {"parse": 0, "url": "", "header": dict(self.header)}
        if not url.startswith("http"):
            if re.fullmatch(r"\d+", url):
                url = "%s/index.php/vod/play/id/%s/sid/1/nid/1.html" % (self.site, url)
            else:
                url = self._u(url)
        u = url.lower()
        if u.endswith((".m3u8", ".mp4", ".flv", ".mkv", ".ts", ".avi")) or "m3u8" in u:
            return {"parse": 0, "url": url, "header": dict(self.header)}
        html = self._get(url, referer=self.site)
        if not html:
            return {"parse": 0, "url": "", "header": dict(self.header)}
        found = ""
        p = self._player(html)
        if p.get("url"):
            found = str(p["url"]).replace("\\/", "/")
        if not found:
            m = re.search(r'(https?://[^\s"\'\\]+\.m3u8[^\s"\'\\]*)', html)
            if m:
                found = m.group(1)
        if not found:
            return {"parse": 0, "url": "", "header": dict(self.header)}
        found = found.strip()
        if found.startswith("//"):
            found = "https:" + found
        elif not found.startswith("http"):
            found = self._u(found)
        return {"parse": 0, "url": found, "header": dict(self.header)}

    def localProxy(self, param):
        u = param.get("url", "") if isinstance(param, dict) else ""
        if not u:
            return [403, "text/plain", b"", None]
        h = dict(self.header)
        if self.s is not None:
            try:
                r = self.s.get(u, headers=h, timeout=15)
                return [200, r.headers.get("Content-Type", "application/octet-stream"), r.content, None]
            except Exception:
                pass
        try:
            import urllib.request
            req = urllib.request.Request(u, headers=h)
            with urllib.request.urlopen(req, timeout=15) as resp:
                return [200, resp.headers.get("Content-Type", "application/octet-stream"), resp.read(), None]
        except Exception:
            return [403, "text/plain", b"", None]
