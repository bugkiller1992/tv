# -*- coding: utf-8 -*-
# ============================================================
# TVBox Python Spider 通用模板（零第三方依赖版）
# ============================================================
# 用法：复制本文件、改文件名为站名，再改下面标了 TODO 的地方：
#   1. 顶部【站点配置区】：SITE_NAME / HOST / UA / CATEGORIES / URL 模板
#   2. _parse_list()      ：列表页解析（示例正则，按目标站 HTML 改）
#   3. _detailContent_inner()：详情页解析（标题/封面/集数/播放地址）
#   4. _playerContent_inner()：播放页解析（直链已在详情里给全时不用改）
#   5. search URL 模板在配置区 SEARCH_URL
# 其余骨架（网络层、缓存、预热、封面预取、图片代理、AES）不用动。
#
# 怎么测（电脑上，不用 TVBox）：
#   建目录 test/base/，放空的 __init__.py 和 spider.py（里面写一个空的
#   class Spider），把本文件放 test/ 下，然后：
#     import sys; sys.path.insert(0, 'test')
#     from 模板文件名 import Spider
#     s = Spider(); s.init()
#     print(s.homeContent(False))
#     print(s.categoryContent('movie', 1, False, {}))
#   能返回 dict 且 list 里有条目即通。真机再放进 TVBox 的 py 源目录验证。
#
# 骨架特点：
#   - 只用标准库：urllib + cookie 会话、gzip、IncompleteRead 兜底、重试
#   - 页面缓存 120s/200条、详情缓存 300s/100条、图片字节缓存 200张
#   - init 后台预热不阻塞；列表后封面预取（限24张、6并发）
#   - 本地图片代理 127.0.0.1 随机端口（带 Referer，绕图床防盗链/SSL）
#   - 纯 Python AES-CBC 解密（128/192/256 都支持，接口返回加密时用）
# ============================================================
import re
import ssl
import json
import time
import base64
import gzip
import zlib
import http.client
import threading
import http.cookiejar
import urllib.error
import urllib.parse
import urllib.request
from http.server import HTTPServer, BaseHTTPRequestHandler
from socketserver import ThreadingMixIn
from urllib.parse import unquote, quote

# ============================================================
# 【站点配置区】TODO：改成你的目标站
# ============================================================
SITE_NAME = "神秘电影"
# 入口镜像（用户提供）；若失效可在订阅 extend 里 {"siteUrl":"https://新域"}
HOST = "https://3qb91v.sm579.vip"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
REFERER = HOST + "/"

# 分类来自导航 /list/{id}.html（实测 XOR 解码）
CATEGORIES = [
    ("1", "国产"),
    ("2", "日本"),
    ("3", "韩国"),
    ("4", "欧美"),
    ("5", "三级"),
    ("6", "动漫"),
]

# 第 1 页：/list/{tid}.html ；第 n 页：/list/{tid}/{page}.html
HOME_URL = HOST + "/"
CATEGORY_URL = HOST + "/list/{tid}.html"
CATEGORY_URL_PAGE = HOST + "/list/{tid}/{page}.html"
DETAIL_URL = HOST + "/vid/{id}.html"
SEARCH_URL = HOST + "/so.html?wd={kw}"

# 封面 / 直链 CDN（详情页脚本写死的形态）
COVER_CDN = "https://36.je:36/{id}.jpg"
PLAY_CDN = "https://38.je:38/{id}/index.m3u8"

FILTERS = {}

_SSL_CTX = ssl._create_unverified_context()

# ============================================================
# base.spider 兜底（TVBox 环境外也能导入调试）
# ============================================================
try:
    from base.spider import Spider as _BaseSpider
except Exception:
    class _BaseSpider(object):
        def init(self, extend=""):
            pass
        def getName(self):
            return ""
        def getProxyUrl(self):
            return "http://127.0.0.1:9978/proxy?do=py"
        def isVideoFormat(self, url):
            return False
        def manualVideoCheck(self):
            return False
        def destroy(self):
            pass
        def localProxy(self, param):
            return [404, "text/plain", "", None]

# ============================================================
# 纯 Python AES-CBC 解密（128/192/256，接口返回加密数据时用）
# 用法：明文 = aes_cbc_decrypt(密文字节, key字节, iv字节)
# 常见组合：密文是 base64 先 base64.b64decode；key/iv 是字符串先 .encode()
# ============================================================
_sbox = bytes([
    0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
    0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
    0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
    0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
    0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
    0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
    0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
    0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
    0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
    0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
    0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
    0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
    0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
    0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
    0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
    0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16])

_inv_sbox = bytes([
    0x52,0x09,0x6a,0xd5,0x30,0x36,0xa5,0x38,0xbf,0x40,0xa3,0x9e,0x81,0xf3,0xd7,0xfb,
    0x7c,0xe3,0x39,0x82,0x9b,0x2f,0xff,0x87,0x34,0x8e,0x43,0x44,0xc4,0xde,0xe9,0xcb,
    0x54,0x7b,0x94,0x32,0xa6,0xc2,0x23,0x3d,0xee,0x4c,0x95,0x0b,0x42,0xfa,0xc3,0x4e,
    0x08,0x2e,0xa1,0x66,0x28,0xd9,0x24,0xb2,0x76,0x5b,0xa2,0x49,0x6d,0x8b,0xd1,0x25,
    0x72,0xf8,0xf6,0x64,0x86,0x68,0x98,0x16,0xd4,0xa4,0x5c,0xcc,0x5d,0x65,0xb6,0x92,
    0x6c,0x70,0x48,0x50,0xfd,0xed,0xb9,0xda,0x5e,0x15,0x46,0x57,0xa7,0x8d,0x9d,0x84,
    0x90,0xd8,0xab,0x00,0x8c,0xbc,0xd3,0x0a,0xf7,0xe4,0x58,0x05,0xb8,0xb3,0x45,0x06,
    0xd0,0x2c,0x1e,0x8f,0xca,0x3f,0x0f,0x02,0xc1,0xaf,0xbd,0x03,0x01,0x13,0x8a,0x6b,
    0x3a,0x91,0x11,0x41,0x4f,0x67,0xdc,0xea,0x97,0xf2,0xcf,0xce,0xf0,0xb4,0xe6,0x73,
    0x96,0xac,0x74,0x22,0xe7,0xad,0x35,0x85,0xe2,0xf9,0x37,0xe8,0x1c,0x75,0xdf,0x6e,
    0x47,0xf1,0x1a,0x71,0x1d,0x29,0xc5,0x89,0x6f,0xb7,0x62,0x0e,0xaa,0x18,0xbe,0x1b,
    0xfc,0x56,0x3e,0x4b,0xc6,0xd2,0x79,0x20,0x9a,0xdb,0xc0,0xfe,0x78,0xcd,0x5a,0xf4,
    0x1f,0xdd,0xa8,0x33,0x88,0x07,0xc7,0x31,0xb1,0x12,0x10,0x59,0x27,0x80,0xec,0x5f,
    0x60,0x51,0x7f,0xa9,0x19,0xb5,0x4a,0x0d,0x2d,0xe5,0x7a,0x9f,0x93,0xc9,0x9c,0xef,
    0xa0,0xe0,0x3b,0x4d,0xae,0x2a,0xf5,0xb0,0xc8,0xeb,0xbb,0x3c,0x83,0x53,0x99,0x61,
    0x17,0x2b,0x04,0x7e,0xba,0x77,0xd6,0x26,0xe1,0x69,0x14,0x63,0x55,0x21,0x0c,0x7d])

_rcon = [0x01,0x02,0x04,0x08,0x10,0x20,0x40,0x80,0x1b,0x36,0x6c,0xd8,0xab,0x4d]

def _gf_mul(a, b):
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        a = ((a << 1) ^ 0x1b) & 0xff if a & 0x80 else (a << 1) & 0xff
        b >>= 1
    return r

_mul = {c: bytes(_gf_mul(c, i) for i in range(256)) for c in (9, 11, 13, 14)}
_key_schedules = {}

def _key_schedule(key):
    """通用密钥扩展：key 16/24/32 字节 -> (轮数, 轮密钥字列表)。"""
    k = bytes(key)
    if k in _key_schedules:
        return _key_schedules[k]
    nk = len(k) // 4
    nr = nk + 6
    w = [[k[4*i], k[4*i+1], k[4*i+2], k[4*i+3]] for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        temp = w[i-1][:]
        if i % nk == 0:
            temp = [_sbox[b] for b in (temp[1:] + temp[:1])]
            temp[0] ^= _rcon[i // nk - 1]
        elif nk > 6 and i % nk == 4:
            temp = [_sbox[b] for b in temp]
        w.append([w[i-nk][j] ^ temp[j] for j in range(4)])
    _key_schedules[k] = (nr, w)
    return nr, w

def _dec_block(block, nr, w):
    s = [block[i] ^ w[nr*4 + i//4][i % 4] for i in range(16)]
    for rnd in range(nr - 1, 0, -1):
        t = [_inv_sbox[s[(i % 4) + 4 * ((i//4 - i % 4) % 4)]] for i in range(16)]
        t = [t[i] ^ w[rnd*4 + i//4][i % 4] for i in range(16)]
        s = [0] * 16
        for c in range(4):
            a = t[c*4:(c+1)*4]
            s[c*4+0] = _mul[14][a[0]] ^ _mul[11][a[1]] ^ _mul[13][a[2]] ^ _mul[9][a[3]]
            s[c*4+1] = _mul[9][a[0]] ^ _mul[14][a[1]] ^ _mul[11][a[2]] ^ _mul[13][a[3]]
            s[c*4+2] = _mul[13][a[0]] ^ _mul[9][a[1]] ^ _mul[14][a[2]] ^ _mul[11][a[3]]
            s[c*4+3] = _mul[11][a[0]] ^ _mul[13][a[1]] ^ _mul[9][a[2]] ^ _mul[14][a[3]]
    t = [_inv_sbox[s[(i % 4) + 4 * ((i//4 - i % 4) % 4)]] for i in range(16)]
    return bytes(t[i] ^ w[i//4][i % 4] for i in range(16))

def aes_cbc_decrypt(data, key, iv):
    """AES-CBC 解密并去 PKCS7 填充。data/key/iv 均为 bytes。"""
    if not data or len(data) % 16:
        return data
    nr, w = _key_schedule(key)
    out = bytearray(len(data))
    prev = iv
    for i in range(len(data) // 16):
        block = data[i*16:(i+1)*16]
        dec = _dec_block(block, nr, w)
        for j in range(16):
            out[i*16+j] = dec[j] ^ prev[j]
        prev = block
    pad = out[-1]
    if 1 <= pad <= 16 and out[-pad:] == bytes([pad]) * pad:
        return bytes(out[:-pad])
    return bytes(out)

# ============================================================
# 本地图片代理（封面走代理：带 Referer 绕防盗链，带图片字节缓存）
# ============================================================
_proxy_port = 0
_proxy_started = False
_proxy_lock = threading.Lock()
_proxy_headers = {"User-Agent": UA, "Referer": REFERER}
_proxy_opener = urllib.request.build_opener(
    urllib.request.HTTPSHandler(context=_SSL_CTX))
_pic_cache = {}
_pic_cache_lock = threading.Lock()
_PIC_CACHE_MAX = 200

def _fetch_image(url, timeout=20):
    """取图片字节（带缓存），返回 (content_type, bytes) 或 (None, b'')。"""
    with _pic_cache_lock:
        hit = _pic_cache.get(url)
    if hit:
        return hit
    for _ in range(2):
        try:
            req = urllib.request.Request(url, headers=_proxy_headers)
            with _proxy_opener.open(req, timeout=timeout) as r:
                ct = r.headers.get("Content-Type", "image/jpeg")
                try:
                    data = r.read()
                except http.client.IncompleteRead as e:
                    data = e.partial or b""
            if data:
                with _pic_cache_lock:
                    if len(_pic_cache) >= _PIC_CACHE_MAX:
                        _pic_cache.clear()
                    _pic_cache[url] = (ct, data)
            return ct, data
        except Exception:
            continue
    return None, b""

class _ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True

class _ProxyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            real_url = unquote(self.path[1:])
            if not real_url or not real_url.startswith("http"):
                self.send_response(404); self.end_headers(); return
            ct, data = _fetch_image(real_url)
            if not data:
                self.send_response(404); self.end_headers(); return
            self.send_response(200)
            self.send_header("Content-Type", ct or "image/jpeg")
            self.send_header("Content-Length", len(data))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)
        except BrokenPipeError:
            pass
        except Exception:
            try:
                self.send_response(404); self.end_headers()
            except Exception:
                pass
    def log_message(self, format, *args):
        pass

def _start_proxy():
    """幂等、线程安全地启动本地图片代理（随机空闲端口）。"""
    global _proxy_port, _proxy_started
    if _proxy_started:
        return
    with _proxy_lock:
        if _proxy_started:
            return
        server = _ThreadedHTTPServer(("127.0.0.1", 0), _ProxyHandler)
        _proxy_port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        _proxy_started = True

# ============================================================
# vod_id 编解码示例
# 列表 -> 详情之间靠 vod_id 传信息。简单站只传 id；需要带类型/路径时
# 用 # 拼接（注意各段里不能出现 #，有就先 quote）。
# ============================================================
def make_vod_id(ctype, vid):
    return "%s#%s" % (ctype, vid)

def parse_vod_id(vod_id):
    parts = str(vod_id).split("#", 1)
    if len(parts) == 2:
        return parts[0], parts[1]
    return "", parts[0]

# ============================================================
# Spider 主类
# ============================================================
class Spider(_BaseSpider):
    host = HOST
    headers = {
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": REFERER,
    }

    def __init__(self):
        self._cookie_jar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self._cookie_jar),
            urllib.request.HTTPSHandler(context=_SSL_CTX))
        self._page_cache = {}      # url -> (时间, 文本)
        self._detail_cache = {}    # vod_id -> (时间, 结果dict)
        self._cache_lock = threading.Lock()
        self._prewarm_started = False
        self._pic_inflight = set()

    # ---------- 基础接口 ----------
    def getName(self):
        return SITE_NAME

    def getDependence(self):
        return ""

    def getCache(self, key):
        return None

    def setCache(self, key, value):
        return "fail"

    def delCache(self, key):
        return "fail"

    def isVideoFormat(self, url):
        if not url:
            return False
        return ".m3u8" in url or ".mp4" in url or ".ts" in url

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass

    def localProxy(self, param):
        return [404, "text/plain", "", None]

    def init(self, extend=""):
        _start_proxy()
        self._start_prewarm()

    # ---------- 预热：后台预拉首页进缓存，不阻塞 init ----------
    def _start_prewarm(self):
        if self._prewarm_started:
            return
        self._prewarm_started = True
        threading.Thread(target=self._prewarm, daemon=True).start()

    def _prewarm(self):
        try:
            # TODO 若站点需要先访问某页拿 cookie，在这里先 _raw_get 那页
            self._fetch(HOME_URL)
        except Exception:
            pass

    # ---------- 网络层 ----------
    def _proxy_url(self, url):
        """封面图地址转本地代理（不需要代理的站可直接 return url）。"""
        if not url:
            return ""
        if url.startswith("http://127.0.0.1"):
            return url
        if url.startswith("//"):
            url = "https:" + url
        elif url.startswith("/"):
            url = self.host + url
        return "http://127.0.0.1:%d/%s" % (_proxy_port, quote(url, safe=""))

    def _raw_get(self, url, timeout=20, data=None, extra_headers=None):
        """带 cookie 会话的 GET/POST，返回 (status, text)。

        gzip 传输减小体积；连接中途断开（IncompleteRead）时重试并保留
        最长的一份部分内容兜底——列表页前半段通常已包含全部条目。
        data 不为 None 时发 POST（bytes 或 dict，dict 自动表单编码）。
        """
        headers = dict(self.headers)
        headers["Accept-Encoding"] = "gzip"
        if extra_headers:
            headers.update(extra_headers)
        body = None
        if isinstance(data, dict):
            body = urllib.parse.urlencode(data).encode("utf-8")
            headers.setdefault("Content-Type",
                               "application/x-www-form-urlencoded")
        elif data is not None:
            body = data
        best = ""
        for _ in range(3):
            try:
                req = urllib.request.Request(url, data=body, headers=headers)
                with self._opener.open(req, timeout=timeout) as r:
                    status = r.status
                    encoding = r.headers.get("Content-Encoding", "")
                    complete = True
                    try:
                        raw = r.read()
                    except http.client.IncompleteRead as e:
                        complete = False
                        raw = e.partial or b""
                if encoding == "gzip" and raw:
                    try:
                        raw = gzip.decompress(raw)
                    except Exception:
                        try:
                            raw = zlib.decompressobj(31).decompress(raw)
                        except Exception:
                            raw = b""
                text = raw.decode("utf-8", "ignore")
                if len(text) > len(best):
                    best = text
                if status == 200 and best:
                    if complete or "</html>" in best[-2000:]:
                        return status, best
                elif status != 200:
                    return status, ""
            except urllib.error.HTTPError as e:
                return e.code, ""
            except Exception:
                continue
        return (200, best) if best else (0, "")

    def _fetch(self, url, cached=True, ttl=120):
        """取页面文本（默认走页面缓存 TTL120s/上限200）。失败返回 ''。"""
        if cached:
            with self._cache_lock:
                ent = self._page_cache.get(url)
            if ent and time.time() - ent[0] < ttl:
                return ent[1]
        status, text = self._raw_get(url)
        if status != 200:
            return ""
        # TODO 若站点有验证页/跳转页，在这里检测并处理后重拉
        if cached and text:
            with self._cache_lock:
                if len(self._page_cache) >= 200:
                    self._page_cache.clear()
                self._page_cache[url] = (time.time(), text)
        return text

    def _fetch_json(self, url, data=None, extra_headers=None):
        """接口型站点用：返回解析后的 dict/list，失败返回 None。"""
        status, text = self._raw_get(url, data=data,
                                     extra_headers=extra_headers)
        if status != 200 or not text:
            return None
        try:
            return json.loads(text)
        except Exception:
            return None

    # ---------- 封面预取：列表返回后后台拉图进缓存 ----------
    def _prefetch_pics(self, urls):
        todo = []
        with _pic_cache_lock:
            for u in urls[:24]:
                if u and u not in _pic_cache and u not in self._pic_inflight:
                    self._pic_inflight.add(u)
                    todo.append(u)
        if not todo:
            return

        def work():
            from concurrent.futures import ThreadPoolExecutor
            try:
                with ThreadPoolExecutor(max_workers=6) as ex:
                    list(ex.map(_fetch_image, todo))
            except Exception:
                pass
            finally:
                with _pic_cache_lock:
                    for u in todo:
                        self._pic_inflight.discard(u)

        threading.Thread(target=work, daemon=True).start()

    # ============================================================
    # 解析区 TODO：按目标站改。接口型站点把 _fetch 换 _fetch_json，
    # 用 json 字段组装同样的 items 结构即可，骨架不变。
    # ============================================================
    @staticmethod
    def _xor128(s):
        """站点用 document.write(l(...))，l 为逐字节 XOR 128。"""
        try:
            return "".join(chr(128 ^ ord(c)) for c in s)
        except Exception:
            return s

    def _parse_list(self, text, tid=""):
        """vodbox: href=/vid/{id}.html + data-src 封面 + script l('标题')"""
        items = []
        raw_pics = []
        seen = set()
        pattern = (
            r'<a class="vodbox" href="/vid/(\d+)\.html">'
            r'\s*<div class="picbox"><img[^>]*data-src="([^"]+)"[^>]*>.*?</div>'
            r'\s*<p><script>document\.write\(l\([\'"]([^\'"]+)[\'"]\)\);</script></p>'
            r'\s*</a>'
        )
        for m in re.finditer(pattern, text, re.S):
            vid, pic, enc = m.groups()
            if vid in seen:
                continue
            seen.add(vid)
            title = self._xor128(enc).strip()
            if not title:
                title = vid
            raw_pics.append(pic)
            items.append({
                "vod_id": make_vod_id(tid, vid),
                "vod_name": title,
                "vod_pic": self._proxy_url(pic),
                "vod_remarks": "",
            })
        self._prefetch_pics(raw_pics)
        return items

    def _build_cat_url(self, tid, page, extend=None):
        page = int(page) if page else 1
        if page <= 1:
            return CATEGORY_URL.format(tid=tid)
        return CATEGORY_URL_PAGE.format(tid=tid, page=page)

    # ---------- 首页 ----------
    def homeContent(self, filter):
        try:
            return self._homeContent_inner(filter)
        except Exception:
            return {"class": [], "filters": {}, "list": []}

    def _homeContent_inner(self, filter):
        classes = [{"type_id": tid, "type_name": name}
                   for tid, name in CATEGORIES]
        text = self._fetch(HOME_URL)
        return {
            "class": classes,
            "filters": FILTERS,
            "list": self._parse_list(text),
        }

    def homeVideoContent(self):
        try:
            text = self._fetch(HOME_URL)
            return {"list": self._parse_list(text)}
        except Exception:
            return {"list": []}

    # ---------- 分类 ----------
    def categoryContent(self, tid, pg, filter, extend):
        try:
            return self._categoryContent_inner(tid, pg, filter, extend)
        except Exception:
            return {"list": [], "page": int(pg) if pg else 1,
                    "pagecount": 1, "limit": 0, "total": 0}

    def _categoryContent_inner(self, tid, pg, filter, extend):
        if isinstance(extend, str):
            try:
                extend = json.loads(extend)
            except Exception:
                extend = {}
        page = int(pg) if pg else 1
        url = self._build_cat_url(tid, page, extend or {})
        text = self._fetch(url)
        items = self._parse_list(text, tid)
        pagecount = page + 1
        m = re.findall(r'href="/list/%s/(\d+)\.html"' % re.escape(str(tid)), text)
        if m:
            try:
                pagecount = max(int(x) for x in m)
            except Exception:
                pass
        return {"list": items, "page": page, "pagecount": pagecount,
                "limit": len(items), "total": pagecount * max(len(items), 1)}

    # ---------- 详情 ----------
    def detailContent(self, ids):
        try:
            return self._detailContent_inner(ids)
        except Exception:
            return {"list": []}

    def _detailContent_inner(self, ids):
        vod_id = str(ids[0] if isinstance(ids, list) else ids)
        with self._cache_lock:
            ent = self._detail_cache.get(vod_id)
        if ent and time.time() - ent[0] < 300:
            return ent[1]

        ctype, vid = parse_vod_id(vod_id)
        text = self._fetch(DETAIL_URL.format(id=vid))
        if not text:
            return {"list": []}

        # 标题：详情页 XOR 串常见「正在播放:…」；无则回退 id
        title = ""
        skip = ("返回首页", "热门搜索", "切换线路", "友情链接")
        candidates = []
        for em in re.finditer(r"l\((['\"])(.+?)\1\)", text):
            dec = self._xor128(em.group(2)).strip()
            if not dec or dec in skip or "神秘电影" in dec or "未满" in dec:
                continue
            if dec.startswith("&"):
                continue
            if dec.startswith("正在播放"):
                # 去掉前缀与乱码分隔
                t = re.sub(r"^正在播放[:：]\s*", "", dec)
                t = re.sub(r"^[\x00-\x1f\xa0-\xff]{0,4}", "", t).strip()
                if t:
                    candidates.insert(0, t)
            elif len(dec) >= 4:
                candidates.append(dec)
        title = candidates[0] if candidates else ("vid-" + vid)

        # 封面固定 CDN
        cover = COVER_CDN.format(id=vid)
        intro = ""

        # 直链：详情脚本 bfz = 'https://38.je:38/' + dataset.id + '/index.m3u8'
        play_url_direct = PLAY_CDN.format(id=vid)
        m = re.search(r'data-id=["\'](\d+)["\']', text)
        if m:
            play_url_direct = PLAY_CDN.format(id=m.group(1))

        play_from = "线路1"
        play_url = "正片$" + play_url_direct

        vod = {
            "vod_id": vod_id,
            "vod_name": title,
            "vod_pic": self._proxy_url(cover),
            "vod_content": intro,
            "vod_remarks": "",
            "vod_play_from": play_from,
            "vod_play_url": play_url,
        }
        result = {"list": [vod]}
        with self._cache_lock:
            if len(self._detail_cache) >= 100:
                self._detail_cache.clear()
            self._detail_cache[vod_id] = (time.time(), result)
        return result

    # ---------- 搜索 ----------
    def searchContent(self, key, quick, pg="1"):
        try:
            return self._searchContent_inner(key, quick, pg)
        except Exception:
            return {"list": [], "page": int(pg) if pg else 1,
                    "pagecount": 1, "limit": 0, "total": 0}

    def _searchContent_inner(self, key, quick, pg="1"):
        page = int(pg) if pg else 1
        # 站内搜索表单 POST /so.html，GET ?wd= 实测可用；无分页
        url = SEARCH_URL.format(kw=quote(str(key)))
        items = self._parse_list(self._fetch(url))
        return {"list": items, "page": page, "pagecount": 1,
                "limit": len(items), "total": len(items)}

    # ---------- 播放 ----------
    def playerContent(self, flag, id, vipFlags=None):
        try:
            return self._playerContent_inner(flag, id, vipFlags)
        except Exception:
            return {"parse": 0, "url": "", "header": {}, "position": "0"}

    def _playerContent_inner(self, flag, id, vipFlags=None):
        # 详情里已给直链时 id 本身就是 m3u8/mp4，直接返回
        if id.startswith("http") and self.isVideoFormat(id):
            return {"parse": 0, "url": id,
                    "header": {"Referer": REFERER, "User-Agent": UA}}
        # TODO 否则 id 是播放页标识：拉播放页解析直链
        # text = self._fetch(HOST + "/play/%s.html" % id, cached=False)
        # m = re.search(r'"url"\s*:\s*"([^"]+\.m3u8[^"]*)"', text)
        # if m: return {"parse": 0, "url": m.group(1).replace("\\/", "/"),
        #               "header": {"Referer": REFERER, "User-Agent": UA}}
        # 接口返回加密时：明文 = aes_cbc_decrypt(base64.b64decode(密文),
        #                                          key.encode(), iv.encode())
        # 实在解析不出直链时 parse=1 交给播放器嗅探：
        return {"parse": 1, "url": HOST + "/play/%s.html" % id,
                "header": {"Referer": REFERER, "User-Agent": UA}}
