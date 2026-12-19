try:
    from base.spider import BaseSpider
except Exception:
    try:
        from base import BaseSpider
    except Exception:
        class BaseSpider:
            pass


import base64
import gzip
import html as _html
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

try:
    import requests
    _HAS_REQ = True
except Exception:
    _HAS_REQ = False


UA = 'Mozilla/5.0 (Linux; Android 14; Mobile) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36'
HOSTS = ['https://yesheai.com', 'https://yeshe.tv', 'https://www.yesheai.com', 'https://www.yeshe.tv']
PUBLISH = 'https://superyemi.github.io'
FALLBACK_CLASSES = [
    ('6', '短剧'), ('1', '成人短剧'), ('7', '动漫'), ('21', '电影'),
    ('20', '网剧'), ('12', '综艺'),
]
LINE = '🦋蝴蝶夜社专线'


def _ctx():
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _clean(s):
    if not s:
        return ''
    s = re.sub(r'<[^>]+>', ' ', str(s))
    return re.sub(r'\s+', ' ', _html.unescape(s)).strip()


def _b64_text(s):
    try:
        raw = base64.b64decode(s + '=' * (-len(s) % 4))
        return raw.decode('utf-8', 'ignore')
    except Exception:
        return ''


def _decode_page(text):
    if not text:
        return ''
    stripped = text.strip()
    if stripped.startswith('"'):
        try:
            obj = json.loads(stripped)
            if isinstance(obj, str) and obj:
                text = obj
        except Exception:
            pass
    if '/detail/' in text or 'player_aaaa' in text:
        return text
    best = text
    for blob in re.findall(r'[A-Za-z0-9+/=]{200,}', text):
        dec = _b64_text(blob)
        if dec and ('/detail/' in dec or 'player_aaaa' in dec or '.m3u8' in dec):
            if len(dec) > len(best) or '/detail/' not in best:
                best = dec
    return best


class Spider(BaseSpider):
    def __init__(self):
        self.host = HOSTS[0]
        self._host_at = 0
        self.ext = ''

    def getName(self):
        return '🔞夜社短剧'

    def getDependence(self):
        return []

    def init(self, extend=None):
        try:
            if isinstance(extend, dict):
                self.ext = str(extend.get('host') or extend.get('ext') or '')
            elif extend:
                self.ext = str(extend)
                try:
                    obj = json.loads(self.ext)
                    if isinstance(obj, dict):
                        self.ext = str(obj.get('host') or '')
                except Exception:
                    pass
            if self.ext:
                h = self.ext.strip().rstrip('/')
                if not h.startswith('http'):
                    h = 'https://' + h
                self.host = h
        except Exception:
            pass
        return None

    def destroy(self):
        return None

    def _hosts(self):
        out = []
        for h in [self.host] + HOSTS:
            if h and h not in out:
                out.append(h)
        return out

    def _fetch_raw(self, url, referer=None):
        headers = {'User-Agent': UA, 'Accept': 'text/html,application/json,*/*',
                   'Accept-Language': 'zh-CN,zh;q=0.9', 'Accept-Encoding': 'gzip'}
        if referer:
            headers['Referer'] = referer
        if _HAS_REQ:
            try:
                r = requests.get(url, headers=headers, timeout=30, verify=False)
                if r.status_code == 200 and r.content:
                    return r.content.decode('utf-8', 'ignore'), r.url
            except Exception:
                pass
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=30, context=_ctx()) as resp:
            data = resp.read()
            if resp.headers.get('Content-Encoding') == 'gzip':
                try:
                    data = gzip.decompress(data)
                except Exception:
                    pass
            return data.decode('utf-8', 'ignore'), resp.geturl()

    def _get(self, path):
        last = None
        for host in self._hosts():
            url = path if path.startswith('http') else host + path
            try:
                text, final = self._fetch_raw(url, referer=host + '/')
                text = _decode_page(text)
                if text and ('夜社' in text or '/detail/' in text or 'player_aaaa' in text or '.m3u8' in text):
                    self.host = host
                    self._host_at = time.time()
                    return text
                last = text
            except Exception as e:
                last = e
                continue
        if isinstance(last, str) and last:
            return last
        return ''

    def _abs(self, url):
        if not url:
            return ''
        url = _html.unescape(str(url)).strip()
        if url.startswith('//'):
            return 'https:' + url
        if url.startswith('http'):
            return url
        return urllib.parse.urljoin(self.host + '/', url)

    def _cards(self, text):
        out, seen = [], set()
        if not text:
            return out
        parts = re.split(r'(?=<a[^>]+href=["\'][^"\']*/detail/\d+\.html)', text)
        for part in parts:
            m = re.search(r'href=["\']([^"\']*/detail/(\d+)\.html)', part)
            if not m:
                continue
            vid = m.group(2)
            if vid in seen:
                continue
            seen.add(vid)
            chunk = part[:4000]
            title = ''
            tm = re.search(r'(?:title|alt)=["\']([^"\']{1,200})["\']', chunk)
            if tm:
                title = _clean(tm.group(1))
            if not title:
                nm = re.search(r'class=["\'][^"\']*(?:title|name)[^"\']*["\'][^>]*>(.*?)</', chunk, re.S)
                if nm:
                    title = _clean(nm.group(1))
            if not title:
                continue
            pic = ''
            for attr in ('data-src', 'data-original', 'data-lazy', 'src'):
                pm = re.search(attr + r'=["\']([^"\']+\.(?:webp|avif|png|jpe?g)[^"\']*)["\']', chunk, re.I)
                if pm and 'logo' not in pm.group(1):
                    pic = self._abs(pm.group(1))
                    break
            remarks = ''
            rm = re.search(r'(\d+\s*集|更新至[^<]{1,12}|全\d+集|\d{1,2}月\d{1,2}日)', _clean(chunk))
            if rm:
                remarks = rm.group(1)
            out.append({'vod_id': vid, 'vod_name': title, 'vod_pic': pic,
                        'vod_remarks': remarks})
            if len(out) >= 60:
                break
        return out

    def _page_count(self, text, default=1):
        m = re.search(r'当前\s*\d+\s*/\s*(\d+)\s*页', text or '')
        if m:
            return max(1, int(m.group(1)))
        pages = [int(x) for x in re.findall(r'/page/(\d+)\.html', text or '')]
        return max(pages) if pages else default

    def _classes(self, text):
        out, seen = [], set()
        for tid, name in re.findall(r'href=["\'][^"\']*/type/(\d+)\.html["\'][^>]*>(.*?)</a>', text or '', re.S):
            name = _clean(name)
            if name and tid not in seen and len(name) <= 12:
                seen.add(tid)
                out.append({'type_id': tid, 'type_name': name})
        if len(out) < 5:
            return [{'type_id': t, 'type_name': n} for t, n in FALLBACK_CLASSES]
        return out

    def homeContent(self, filter=None):
        text = self._get('/')
        classes = self._classes(text)
        videos = self._cards(text)
        if not videos:
            videos = self._cards(self._get('/filter/1.html'))
        return {'class': classes, 'list': videos[:30]}

    def homeVideoContent(self):
        videos = self._cards(self._get('/filter/1.html'))
        return {'list': videos[:30]}

    def categoryContent(self, tid=None, pg=1, filter=None, extend=None):
        tid = str(tid or '1')
        try:
            pg = max(1, int(pg))
        except Exception:
            pg = 1
        path = '/filter/%s.html' % tid if pg == 1 else '/filter/%s/page/%d.html' % (tid, pg)
        text = self._get(path)
        videos = self._cards(text)
        return {'list': videos[:30], 'page': pg,
                'pagecount': self._page_count(text, pg), 'limit': 30,
                'total': len(videos)}

    def detailContent(self, ids=None):
        if isinstance(ids, (list, tuple)):
            vid = str(ids[0]) if ids else ''
        else:
            vid = str(ids or '').split(',')[0]
        vid = re.sub(r'\D', '', vid)
        text = self._get('/detail/%s.html' % vid)
        title = ''
        tm = re.search(r'<title>(.*?)[\-_|]', text or '', re.S)
        if tm:
            title = _clean(tm.group(1))
        pic = ''
        pm = re.search(r'property=["\']og:image["\'][^>]+content=["\']([^"\']+)', text or '')
        if not pm:
            pm = re.search(r'content=["\']([^"\']+)["\'][^>]+property=["\']og:image', text or '')
        if pm:
            pic = self._abs(pm.group(1))
        if not pic:
            pm = re.search(r'src=["\']([^"\']+/cover\.(?:webp|avif|png|jpe?g)[^"\']*)', text or '', re.I)
            if pm:
                pic = self._abs(pm.group(1))
        desc = ''
        dm = re.search(r'剧情简介.*?</h\d>\s*(?:<[^>]+>\s*)*([^<]{10,2000})', text or '', re.S)
        if not dm:
            dm = re.search(r'name=["\']description["\'][^>]+content=["\']([^"\']+)', text or '')
        if dm:
            desc = _clean(dm.group(1))
        eps, seen = [], set()
        for sid, nid, name in re.findall(
                r'href=["\'][^"\']*/play/%s/(\d+)/(\d+)\.html["\'][^>]*>(.*?)</a>' % vid,
                text or '', re.S):
            key = (sid, nid)
            if key in seen:
                continue
            seen.add(key)
            label = _clean(name) or ('第%s集' % nid)
            eps.append('%s$%s:%s:%s' % (label, vid, sid, nid))
        if not eps:
            total = 0
            cm = re.search(r'(?:更新至|共|全)\s*(\d+)\s*集', _clean(text))
            if cm:
                total = int(cm.group(1))
            if total <= 0:
                cm = re.search(r'(\d+)\s*集', _clean(text))
                total = int(cm.group(1)) if cm else 1
            total = min(max(total, 1), 2000)
            eps = ['第%d集$%s:1:%d' % (i, vid, i) for i in range(1, total + 1)]
        vod = {'vod_id': vid, 'vod_name': title, 'vod_pic': pic,
               'vod_content': desc, 'vod_play_from': LINE,
               'vod_play_url': '#'.join(eps)}
        return {'list': [vod]}

    def searchContent(self, key=None, quick=None, pg=1):
        key = str(key or '').strip()
        try:
            pg = max(1, int(pg))
        except Exception:
            pg = 1
        if not key:
            return {'list': [], 'page': pg, 'pagecount': 1, 'limit': 30, 'total': 0}
        kw = urllib.parse.quote(key)
        path = '/vod/search/wd/%s.html' % kw if pg == 1 else \
            '/vod/search/page/%d/wd/%s.html' % (pg, kw)
        text = self._get(path)
        videos = self._cards(text)
        return {'list': videos[:30], 'page': pg,
                'pagecount': self._page_count(text, pg), 'limit': 30,
                'total': len(videos)}

    def _play_url_from(self, text):
        m = re.search(r'player_aaaa\s*=\s*(\{.*?\})\s*</script>', text or '', re.S)
        if not m:
            m = re.search(r'player_aaaa\s*=\s*(\{[^\n]*\})', text or '')
        if m:
            try:
                obj = json.loads(m.group(1))
                url = str(obj.get('url') or '')
                enc = str(obj.get('encrypt') or '0')
                if enc == '1':
                    url = urllib.parse.unquote(url)
                elif enc == '2':
                    url = urllib.parse.unquote(_b64_text(url))
                if url.startswith('http'):
                    return url
            except Exception:
                pass
        for pat in (r'https?://[^\s"\'<>\\]+\.m3u8[^\s"\'<>\\]*',
                    r'https?://[^\s"\'<>\\]+\.mp4[^\s"\'<>\\]*'):
            mm = re.search(pat, (text or '').replace('\\/', '/'))
            if mm:
                return mm.group(0)
        for blob in re.findall(r'[A-Za-z0-9+/=]{80,}', text or ''):
            dec = _b64_text(blob)
            mm = re.search(r'https?://[^\s"\'<>]+\.(?:m3u8|mp4)[^\s"\'<>]*', dec)
            if mm:
                return mm.group(0)
        return ''

    def playerContent(self, flag=None, id=None, vipFlags=None):
        raw = str(id or '')
        if '$' in raw:
            raw = raw.rsplit('$', 1)[-1]
        if raw.startswith('http'):
            return {'parse': 0, 'url': raw, 'header': {'User-Agent': UA, 'Referer': self.host + '/'}}
        parts = raw.split(':')
        vid = re.sub(r'\D', '', parts[0]) if parts else ''
        sid = parts[1] if len(parts) > 1 else '1'
        nid = parts[2] if len(parts) > 2 else '1'
        page = '%s/play/%s/%s/%s.html' % (self.host, vid, sid, nid)
        url = ''
        for _ in range(2):
            text = self._get('/play/%s/%s/%s.html' % (vid, sid, nid))
            url = self._play_url_from(text)
            if url:
                break
        if url:
            return {'parse': 0, 'url': url,
                    'header': {'User-Agent': UA, 'Referer': page}}
        return {'parse': 1, 'url': page,
                'header': {'User-Agent': UA, 'Referer': self.host + '/'}}

    def localProxy(self, params=None):
        params = params or {}
        url = params.get('url') or ''
        if not url:
            return [400, 'text/plain', 'missing url', {}]
        try:
            text, _ = self._fetch_raw(url, referer=self.host + '/')
            mime = 'application/vnd.apple.mpegurl' if '.m3u8' in url else 'text/html'
            return [200, mime, text, {}]
        except Exception as e:
            return [502, 'text/plain', str(e), {}]

    def isVideoFormat(self, url=None):
        return bool(re.search(r'\.(m3u8|mp4|mkv|flv|ts)(\?|$)', str(url or ''), re.I))

    def manualVideoCheck(self):
        return False

    def action(self, action=None):
        return {}
