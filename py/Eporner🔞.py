# -*- coding: utf-8 -*-
# TG交流群 https://t.me/hshsjk9
# 作者: 海豚佬

import re, json, base64, time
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
    CATS = [("japanese", "日本"), ("anal", "肛交"), ("pov-porn", "第一视角"), ("indian", "印度"),
            ("milf", "熟女"), ("hentai", "动漫"), ("bbw", "丰满"), ("pinay", "菲律宾"),
            ("amateur", "素人"), ("asian", "亚洲"), ("asmr", "助眠"), ("bdsm", "调教"),
            ("big-ass", "巨臀"), ("big-dick", "巨根"), ("big-tits", "巨乳"), ("cosplay", "角色扮演"),
            ("creampie", "内射"), ("cuckold", "绿帽"), ("ebony", "黑人"), ("footjob", "足交"),
            ("group-sex", "群交"), ("hardcore", "硬核"), ("homemade", "自拍"), ("indonesia", "印尼"),
            ("interracial", "跨种族"), ("latina", "拉丁"), ("massage", "按摩"), ("mature", "成熟"),
            ("orgy", "群交派对"), ("redhead", "红发"), ("stepmom", "继母"), ("stepsister", "继妹"),
            ("teens", "少女"), ("threesome", "3P"), ("vintage", "经典"), ("gay", "男同"),
            ("lesbians", "女同"), ("shemale", "变性人"), ("solo", "单人秀"), ("4k-porn", "4K"),
            ("60fps", "60帧"), ("vr-porn", "VR")]
    LIMIT = 59
    SEARCH_LIMIT = 30
    QUALITIES = ["720", "480", "360", "240"]

    def __init__(self):
        self.site = "https://www.eporner.com"
        self.name = "Eporner"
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

    def _plant_cookies(self):
        if self.s is not None:
            try:
                self.s.get(self.site, headers=dict(self.header), timeout=12)
            except Exception:
                pass

    def _get(self, url, referer=None):
        h = dict(self.header)
        if referer:
            h["Referer"] = referer
        for _round in range(4):
            if self.s is not None:
                try:
                    r = self.s.get(url, headers=h, timeout=12, allow_redirects=True)
                    if r.status_code < 400 and len(r.text) > 100:
                        if "Verify your age" not in r.text:
                            return r.text
                        self._plant_cookies()
                        try:
                            r2 = self.s.get(url, headers=h, timeout=12, allow_redirects=True)
                            if r2.status_code < 400 and len(r2.text) > 100 and "Verify your age" not in r2.text:
                                return r2.text
                        except Exception:
                            pass
                except Exception:
                    pass
            try:
                import urllib.request
                hh = dict(h)
                if self.s is not None:
                    ck = "; ".join("%s=%s" % (c.name, c.value) for c in self.s.cookies)
                    if ck:
                        hh["Cookie"] = ck
                req = urllib.request.Request(url, headers=hh)
                with urllib.request.urlopen(req, timeout=12) as resp:
                    txt = resp.read().decode("utf-8", "ignore")
                    if len(txt) > 100 and "Verify your age" not in txt:
                        return txt
            except Exception:
                pass
            time.sleep(min(2 ** _round, 4))
        return ""

    def _cat_base(self, slug):
        if slug == "solo":
            return "%s/solo/SORT-most-recent/" % self.site
        return "%s/cat/%s/SORT-most-recent/" % (self.site, slug)

    def _cat_url(self, tid, pg):
        t = str(tid)
        if t.startswith("http"):
            if pg <= 1:
                return t
            return t.rstrip("/") + "/%d/" % pg
        slug = t
        m = re.search(r"/cat/([^/]+)/", t)
        if m:
            slug = m.group(1)
        elif t.startswith("/solo"):
            slug = "solo"
        elif "/" in t:
            slug = t.strip("/").split("/")[-1]
        base = self._cat_base(slug)
        if pg <= 1:
            return base
        return base + "%d/" % pg

    def _cards(self, html):
        out = []
        seen = set()
        if not html:
            return out
        i = html.find('id="vidresults"')
        seg = html[i:] if i >= 0 else html
        j = seg.find('class="numlist2"')
        if j > 0:
            seg = seg[:j]
        parts = re.split(r'<div class="mb(?: hdy)?" data-id="(\d+)"', seg)
        for k in range(1, len(parts) - 1, 2):
            body = parts[k + 1]
            hm = re.search(r'<a href="((?:/video-[A-Za-z0-9]+|/hd-porn/[A-Za-z0-9]+)/[^"]+/)"', body)
            if not hm:
                continue
            vid = self._u(re.sub(r"^/hd-porn/", "/video-", hm.group(1)))
            if vid in seen:
                continue
            seen.add(vid)
            tm = re.search(r'<p class="mbtit"><a href="[^"]+">([^<]+)</a></p>', body)
            name = _html_unescape(tm.group(1)).strip() if tm else ""
            if not name:
                am = re.search(r'alt="([^"]+)"', body)
                name = _html_unescape(am.group(1)).strip() if am else ""
            if not name:
                continue
            pic = ""
            im = re.search(r'<img[^>]+data-src="(https?://[^"]+)"', body)
            if im:
                pic = im.group(1)
            else:
                im = re.search(r'<img[^>]+src="(https?://[^"]+)"', body)
                if im and "data:image/gif" not in im.group(1):
                    pic = im.group(1)
            dm = re.search(r'<span class="mbtim"[^>]*>([^<]+)</span>', body)
            qm = re.search(r'<div class="mvhdico"[^>]*><span>([^<]+)</span>', body)
            rem = []
            if dm:
                rem.append(dm.group(1).strip())
            if qm:
                rem.append(qm.group(1).strip())
            out.append({
                "vod_id": vid,
                "vod_name": name,
                "vod_pic": self._u(pic),
                "vod_remarks": " · ".join(rem),
            })
        return out

    def _pagecount(self, n, pg, limit):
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
        cats = [{"type_id": self._cat_base(slug),
                 "type_name": name} for slug, name in self.CATS]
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
        pc, total = self._pagecount(len(lst), pg, self.LIMIT)
        return {"list": lst, "page": pg, "pagecount": pc, "limit": self.LIMIT, "total": total}

    def _dload_links(self, html):
        links = {}
        for m in re.finditer(r'href="(/dload/([A-Za-z0-9]+)/(\d+)/(\d+)-(\d+)p\.mp4)"', html or ""):
            q = m.group(5)
            if q not in links:
                links[q] = self._u(m.group(1))
        return links

    def _play_lines(self, html):
        links = self._dload_links(html)
        eps = []
        for q in self.QUALITIES:
            if q in links:
                eps.append("%sp$%s" % (q, links[q]))
        return eps

    def detailContent(self, ids):
        vid = ids
        if isinstance(ids, (list, tuple)):
            vid = ids[0] if ids else ""
        vid = str(vid).strip()
        if not vid.startswith("http"):
            vid = self._u(vid) if vid.startswith("/") else "%s/video-%s/" % (self.site, vid)
        html = self._get(vid, referer=self.site)
        if not html:
            return {"list": []}
        title = ""
        tm = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)
        if tm:
            title = _html_unescape(re.sub(r"<[^>]+>", "", tm.group(1))).strip()
            title = re.sub(r"\s*(1080p|720p|480p|360p|240p)\s*$", "", title)
            title = re.sub(r"\s*\d+\s*min\s*$", "", title)
        if not title:
            tm = re.search(r"<title>([^<]+) - EPORNER</title>", html)
            title = _html_unescape(tm.group(1)).strip() if tm else vid
        pic = ""
        pm = re.search(r"EP\.video\.player\.poster = '([^']+)'", html)
        if pm:
            pic = pm.group(1)
        if not pic:
            im = re.search(r'property="og:image" content="([^"]+)"', html)
            pic = im.group(1) if im else ""
        dm = re.search(r'<meta name="description" content="([^"]+)"', html)
        desc = _html_unescape(dm.group(1)).strip() if dm else ""
        cm = re.findall(r'<li class="vit-category"><a href="/cat/[^"]+/">([^<]+)</a></li>', html)
        eps = self._play_lines(html)
        froms = [e.split("$", 1)[0] for e in eps]
        vod = {
            "vod_id": vid,
            "vod_name": title or vid,
            "vod_pic": self._u(pic),
            "type_name": " / ".join(cm) if cm else "",
            "vod_content": desc,
            "vod_play_from": "$$$".join(froms) if froms else self.name,
            "vod_play_url": "$$$".join(eps),
        }
        return {"list": [vod]}

    def _api_search(self, key, pg):
        kw = _q(str(key).strip())
        url = ("https://www.eporner.com/api/v2/video/search/?query=%s&per_page=%d"
               "&page=%d&thumbsize=medium&order=latest&gay=0&lq=0" % (kw, self.SEARCH_LIMIT, pg))
        txt = self._get(url, referer=self.site)
        if not txt:
            return None
        try:
            data = json.loads(txt)
        except Exception:
            return None
        videos = data.get("videos") or []
        if not videos and not data.get("total_count"):
            return None
        out = []
        seen = set()
        for v in videos:
            u = v.get("url") or ""
            if not u or u in seen:
                continue
            seen.add(u)
            name = _html_unescape(str(v.get("title") or "")).strip()
            if not name:
                continue
            pic = ""
            dt = v.get("default_thumb") or {}
            if isinstance(dt, dict):
                pic = dt.get("src") or ""
            rem = []
            if v.get("length_min"):
                rem.append(str(v["length_min"]))
            if v.get("rate"):
                rem.append(str(v["rate"]))
            out.append({
                "vod_id": u,
                "vod_name": name,
                "vod_pic": self._u(pic),
                "vod_remarks": " · ".join(rem),
            })
        pc = data.get("total_pages") or pg
        try:
            pc = int(pc)
        except Exception:
            pc = pg
        total = data.get("total_count") or len(out)
        try:
            total = int(total)
        except Exception:
            total = len(out)
        return {"list": out, "page": pg, "pagecount": max(pc, pg), "limit": self.SEARCH_LIMIT, "total": total}

    def searchContent(self, key, quick=False, pg="1"):
        try:
            pg = int(pg)
        except Exception:
            pg = 1
        api = self._api_search(key, pg)
        if api is not None:
            return api
        kw = _q(str(key).strip().replace(" ", "-"))
        if pg <= 1:
            url = "%s/tag/%s/" % (self.site, kw)
        else:
            url = "%s/tag/%s/%d/" % (self.site, kw, pg)
        html = self._get(url)
        if not html:
            return {"list": []}
        lst = self._cards(html)
        pc, total = self._pagecount(len(lst), pg, self.LIMIT)
        return {"list": lst, "page": pg, "pagecount": pc, "limit": self.LIMIT, "total": total}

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
            if re.fullmatch(r"[A-Za-z0-9]+", url):
                url = "%s/video-%s/" % (self.site, url)
            else:
                url = self._u(url)
        u = url.lower()
        if u.endswith((".mp4", ".m3u8", ".flv", ".mkv", ".ts", ".avi")) or "m3u8" in u:
            return {"parse": 0, "url": url, "header": dict(self.header)}
        html = self._get(url, referer=self.site)
        if not html:
            return {"parse": 0, "url": "", "header": dict(self.header)}
        links = self._dload_links(html)
        want = "720"
        if flag:
            m = re.search(r"(\d+)", str(flag))
            if m and m.group(1) in links:
                want = m.group(1)
        found = links.get(want) or links.get("720") or links.get("480") or links.get("360") or links.get("240") or ""
        if not found:
            return {"parse": 0, "url": "", "header": dict(self.header)}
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
