# -*- coding: utf-8 -*-
import json, time, urllib.request
try:
    from base.spider import Spider as _Base
except Exception:
    _Base = object
HOST = "https://setu-ai2-x7k3.web.zaka.live"
UA = "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 Chrome/130 Mobile Safari/537.36"
class Spider(_Base):
    def __init__(self):
        self._data = None; self._ts = 0
    def init(self, extend=""):
        return True
    def getName(self):
        return "色途AI无码2"
    def isVideoFormat(self, url):
        return ".m3u8" in str(url)
    def manualVideoCheck(self):
        return False
    def _load(self):
        if self._data is not None and time.time() - self._ts < 600:
            return self._data
        last = None
        for _ in range(4):
            try:
                try:
                    import requests
                    raw = requests.get(HOST + "/data.json", headers={"User-Agent": UA}, timeout=15).content
                except ImportError:
                    req = urllib.request.Request(HOST + "/data.json", headers={"User-Agent": UA, "Accept-Encoding": "identity"})
                    with urllib.request.urlopen(req, timeout=15) as r:
                        raw = r.read()
                self._data = json.loads(raw.decode("utf-8")).get("dramas") or []
                break
            except Exception as e:
                last = e
        else:
            raise last
        self._ts = time.time()
        return self._data
    def _card(self, d):
        return {"vod_id": str(d.get("id")), "vod_name": d.get("title") or "", "vod_pic": d.get("cover_abs") or (HOST + (d.get("cover") or "")), "vod_remarks": "%s集" % (d.get("ep_count") or len(d.get("episodes") or [])), "vod_content": d.get("desc") or ""}
    def homeContent(self, filter=False):
        data = self._load(); cats = []
        for d in data:
            c = d.get("category") or ""
            if c and c not in cats: cats.append(c)
        return {"class": [{"type_id": "全部", "type_name": "全部"}] + [{"type_id": c, "type_name": c} for c in cats], "list": [self._card(d) for d in data[:30]]}
    def homeVideoContent(self):
        return {"list": [self._card(d) for d in self._load()[:30]]}
    def categoryContent(self, tid, pg, filter=False, extend=None):
        data = self._load()
        items = data if tid in ("全部", "", None) else [d for d in data if d.get("category") == tid]
        pg = max(1, int(pg or 1)); size = 30
        return {"page": pg, "pagecount": max(1, (len(items) + size - 1) // size), "limit": size, "total": len(items), "list": [self._card(d) for d in items[(pg-1)*size:pg*size]]}
    def detailContent(self, ids):
        data = {str(d.get("id")): d for d in self._load()}; out = []
        for i in ids:
            d = data.get(str(i))
            if not d: continue
            eps = "#".join("第%s集$%s" % (e.get("index"), e.get("eid")) for e in (d.get("episodes") or []))
            v = self._card(d); v.update({"type_name": d.get("category") or "", "vod_play_from": "色途AI无码2", "vod_play_url": eps})
            out.append(v)
        return {"list": out}
    def searchContent(self, key, quick=False, pg=1):
        k = str(key or "").lower()
        items = [d for d in self._load() if k in (d.get("title") or "").lower() or k in (d.get("desc") or "").lower()]
        return {"list": [self._card(d) for d in items[:60]], "page": 1, "pagecount": 1, "limit": 60, "total": len(items)}
    def playerContent(self, flag, id, vipFlags=None):
        return {"parse": 0, "playUrl": "", "url": "%s/hls/%s/index.m3u8" % (HOST, id), "header": {"User-Agent": UA}, "format": "hls"}
    def localProxy(self, param):
        return [404, "text/plain", ""]
