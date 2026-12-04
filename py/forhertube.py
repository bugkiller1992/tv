# 注意：该站有 Cloudflare 防护，普通请求在本机实测被 403 挑战拦截；
# 本插件带完整浏览器请求头，真机上能否过盾取决于 APP 所在网络环境，未核实。
import re
import json
import base64
import requests
from requests.adapters import HTTPAdapter
from requests.packages.urllib3.util.retry import Retry
from urllib.parse import quote, unquote, urlparse, parse_qs

requests.packages.urllib3.disable_warnings()

from base.spider import Spider


class Spider(Spider):
    def getName(self):
        return "ForHerTube"

    def init(self, extend=""):
        super().init(extend)
        self.site_url = "https://www.forhertube.com"
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Linux; Android 13; 2211133C Build/TKQ1.220905.001) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.6099.230 Mobile Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": self.site_url + "/zh/",
            "Sec-CH-UA": '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
            "Sec-CH-UA-Mobile": "?1",
            "Sec-CH-UA-Platform": '"Android"',
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Upgrade-Insecure-Requests": "1",
        }
        self.sess = requests.Session()
        retry = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
        self.sess.mount("https://", HTTPAdapter(max_retries=retry))
        self.sess.mount("http://", HTTPAdapter(max_retries=retry))
        self.page_size = 120
        self.total = 999999
        # 固定三栏（href 已实测：热门是 /zh/popular，不是 /zh/top）
        self.fixed_classes = [
            {"type_id": "popular", "type_name": "热门视频"},
            {"type_id": "new", "type_name": "新视频"},
            {"type_id": "rating", "type_name": "顶级评分"},
        ]
        # 首页分类抓不到时（被盾拦截）的回退：均为实测出现过的分类 slug
        self.fallback_classes = [
            {"type_id": "c/chinese", "type_name": "中国"},
            {"type_id": "c/japanese", "type_name": "日本"},
            {"type_id": "c/massage", "type_name": "按摩"},
        ]

    def isVideoFormat(self, url):
        return bool(re.search(r"\.(m3u8|mp4|flv)(\?|$)", url or "", re.I))

    def manualVideoCheck(self):
        return False

    def destroy(self):
        try:
            self.sess.close()
        except Exception:
            pass

    def fetch(self, url, timeout=15):
        try:
            return self.sess.get(url, headers=self.headers, timeout=timeout, verify=False)
        except Exception:
            return None

    def _abs(self, url):
        if not url:
            return ""
        url = url.strip()
        if url.startswith("//"):
            return "https:" + url
        if url.startswith(("http://", "https://")):
            return url
        if url.startswith("/"):
            return self.site_url + url
        return self.site_url + "/" + url

    def _strip(self, text):
        if not text:
            return ""
        text = re.sub(r"<[^>]+>", " ", text)
        text = text.replace("&nbsp;", " ").replace("&amp;", "&")
        return re.sub(r"\s+", " ", text).strip()

    def _attr(self, tag, name):
        m = re.search(name + r'=["\']([^"\']+)["\']', tag or "")
        return m.group(1).strip() if m else ""

    def _is_cf_block(self, res):
        """被 Cloudflare 挑战拦截时返回 True（403 + 挑战页特征）"""
        if res is None:
            return True
        if res.status_code in (401, 403, 429, 503):
            t = res.text or ""
            if "Just a moment" in t or "challenges.cloudflare" in t or "cloudflare" in t.lower():
                return True
            return res.status_code != 503 and len(t) < 20000 and "forhertube" not in t.lower()
        return False

    def _page_html(self, url):
        res = self.fetch(url)
        if not res or not res.ok or self._is_cf_block(res):
            return ""
        return res.text or ""

    # ---------- 列表解析（分类/搜索/精选共用，结构实测一致） ----------
    def _parse_list(self, html):
        video_list = []
        if not html:
            return video_list
        # 每张卡片有两个同址 /out/ 链接（缩略图+标题），按 href 分组去重
        anchors = []
        for m in re.finditer(r'<a[^>]+href=["\'](/out/\?l=[^"\']+)["\'][^>]*>(.*?)</a>', html, re.S | re.I):
            anchors.append((m.start(), m.end(), m.group(1), m.group(2)))
        groups = []  # (href, [(start,end,block)], first_start)
        for start, end, href, block in anchors:
            if groups and groups[-1][0] == href:
                groups[-1][1].append((start, end, block))
                groups[-1][3] = end
            else:
                groups.append([href, [(start, end, block)], start, end])
        for i, (href, parts, gstart, gend) in enumerate(groups):
            title = ""
            pic = ""
            for _, _, block in parts:
                img = re.search(r"<img[^>]*>", block, re.S | re.I)
                if img:
                    tag = img.group(0)
                    pic = self._attr(tag, "src") or self._attr(tag, "data-src") or self._attr(tag, "data-original")
                    if not title:
                        title = self._attr(tag, "alt")
                if not title:
                    t = self._strip(block)
                    if t:
                        title = t
            # 时长：卡片窗口内最后一个时间形式（角标是「预览 / 总时长」两段式，取总时长）
            win_end = groups[i + 1][2] if i + 1 < len(groups) else min(len(html), gend + 1500)
            window = self._strip(html[gstart:win_end])
            times = re.findall(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", window)
            remarks = times[-1] if times else ""
            vod_id = json.dumps({"t": title, "p": self._abs(pic) if pic else "", "o": href},
                                ensure_ascii=False, separators=(",", ":"))
            video_list.append({
                "vod_id": vod_id,
                "vod_name": title,
                "vod_pic": self._abs(pic) if pic else "",
                "vod_remarks": remarks,
                "style": {"type": "rect", "ratio": 1.78},
            })
        return video_list

    def _pagecount(self, html, pg, got_items):
        max_pg = 0
        for m in re.finditer(r'href=["\'][^"\']*[?&]page=(\d+)', html or ""):
            max_pg = max(max_pg, int(m.group(1)))
        if max_pg:
            return max_pg
        return pg + 1 if got_items else pg

    def _classes_from_home(self, html):
        classes = list(self.fixed_classes)
        seen = set()
        for m in re.finditer(r'<a[^>]+href=["\']/zh/c/([a-zA-Z0-9\-]+)["\'][^>]*>(.*?)</a>', html or "", re.S | re.I):
            slug, block = m.group(1), m.group(2)
            if slug in seen:
                continue
            h3 = re.search(r"<h3[^>]*>(.*?)</h3>", block, re.S | re.I)
            name = self._strip(h3.group(1)) if h3 else self._strip(block)
            name = re.sub(r"\s*\d+(\.\d+)?[万億亿]?\s*$", "", name).strip()
            if not name:
                continue
            seen.add(slug)
            classes.append({"type_id": "c/" + slug, "type_name": name})
        if len(classes) == len(self.fixed_classes):
            classes += self.fallback_classes
        return classes

    # ---------- 五个接口 ----------
    def homeContent(self, filter):
        html = self._page_html(self.site_url + "/zh/")
        return {"class": self._classes_from_home(html)}

    def homeVideoContent(self):
        html = self._page_html(self.site_url + "/zh/popular")
        return {"list": self._parse_list(html)}

    def _list_url(self, tid, pg):
        return f"{self.site_url}/zh/{tid}?page={pg}"

    def categoryContent(self, tid, pg, filter, extend):
        pg = int(pg) if str(pg).isdigit() else 1
        html = self._page_html(self._list_url(str(tid), pg))
        video_list = self._parse_list(html)
        return {
            "list": video_list,
            "page": pg,
            "pagecount": self._pagecount(html, pg, bool(video_list)),
            "limit": self.page_size,
            "total": self.total,
        }

    def _decode_target(self, out_href):
        """解 /out/?l= 的目标地址：l 是 Base64，解码结果是「目标地址+JSON 元数据」
        直接拼接，必须在 { 处截断，否则会拼出畸形地址（GM 版实测踩过）。"""
        try:
            qs = parse_qs(urlparse(out_href).query)
            l = (qs.get("l") or [""])[0]
            if l:
                raw = base64.b64decode(l + "=" * (-len(l) % 4)).decode("utf-8", "ignore")
                m = re.search(r"https?://[^\s\"'\\{}]+", raw)
                if m:
                    return m.group(0)
        except Exception:
            pass
        return self._abs(out_href)

    def detailContent(self, ids):
        raw_id = str(ids[0]) if ids else ""
        info = {}
        try:
            info = json.loads(raw_id)
        except Exception:
            info = {"o": raw_id}
        target = self._decode_target(info.get("o", "")) if info.get("o") else ""
        host = urlparse(target).netloc if target else ""
        return {"list": [{
            "vod_id": raw_id,
            "vod_name": info.get("t", ""),
            "vod_pic": info.get("p", ""),
            "vod_remarks": "",
            "vod_content": f"聚合站条目，播放将跳转来源站：{target}" if target else "",
            "vod_play_from": "来源站",
            "vod_play_url": f"{info.get('t', '') or '正片'}${target}" if target else "",
        }]}

    def searchContent(self, key, quick, pg=1):
        pg = int(pg) if str(pg).isdigit() else 1
        # 实测搜索地址：/zh/search/a/<编码关键词>；命中分类的词站点会跳到分类页，结构相同
        url = f"{self.site_url}/zh/search/a/{quote(str(key), safe='')}?page={pg}"
        html = self._page_html(url)
        video_list = self._parse_list(html)
        return {
            "list": video_list,
            "page": pg,
            "pagecount": self._pagecount(html, pg, bool(video_list)),
            "limit": self.page_size,
            "total": self.total,
        }

    def playerContent(self, flag, id, vipFlags):
        play_url = str(id)
        if "$" in play_url:
            play_url = play_url.split("$", 1)[1]
        play_url = self._abs(play_url)
        if not play_url:
            return {"parse": 0, "url": "", "header": self.headers}
        if self.isVideoFormat(play_url):
            return {"parse": 0, "url": play_url, "header": self.headers}
        # 来源站页面交给 APP 解析/嗅探（本站无直链，这是聚合站的固有形态）
        return {"parse": 1, "url": play_url, "header": self.headers}
