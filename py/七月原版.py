# coding=utf-8
# =============================================================================
# TVBox / 影视仓 / FongMi Python 爬虫源 —— 「7月」站点专用（修复版 v2.0）
# -----------------------------------------------------------------------------
# 一、这次修的是什么（上一版为什么播不了）
#   上一版 tvbox_spider.py 是「苹果CMS v10 通用模板」：域名写的是 example.com，
#   接口是 /api.php/provide/vod/?ac=list 那一套，详情用 ids 参数拿
#   vod_play_from / vod_play_url，然后当直链播。而目标站（7月）是自研的后端，
#   四处都对不上，于是一路静默失败：
#     1) 域名/路径不对 → 请求全部打到不存在的地址，homeContent 只剩空壳；
#     2) 没有签名头（time / sign / X-App-Version）→ 真站点直接拒；
#     3) 响应体是 AES-128-CBC 的 base64 密文 → 被当成 HTML 错误页丢掉，
#        json 解析永远失败，所以接口永远返回空 dict；
#     4) 详情参数是 video_id（不是 ids），分集在 episodes 数组里，
#        每集 url 给的是 index2.m3u8（36 秒试看），不是最终地址；
#     5) 没有处理「同目录 index.m3u8 才是完整片」这件事 → 就算拿到地址也只有试看。
#   最终表现就正好是：详情页空白（detailContent 返回空 list），
#   点了播放转圈后「暂无播放数据」（playerContent 拿不到 url）。
#
# 二、这一版做了什么
#   - 按逆向笔记（7月逆向笔记.txt）实现真实协议：POST + form + 签名头，
#     AES-128-CBC 解密响应，纯 Python 实现，零第三方依赖（不需要 pycryptodome）；
#   - 详情走 /video/video_info（参数 video_id），解析 episodes 分集；
#   - 播放地址自动升级：index2.m3u8 / new2_*.m3u8 → 同目录 index.m3u8（完整片），
#     失败再回退到原始试看地址；
#   - 封面 zcimg.whfdr.com → zcts.whfdr.com（明文图，不再需要解密代理）；
#   - 内嵌 127.0.0.1 小服务把 m3u8 的 key 转成本机地址，解决相对路径 KEY 播不了；
#   - 分类分页用二级分类轮转（一级分类每页只给 4~5 条，翻不动）；
#   - 直播走点播通道（TVBox py 源不认 liveContent），地址由封面推导。
#
# 三、怎么用
#   1) 文件放到壳子读的 py 目录：/storage/emulated/0/TVBox/py/tvbox_spider_fixed.py
#   2) 配置里加一条 type=3 的站点：
#      {
#        "key": "py_7yue", "name": "7月",
#        "type": 3, "api": "py://tvbox_spider_fixed.py",
#        "searchable": 1, "quickSearch": 1, "filterable": 1,
#        "ext": ""
#      }
#   3) ext 可以留空（用文件内默认配置），也可以传 JSON 覆盖：
#      {"host": "https://站点入口", "token": "xxx", "uid": "123"}
#      或 {"username": "账号", "password": "密码"}
#   token 获取：浏览器 F12 打开站内任意请求，抄请求头里的 token 和 uid 即可。
#
# 四、字段速查（改别的站时对照）
#   签名  sign = md5("/api" + 路径 + "?time=" + 秒级时间戳 + "&a2ef62227536ab01")
#   响应  AES-128-CBC(key=ec5279154d05ac2c, iv=515cd1587d7cfbdd, PKCS7) → JSON
#   封面  zcimg 是密文，zcts 是明文，同路径换域名即可
# =============================================================================

import base64
import hashlib
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
import urllib.parse
import urllib.request
from collections import OrderedDict

try:
    from base.spider import Spider as _BaseSpider
except Exception:
    _BaseSpider = object

# ============================ 配置区（换站只改这里） ============================

# 【改这里】站点入口（只用来拼 Referer / Origin，不参与接口请求）
SITE_HOST = "https://1ei94.clhauqg.cn"

# 【改这里】引导域名：POST /player/do_init_h5 拿 api_url + 游客 token，四个互为容灾
INIT_HOSTS = [
    "https://aliinit.webnew.cqjlzh.com/api",
    "https://h5init.new.uj926.com/api",
    "https://wyinit.qn.2mdnq0.com/api",
    "https://init.ali.qiyue1115qyqy.com/api",
]

# 接口地址兜底：do_init 没下发 api_url 时用这个
API_FALLBACK = "https://api.ali.qiyue1115qyqy.com/api"

# 分片 CDN：剧集里出现 "os/xxx" 这类相对地址时拼这个前缀
VIDEO_BASE = "https://zcts.whfdr.com/videos/"

# 封面：左密文右明文，换域名就能直连（不用再解密）
IMG_HOST_ENC = "zcimg.whfdr.com"
IMG_HOST_PLAIN = "zcts.whfdr.com"

# 签名 / 解密常量（逆向自前端 index-*.js）
SIGN_KEY = "a2ef62227536ab01"
AES_KEY = b"ec5279154d05ac2c"
AES_IV = b"515cd1587d7cfbdd"
APP_VERSION = "12"
MACHINE_CODE = "h5-9f2c1a7b4e6d8031a5c9f2b7e4d1608a"

UA = ("Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

TIMEOUT = 15
PAGE_SIZE = 20

# 【改这里】登录身份。三种方式任选，优先级 token > 账号 > 游客自动登录
#   1) 直接填抓到的 token / uid（最稳）
TOKEN = ""
UID = ""
#   2) 填账号密码（注册过的号，长期有效）
ACCOUNT_USER = ""
ACCOUNT_PASS = ""

# 【改这里】首页想藏掉的分类 id（实测 c652 动漫、c618 精选网黄 服务端是空的）
SKIP_CATES = ("652", "618")

# 一级分类本身不能翻页，用二级分类轮转；实测每个二级分类约 19 页
CATE2_PAGES = 19

# 播放地址升级：index2.m3u8 / new2_*.m3u8 换成同目录 index.m3u8（完整片）
UPGRADE_FULL_PLAY = True
# 分片是否也走本机代理。实测分片是公开的，直连更快，默认 False；
# 哪天分片开始 403 就改成 True
PROXY_SEGS = False

# 是否把直播做成一个分类（TVBox py 源不认 liveContent，只能伪装成点播）
LIVE_ON = True
LIVE_TYPE_ID = "live"
LIVE_TYPE_NAME = "直播"

# 【改这里】要不要走解析：0 直链播放（默认），1 交给解析器
USE_PARSE = 0
PARSE_FLAG = ""

PLAY_FROM = "七月"
TOKEN_CACHE = ("/sdcard/Download/DSH-Go/.7yue_token.json",
               os.path.join(os.path.dirname(os.path.abspath(__file__)), ".7yue_token.json")
               if "__file__" in globals() else ".7yue_token.json")

try:
    _SSL_CTX = ssl.create_default_context()
    _SSL_CTX.check_hostname = False
    _SSL_CTX.verify_mode = ssl.CERT_NONE
except Exception:
    _SSL_CTX = None


def _open(req, timeout=TIMEOUT):
    kw = {"timeout": timeout}
    if _SSL_CTX is not None:
        kw["context"] = _SSL_CTX
    return urllib.request.urlopen(req, **kw)


def _fetch(url, headers=None, n=None, timeout=25):
    """最朴素的 GET，失败返回 b""，绝不抛异常"""
    try:
        req = urllib.request.Request(url, headers=headers or {})
        with _open(req, timeout) as r:
            return r.read(n) if n else r.read()
    except Exception:
        return b""


def _md5(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest()


# =============================================================================
# 纯 Python AES-128-CBC 解密（T-table 实现，实测 400KB 约 6ms）
# 壳子里没有 pycryptodome 也能跑，这是上一版缺的第一块能力
# =============================================================================
_SBOX_HEX = (
    "637c777bf26b6fc53001672bfed7ab76"
    "ca82c97dfa5947f0add4a2af9ca472c0"
    "b7fd9326363ff7cc34a5e5f171d83115"
    "04c723c31896059a071280e2eb27b275"
    "09832c1a1b6e5aa0523bd6b329e32f84"
    "53d100ed20fcb15b6acbbe394a4c58cf"
    "d0efaafb434d338545f9027f503c9fa8"
    "51a3408f929d38f5bcb6da2110fff3d2"
    "cd0c13ec5f974417c4a77e3d645d1973"
    "60814fdc222a908846eeb814de5e0bdb"
    "e0323a0a4906245cc2d3ac629195e479"
    "e7c8376d8dd54ea96c56f4ea657aae08"
    "ba78252e1ca6b4c6e8dd741f4bbd8b8a"
    "703eb5664803f60e613557b986c11d9e"
    "e1f8981169d98e949b1e87e9ce5528df"
    "8ca1890dbfe6426841992d0fb054bb16"
)
_S = list(bytes.fromhex(_SBOX_HEX))
_SI = [0] * 256
for _i, _v in enumerate(_S):
    _SI[_v] = _i


def _gmul(a, b):
    p = 0
    for _ in range(8):
        if b & 1:
            p ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return p & 0xFF


def _build_tables():
    TD0, TD1, TD2, TD3 = [], [], [], []
    for x in range(256):
        s = _SI[x]
        a, b, c, d = _gmul(s, 14), _gmul(s, 9), _gmul(s, 13), _gmul(s, 11)
        TD0.append((a << 24) | (b << 16) | (c << 8) | d)
        TD1.append((d << 24) | (a << 16) | (b << 8) | c)
        TD2.append((c << 24) | (d << 16) | (a << 8) | b)
        TD3.append((b << 24) | (c << 16) | (d << 8) | a)
    return TD0, TD1, TD2, TD3


_TD0, _TD1, _TD2, _TD3 = _build_tables()
_TD4 = _SI
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _expand_dec_key(key):
    w = [int.from_bytes(key[4 * i:4 * i + 4], "big") for i in range(4)]
    for i in range(4, 44):
        t = w[i - 1]
        if i % 4 == 0:
            t = ((t << 8) & 0xFFFFFFFF) | (t >> 24)
            t = ((_S[(t >> 24) & 0xFF] << 24) | (_S[(t >> 16) & 0xFF] << 16)
                 | (_S[(t >> 8) & 0xFF] << 8) | _S[t & 0xFF])
            t ^= _RCON[i // 4 - 1] << 24
        w.append(w[i - 4] ^ t)

    def imc(word):
        a0 = (word >> 24) & 0xFF
        a1 = (word >> 16) & 0xFF
        a2 = (word >> 8) & 0xFF
        a3 = word & 0xFF
        b0 = _gmul(a0, 14) ^ _gmul(a1, 11) ^ _gmul(a2, 13) ^ _gmul(a3, 9)
        b1 = _gmul(a0, 9) ^ _gmul(a1, 14) ^ _gmul(a2, 11) ^ _gmul(a3, 13)
        b2 = _gmul(a0, 13) ^ _gmul(a1, 9) ^ _gmul(a2, 14) ^ _gmul(a3, 11)
        b3 = _gmul(a0, 11) ^ _gmul(a1, 13) ^ _gmul(a2, 9) ^ _gmul(a3, 14)
        return (b0 << 24) | (b1 << 16) | (b2 << 8) | b3

    for i in range(4, 40):
        w[i] = imc(w[i])
    out = []
    for r in range(10, -1, -1):
        out.extend(w[4 * r:4 * r + 4])
    return out


def _dec_block(blk, rk):
    s0 = int.from_bytes(blk[0:4], "big") ^ rk[0]
    s1 = int.from_bytes(blk[4:8], "big") ^ rk[1]
    s2 = int.from_bytes(blk[8:12], "big") ^ rk[2]
    s3 = int.from_bytes(blk[12:16], "big") ^ rk[3]
    k = 4
    for _ in range(9):
        t0 = (_TD0[(s0 >> 24) & 0xFF] ^ _TD1[(s3 >> 16) & 0xFF]
              ^ _TD2[(s2 >> 8) & 0xFF] ^ _TD3[s1 & 0xFF] ^ rk[k])
        t1 = (_TD0[(s1 >> 24) & 0xFF] ^ _TD1[(s0 >> 16) & 0xFF]
              ^ _TD2[(s3 >> 8) & 0xFF] ^ _TD3[s2 & 0xFF] ^ rk[k + 1])
        t2 = (_TD0[(s2 >> 24) & 0xFF] ^ _TD1[(s1 >> 16) & 0xFF]
              ^ _TD2[(s0 >> 8) & 0xFF] ^ _TD3[s3 & 0xFF] ^ rk[k + 2])
        t3 = (_TD0[(s3 >> 24) & 0xFF] ^ _TD1[(s2 >> 16) & 0xFF]
              ^ _TD2[(s1 >> 8) & 0xFF] ^ _TD3[s0 & 0xFF] ^ rk[k + 3])
        s0, s1, s2, s3 = t0, t1, t2, t3
        k += 4
    r0 = ((_TD4[(s0 >> 24) & 0xFF] << 24) | (_TD4[(s3 >> 16) & 0xFF] << 16)
          | (_TD4[(s2 >> 8) & 0xFF] << 8) | _TD4[s1 & 0xFF]) ^ rk[40]
    r1 = ((_TD4[(s1 >> 24) & 0xFF] << 24) | (_TD4[(s0 >> 16) & 0xFF] << 16)
          | (_TD4[(s3 >> 8) & 0xFF] << 8) | _TD4[s2 & 0xFF]) ^ rk[41]
    r2 = ((_TD4[(s2 >> 24) & 0xFF] << 24) | (_TD4[(s1 >> 16) & 0xFF] << 16)
          | (_TD4[(s0 >> 8) & 0xFF] << 8) | _TD4[s3 & 0xFF]) ^ rk[42]
    r3 = ((_TD4[(s3 >> 24) & 0xFF] << 24) | (_TD4[(s2 >> 16) & 0xFF] << 16)
          | (_TD4[(s1 >> 8) & 0xFF] << 8) | _TD4[s0 & 0xFF]) ^ rk[43]
    return (r0.to_bytes(4, "big") + r1.to_bytes(4, "big")
            + r2.to_bytes(4, "big") + r3.to_bytes(4, "big"))


_RK_CACHE = {}


def aes_cbc_decrypt(data, key=AES_KEY, iv=AES_IV):
    rk = _RK_CACHE.get(key)
    if rk is None:
        rk = _expand_dec_key(key)
        _RK_CACHE[key] = rk
    n = len(data) - len(data) % 16
    out = []
    prev = iv
    for i in range(0, n, 16):
        blk = data[i:i + 16]
        dec = _dec_block(blk, rk)
        out.append(bytes(a ^ b for a, b in zip(dec, prev)))
        prev = blk
    return b"".join(out)


def _unpad(data):
    if data:
        n = data[-1]
        if 0 < n <= 16 and data[-n:] == bytes([n]) * n:
            return data[:-n]
    return data


# =============================================================================
# URL 工具
# =============================================================================
def fix_video_url(u):
    """把接口里五花八门的地址补成可请求的绝对地址
    实测三种形态：
      https://zcts.whfdr.com/videos/x/y/index2.m3u8   （详情/分集，标准）
      /zcts.whfdr.com/videos/x/y/index2.m3u8         （列表项，带前导斜杠）
      os/x/y/index2.m3u8                             （相对，剥掉 os/ 拼 CDN）
    """
    u = (u or "").strip().strip('"').strip("'")
    if not u:
        return ""
    low = u.lower()
    if low.startswith(("javascript:", "void", "#")):
        return ""
    if low.startswith("http://") or low.startswith("https://"):
        return u
    if u.startswith("//"):
        return "https:" + u
    if u.startswith("/"):
        # 前导斜杠后面直接跟了 CDN 域名的情况
        rest = u.lstrip("/")
        if rest.split("/")[0].count(".") >= 1:
            return "https://" + rest
        return VIDEO_BASE.rstrip("/") + u
    if u.startswith("os/"):
        u = u[3:]
    return VIDEO_BASE + u.lstrip("/")


def plain_img(url):
    """封面：zcimg 返回密文，同路径 zcts 返回明文，换域名即可"""
    return (url or "").strip().replace(IMG_HOST_ENC, IMG_HOST_PLAIN)


def upgrade_to_full(url):
    """试看地址 → 完整片地址
      .../dir/index2.m3u8      → .../dir/index.m3u8
      .../dir/new2_1785.m3u8   → .../dir/index.m3u8
    其它形态原样返回
    """
    u = (url or "").strip()
    if not u:
        return ""
    base, _, name = u.rpartition("/")
    if not base:
        return u
    low = name.lower()
    if low == "index.m3u8":
        return u
    if low.startswith("index2") or low.startswith("new2_"):
        return base + "/index.m3u8"
    return u


def preview_url(url):
    """完整片地址 → 试看地址（升级失败时的回退）"""
    u = (url or "").strip()
    base, _, name = u.rpartition("/")
    if name.lower() == "index.m3u8":
        return base + "/index2.m3u8"
    return u


# =============================================================================
# 内嵌 HTTP 服务：只干两件事
#   1) /play/<tok>/index.m3u8  返回改写好的清单（KEY 指向本机）
#   2) /play/<tok>/key         转发 16 字节密钥
# 为什么需要它：清单里的 KEY 是相对路径 "key.key"，直接把清单文本丢给壳没用，
# 必须有一个能解析相对路径的地址；本机服务就是那个地址。
# =============================================================================
_PLAY_TOKENS = {}
_PLAY_LOCK = threading.Lock()
_PLAY_SRV = {"sock": None, "port": 0, "starting": False}


def _play_put(token, item):
    with _PLAY_LOCK:
        _PLAY_TOKENS[token] = item
        if len(_PLAY_TOKENS) > 60:
            for k in list(_PLAY_TOKENS.keys())[:-60]:
                _PLAY_TOKENS.pop(k, None)


def _play_get(token):
    with _PLAY_LOCK:
        return _PLAY_TOKENS.get(token)


def _pick_port():
    for p in range(37910, 37990):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("0.0.0.0", p))
            s.listen(64)
            return s, p
        except Exception:
            try:
                s.close()
            except Exception:
                pass
    return None, 0


def _ensure_httpd():
    if _PLAY_SRV["sock"] is not None:
        return _PLAY_SRV["port"]
    if _PLAY_SRV["starting"]:
        for _ in range(50):
            if _PLAY_SRV["sock"] is not None:
                return _PLAY_SRV["port"]
            time.sleep(0.05)
        return _PLAY_SRV["port"]
    _PLAY_SRV["starting"] = True
    sock, port = _pick_port()
    if not sock:
        _PLAY_SRV["starting"] = False
        return 0
    _PLAY_SRV["sock"] = sock
    _PLAY_SRV["port"] = port
    _PLAY_SRV["starting"] = False

    def loop():
        while True:
            try:
                conn, _addr = sock.accept()
            except Exception:
                time.sleep(0.2)
                continue
            try:
                threading.Thread(target=_serve, args=(conn,)).start()
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass

    threading.Thread(target=loop, daemon=True).start()
    return port


def _serve(conn):
    try:
        conn.settimeout(25)
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = conn.recv(4096)
            if not chunk:
                return
            buf += chunk
            if len(buf) > 65536:
                return
        parts = buf.split(b"\r\n", 1)[0].decode("latin-1").split()
        if len(parts) < 2:
            return
        path = parts[1].split("?")[0]
        m = re.match(r"^/play/([0-9a-zA-Z_\-]+)/(.+)$", path)
        if not m:
            _reply(conn, "text/plain", b"404", 404)
            return
        token, sub = m.group(1), m.group(2)
        item = _play_get(token)
        if not item:
            _reply(conn, "text/plain", b"expired", 404)
            return
        if sub == "index.m3u8":
            _reply(conn, "application/vnd.apple.mpegurl",
                   item["text"].encode("utf-8"))
            return
        if sub == "key":
            url = item.get("key")
            data = _fetch(url, item.get("headers"), 64) if url else b""
            _reply(conn, "application/octet-stream", data, 200 if data else 502)
            return
        mm = re.match(r"^seg/(\d+)$", sub)
        if mm:
            segs = item.get("segs") or []
            i = int(mm.group(1))
            if i >= len(segs):
                _reply(conn, "text/plain", b"no seg", 404)
                return
            data = _fetch(segs[i], item.get("headers"), None)
            _reply(conn, "video/mp2t", data, 200 if data else 502)
            return
        _reply(conn, "text/plain", b"404", 404)
    except Exception:
        pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _reply(conn, ctype, body, code=200):
    head = ("HTTP/1.1 %d %s\r\nContent-Type: %s\r\nContent-Length: %d\r\n"
            "Access-Control-Allow-Origin: *\r\nConnection: close\r\n\r\n"
            % (code, "OK" if code == 200 else "Error", ctype, len(body)))
    try:
        conn.sendall(head.encode() + body)
    except Exception:
        pass


# =============================================================================
# 网关客户端：签名请求 → AES 解密 → 游客/账号登录
# 上一版就是在这一步全错：没有签名头、没有解密，所以每个接口都"成功返回空"
# =============================================================================
class _Client(object):

    def __init__(self, host=None):
        self.site = (host or SITE_HOST).rstrip("/")
        self.init_base = INIT_HOSTS[0]
        self.api = ""
        self.token = ""
        self.uid = ""
        self.token_ts = 0.0
        self.priv = ""            # guest / account / token
        self.lock = threading.Lock()

    # ---------------- 签名头 ----------------
    def _headers(self, full_path, with_token=True):
        ts = str(int(time.time()))
        h = {
            "time": ts,
            "sign": _md5(full_path + "?time=" + ts + "&" + SIGN_KEY),
            "X-App-Version": APP_VERSION,
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": UA,
            "Origin": self.site,
            "Referer": self.site + "/",
        }
        if with_token and self.token:
            h["token"] = self.token
            h["uid"] = str(self.uid)
            h["Access-Token"] = self.token
        return h

    # ---------------- 响应解密 ----------------
    @staticmethod
    def unwrap(txt):
        try:
            raw = base64.b64decode(re.sub(r"\s+", "", txt))
            plain = _unpad(aes_cbc_decrypt(raw)).decode("utf-8", "replace")
            return json.loads(plain)
        except Exception:
            try:
                return json.loads(txt)
            except Exception:
                return {"code": -1, "msg": "decrypt failed", "data": ""}

    def _post_raw(self, url, form, with_token=True, timeout=TIMEOUT):
        body = urllib.parse.urlencode(form or {}).encode("utf-8")
        path = urllib.parse.urlsplit(url).path
        req = urllib.request.Request(url, data=body, method="POST",
                                     headers=self._headers(path, with_token))
        with _open(req, timeout) as r:
            return self.unwrap(r.read().decode("utf-8", "replace"))

    # ---------------- 登录 ----------------
    def _login_token(self, token, uid):
        self.token, self.uid = token, str(uid or "")
        self.token_ts = time.time()
        self.priv = "token"
        return True

    def _login_account(self):
        if not (ACCOUNT_USER and ACCOUNT_PASS):
            return False
        for base in ([self.api] if self.api else []) + INIT_HOSTS:
            try:
                url = base.rstrip("/") + "/player/login"
                obj = self._post_raw(url, {"username": ACCOUNT_USER,
                                           "password": ACCOUNT_PASS},
                                     with_token=False, timeout=12)
                d = obj.get("data") or {}
                if obj.get("code") == 1 and d.get("token"):
                    self.token = d.get("token") or ""
                    self.uid = d.get("uid") or ""
                    self.token_ts = time.time()
                    self.priv = "account"
                    return True
            except Exception:
                continue
        return False

    def login(self, force=False):
        with self.lock:
            if not force and self.token and time.time() - self.token_ts < 1500:
                return True
            # 1) 配置里写死的 token（extend 可覆盖）
            if TOKEN and UID:
                return self._login_token(TOKEN, UID)
            # 2) 账号密码登录（长期有效，权限足够调 video_info）
            if self._login_account():
                self._save_token()
                return True
            # 3) 游客 init（免验证码）
            form = {"system": 4, "mobile_model": "Pixel 7",
                    "system_version": "13", "new_live": 1,
                    "machine_code": MACHINE_CODE}
            for base in INIT_HOSTS:
                try:
                    url = base.rstrip("/") + "/player/do_init_h5"
                    obj = self._post_raw(url, form, with_token=False, timeout=12)
                    if not isinstance(obj, dict) or obj.get("code") != 1:
                        continue
                    d = obj.get("data") or {}
                    pi = d.get("player_info") or {}
                    api = (d.get("api_url") or "").strip().rstrip("/")
                    if api and not urllib.parse.urlsplit(api).path.strip("/"):
                        api += "/api"
                    if api:
                        self.api = api
                    if pi.get("token"):
                        self.token = pi.get("token") or ""
                        self.uid = pi.get("uid") or ""
                        self.token_ts = time.time()
                        self.priv = "guest"
                        self._save_token()
                        return True
                except Exception:
                    continue
            return bool(self.token)

    # token 落盘，进程重启不用重新登录（写不进去就算了，不影响功能）
    def _save_token(self):
        if not self.token:
            return
        data = json.dumps({"token": self.token, "uid": self.uid,
                           "api": self.api, "ts": int(time.time())})
        for p in TOKEN_CACHE:
            try:
                d = os.path.dirname(p)
                if d and not os.path.isdir(d):
                    os.makedirs(d)
                with open(p, "w") as f:
                    f.write(data)
                return
            except Exception:
                continue

    def _load_token(self):
        for p in TOKEN_CACHE:
            try:
                with open(p) as f:
                    d = json.load(f)
                if d.get("token") and time.time() - float(d.get("ts") or 0) < 1500:
                    self.token = d["token"]
                    self.uid = str(d.get("uid") or "")
                    self.api = d.get("api") or ""
                    self.token_ts = float(d.get("ts") or 0)
                    self.priv = "cache"
                    return True
            except Exception:
                continue
        return False

    # ---------------- 通用接口 ----------------
    def post(self, path, form=None, retry=2):
        for attempt in range(retry + 1):
            if not self.api:
                self.login(force=attempt > 0)
            if not self.token or not self.api:
                self.login(force=attempt > 0)
            if not self.api or not self.token:
                break
            try:
                obj = self._post_raw(self.api + path, form or {})
            except Exception:
                if attempt >= retry:
                    return {}
                time.sleep(0.5)
                self.login(force=True)
                continue
            code = obj.get("code") if isinstance(obj, dict) else None
            if code == 3:
                # 身份过期 / 他处登录 → 换身份再来一次
                if attempt >= retry:
                    return obj
                self.login(force=True)
                continue
            if code == 4 and attempt < retry:
                # 签名错误，多半是时钟偏差 → 换时间戳
                time.sleep(1.0)
                continue
            return obj if isinstance(obj, dict) else {}
        return {}

    # ---------------- 清单 ----------------
    def fetch_m3u8(self, url):
        """拉清单并把 KEY / 分片转成绝对地址；失败返回空串"""
        url = fix_video_url(url)
        if not url:
            return ""
        hdr = {"User-Agent": UA, "Referer": self.site + "/"}
        txt = ""
        for _ in range(2):
            data = _fetch(url, hdr, None)
            txt = data.decode("utf-8", "replace") if data else ""
            if txt.lstrip().startswith("#EXTM3U"):
                return self._absolute(txt, url)
            time.sleep(0.3)
        return ""

    @staticmethod
    def _absolute(txt, base):
        out = []
        for line in txt.replace("\r", "").split("\n"):
            s = line.strip()
            if not s:
                continue
            if s.startswith("#"):
                s = re.sub(r'URI="([^"]+)"',
                           lambda m: 'URI="%s"' % urllib.parse.urljoin(base, m.group(1)), s)
                out.append(s)
            else:
                out.append(urllib.parse.urljoin(base, s))
        return "\n".join(out) + "\n"


# =============================================================================
# LRU 小缓存
# =============================================================================
class _Lru(object):
    def __init__(self, maxsize=128, ttl=300):
        self.maxsize = maxsize
        self.ttl = ttl
        self._d = OrderedDict()

    def get(self, key, default=None):
        it = self._d.get(key)
        if not it:
            return default
        val, ts = it
        if time.time() - ts > self.ttl:
            self._d.pop(key, None)
            return default
        self._d.move_to_end(key)
        return val

    def set(self, key, value):
        self._d[key] = (value, time.time())
        self._d.move_to_end(key)
        while len(self._d) > self.maxsize:
            self._d.popitem(last=False)


# =============================================================================
# Spider：TVBox 约定的七个方法
# =============================================================================
class Spider(_BaseSpider):

    def __init__(self):
        self._cli = None
        self._types = OrderedDict()
        self._cate2 = {}
        self._home_cache = _Lru(4, 300)
        self._detail_cache = _Lru(60, 600)
        self._play_cache = _Lru(80, 900)
        self._m3u8_cache = _Lru(80, 1200)
        self._warm_ts = 0.0
        self._live_cache = _Lru(4, 600)

    # ---------------- 生命周期 ----------------
    def getName(self):
        return PLAY_FROM

    def init(self, extend=""):
        # extend 支持 JSON：{"host":..., "token":..., "uid":..., "username":..., "password":...}
        global TOKEN, UID, ACCOUNT_USER, ACCOUNT_PASS, SITE_HOST
        ext = (extend or "").strip()
        host = SITE_HOST
        if ext:
            if ext.startswith("{"):
                try:
                    conf = json.loads(ext)
                except Exception:
                    conf = {}
                host = str(conf.get("host") or conf.get("site") or host)
                if conf.get("token"):
                    TOKEN = str(conf.get("token"))
                    UID = str(conf.get("uid") or "")
                if conf.get("username"):
                    ACCOUNT_USER = str(conf.get("username"))
                    ACCOUNT_PASS = str(conf.get("password") or "")
            elif "://" in ext:
                host = ext
        SITE_HOST = host.rstrip("/")
        cli = self._client()
        cli.site = SITE_HOST
        # 先把 token 从磁盘捡回来，省一次 init 请求
        if not cli.token:
            cli._load_token()
        try:
            if not cli.token:
                cli.login()
        except Exception:
            pass
        return self

    def isVideoFormat(self, url):
        u = (url or "").lower()
        return ".m3u8" in u or ".mp4" in u or ".ts" in u

    def manualVideoCheck(self):
        return False

    def destroy(self):
        pass

    def _client(self):
        if self._cli is None:
            self._cli = _Client(SITE_HOST)
        return self._cli

    # ---------------- 分类表 ----------------
    def _warmup(self):
        if self._types and time.time() - self._warm_ts < 1800:
            return
        types = OrderedDict([("update", "最近更新")])
        if LIVE_ON:
            types[LIVE_TYPE_ID] = LIVE_TYPE_NAME
        r = self._client().post("/video/index") or {}
        data = r.get("data") or {}
        for c in (data.get("cate_list") or []):
            cid, name = c.get("cate_id"), c.get("name")
            if cid is None or not name:
                continue
            if str(cid) in SKIP_CATES:
                continue
            types[str(cid)] = str(name)
        if len(types) > (2 if LIVE_ON else 1):
            self._types = types
            self._warm_ts = time.time()

    # ---------------- 数据映射 ----------------
    def _fmt_item(self, it):
        vid = it.get("video_id") or it.get("id")
        title = it.get("title") or it.get("video_title") or ""
        remark = (it.get("video_time") or "").strip()
        cnt = it.get("episode_count") or 0
        if cnt:
            remark = ("%d集 " % cnt) + remark
        if it.get("is_vip"):
            remark = ("VIP " + remark).strip()
        return {
            "vod_id": str(vid) if vid else "",
            "vod_name": re.sub(r"\s+", " ", str(title)).strip()[:120],
            "vod_pic": plain_img(it.get("img") or it.get("video_img") or ""),
            "vod_remarks": remark[:24],
        }

    def _fmt_list(self, items):
        out, seen = [], set()
        for it in items or []:
            if not isinstance(it, dict):
                continue
            try:
                v = self._fmt_item(it)
            except Exception:
                continue
            if not v["vod_id"] or not v["vod_name"] or v["vod_id"] in seen:
                continue
            seen.add(v["vod_id"])
            out.append(v)
        return out

    # ---------------- 首页 ----------------
    def homeContent(self, filter=None):
        try:
            self._warmup()
        except Exception:
            pass
        cls = [{"type_id": k, "type_name": v} for k, v in self._types.items()]
        out = {"class": cls}
        lst = self.homeVideoContent().get("list") or []
        if lst:
            out["list"] = lst
        return out

    def homeVideoContent(self):
        cached = self._home_cache.get("home")
        if cached:
            return {"list": cached}
        vods = []
        r = self._client().post("/video/index") or {}
        data = r.get("data") or {}
        for sec in (data.get("recommend_list") or []):
            vods.extend(sec.get("list") or [])
        for key in ("day_recommend", "h5_recommend", "ql_recommend"):
            v = data.get(key)
            if isinstance(v, list):
                vods.extend(v)
        vods = self._fmt_list(vods)[:60]
        self._home_cache.set("home", vods)
        return {"list": vods}

    # ---------------- 分类 ----------------
    def _cate2_ids(self, cid):
        """一级分类下的二级分类 id 列表；一级分类本身不能翻页，靠它轮转"""
        cid = str(cid)
        got = self._cate2.get(cid)
        if got:
            return got
        r = self._client().post("/video/cate_list",
                                {"cate_id": int(cid), "page_size": 50}) or {}
        ids = []
        for c in (((r.get("data") or {}).get("cate2_list")) or []):
            i = c.get("id") or c.get("cate2_id")
            if i:
                ids.append(str(i))
        self._cate2[cid] = ids
        return ids

    def _live_channels(self):
        cached = self._live_cache.get("live")
        if cached:
            return cached
        r = self._client().post("/live/live_index") or {}
        out = []
        for cate in (((r.get("data") or {}).get("cate")) or []):
            for ch in (cate.get("list") or []):
                vid = ch.get("video_id")
                if not vid:
                    continue
                img = ch.get("img") or ""
                # 直播地址由封面推导：zcimg→zcts、cover.jpg→index.m3u8
                play = plain_img(img)
                play = re.sub(r"/cover\d*\.(jpg|png|webp)$", "/index.m3u8", play)
                out.append({
                    "vod_id": "live_%s" % vid,
                    "vod_name": (ch.get("author") or ("频道%s" % vid))[:30],
                    "vod_pic": plain_img(img),
                    "vod_remarks": "%s人在线" % (ch.get("online_number") or 0),
                    "_play": play,
                })
        self._live_cache.set("live", out)
        return out

    def categoryContent(self, tid, pg=1, filter=None, extend=None):
        try:
            page = max(1, int(pg or 1))
        except Exception:
            page = 1
        tid = str(tid or "update").strip()
        cli = self._client()

        if tid == LIVE_TYPE_ID:
            chans = self._live_channels()
            vods = [{"vod_id": c["vod_id"], "vod_name": c["vod_name"],
                     "vod_pic": c["vod_pic"], "vod_remarks": c["vod_remarks"]}
                    for c in chans]
            return {"list": vods, "page": 1, "pagecount": 1,
                    "limit": len(vods) or 1, "total": len(vods)}

        if tid == "update":
            r = cli.post("/video/new_update_list", {"page": page}) or {}
            lst = ((r.get("data") or {}).get("list")) or []
            vods = self._fmt_list(lst)
            total = page * PAGE_SIZE if len(lst) >= PAGE_SIZE else (page - 1) * PAGE_SIZE + len(lst)
            pagecount = page + 1 if len(lst) >= PAGE_SIZE else page
            return {"list": vods, "page": page, "pagecount": max(1, pagecount),
                    "limit": PAGE_SIZE, "total": total}

        # 一级分类（cate_id）：用二级分类轮转翻页
        if tid in self._types and tid not in ("update", LIVE_TYPE_ID):
            ids = self._cate2_ids(tid)
            if ids:
                n = len(ids)
                idx = (page - 1) % n
                sub = (page - 1) // n + 1
                r = cli.post("/video/cate2_list",
                             {"cate2_id": int(ids[idx]), "page": sub}) or {}
                data = r.get("data") or {}
                vods = self._fmt_list(data.get("list") or [])
                return {"list": vods, "page": page,
                        "pagecount": max(1, n * CATE2_PAGES),
                        "limit": PAGE_SIZE,
                        "total": max(page * PAGE_SIZE, len(vods))}
            # 拿不到二级分类就退回一级列表（只有 4~5 条，聊胜于无）
            r = cli.post("/video/cate_list", {"cate_id": int(tid), "page": page}) or {}
            vods = []
            for grp in (((r.get("data") or {}).get("list")) or []):
                vods.extend(self._fmt_list(grp.get("list") or []))
            return {"list": vods, "page": page, "pagecount": page + 1,
                    "limit": PAGE_SIZE, "total": len(vods)}

        # 直接传二级分类 id：线性翻页，最省事
        total = 0
        pagecount = page + 1
        try:
            cid = int(tid)
        except Exception:
            return {"list": [], "page": page, "pagecount": 1, "limit": PAGE_SIZE, "total": 0}
        r = cli.post("/video/cate2_list", {"cate2_id": cid, "page": page}) or {}
        data = r.get("data") or {}
        vods = self._fmt_list(data.get("list") or [])
        info = data.get("cate2_info") or {}
        cnt = info.get("count")
        if isinstance(cnt, int) and cnt > 0:
            total = cnt
            pagecount = max(1, (cnt + PAGE_SIZE - 1) // PAGE_SIZE)
        else:
            pagecount = page + 1 if len(vods) >= PAGE_SIZE else page
            total = page * PAGE_SIZE
        return {"list": vods, "page": page, "pagecount": pagecount,
                "limit": PAGE_SIZE, "total": total}

    # ---------------- 详情 ----------------
    def detailContent(self, ids):
        vid = ""
        try:
            if isinstance(ids, (list, tuple)):
                vid = str(ids[0]).strip() if ids else ""
            else:
                vid = str(ids or "").strip()
        except Exception:
            vid = ""
        if not vid:
            return {"list": []}

        if vid.startswith("live_"):
            return self._live_detail(vid)

        cached = self._detail_cache.get(vid)
        if cached:
            return cached

        r = self._client().post("/video/video_info",
                                {"video_id": vid, "is_h5": 1}) or {}
        if r.get("code") != 1:
            return {"list": []}
        v = (r.get("data") or {}).get("video_info") or {}
        if not v:
            return {"list": []}

        title = str(v.get("title") or "")
        eps = v.get("episodes") or []
        parts = []
        if eps:
            for i, ep in enumerate(eps):
                url = fix_video_url(ep.get("url") or "")
                if not url:
                    continue
                if UPGRADE_FULL_PLAY:
                    url = upgrade_to_full(url)
                no = ep.get("ep_index") or (i + 1)
                name = str(ep.get("title") or "").strip()
                if title and name.startswith(title):
                    name = name[len(title):].strip()
                name = (name or ("第%02d集" % no)).replace("#", " ").replace("$", " ")
                parts.append("%s$%s" % (name[:40], url))
            remark = "共%d集" % (v.get("episode_count") or len(eps))
        else:
            url = fix_video_url(v.get("url") or "")
            if not url:
                lines = v.get("video_line") or []
                url = fix_video_url((lines[0].get("url") if lines else "") or "")
            if not url:
                return {"list": []}
            if UPGRADE_FULL_PLAY:
                url = upgrade_to_full(url)
            parts = ["正片$%s" % url]
            remark = v.get("video_time") or ""

        cate2 = v.get("cate2") or {}
        d = {
            "vod_id": vid,
            "vod_name": title[:120],
            "vod_pic": plain_img(v.get("img") or ""),
            "type_name": (cate2.get("name") if isinstance(cate2, dict) else str(cate2 or "")),
            "vod_year": "",
            "vod_area": "",
            "vod_actor": "",
            "vod_director": "",
            "vod_lang": "",
            "vod_remarks": remark,
            "vod_content": str(v.get("tags") or "暂无简介").strip(),
            "vod_play_from": PLAY_FROM,
            "vod_play_url": "#".join(parts),
        }
        out = {"list": [d]}
        self._detail_cache.set(vid, out)
        return out

    def _live_detail(self, vid):
        ch = None
        for c in self._live_channels():
            if c["vod_id"] == vid:
                ch = c
                break
        if not ch:
            # 频道列表每次请求会换序，缓存里没有就单独问一次 live_info
            num = vid.split("_", 1)[-1]
            r = self._client().post("/live/live_info", {"video_id": num}) or {}
            vi = (r.get("data") or {}).get("video_info") or {}
            if vi.get("url") or vi.get("img"):
                play = vi.get("url") or ""
                if not play:
                    play = re.sub(r"/cover\d*\.(jpg|png|webp)$", "/index.m3u8",
                                  plain_img(vi.get("img") or ""))
                ch = {"vod_id": vid, "vod_name": (vi.get("author") or ("频道%s" % num))[:30],
                      "vod_pic": plain_img(vi.get("img") or ""),
                      "vod_remarks": "%s人在线" % (vi.get("online_number") or 0),
                      "_play": play}
        if not ch or not ch.get("_play"):
            return {"list": []}
        d = {
            "vod_id": vid,
            "vod_name": ch["vod_name"],
            "vod_pic": ch["vod_pic"],
            "vod_remarks": ch["vod_remarks"],
            "vod_content": "直播频道",
            "vod_play_from": PLAY_FROM,
            "vod_play_url": "直播$%s" % ch["_play"],
        }
        return {"list": [d]}

    # ---------------- 播放 ----------------
    def playerContent(self, flag, id, vipFlags=None):
        raw = str(id or "").strip()
        if not raw:
            return {"parse": 1, "playUrl": "", "url": "", "header": {},
                    "msg": "空地址"}
        cli = self._client()
        hdr = {"User-Agent": UA, "Referer": cli.site + "/"}

        # id 可能是：完整地址 / video_id / video_id_episode_id
        url = ""
        if raw.lower().startswith("http"):
            url = fix_video_url(raw)
        else:
            vid, eid = raw, ""
            if "_" in raw and not raw.startswith("live_"):
                vid, eid = raw.split("_", 1)
            r = cli.post("/video/video_info", {"video_id": vid, "is_h5": 1}) or {}
            v = (r.get("data") or {}).get("video_info") or {}
            if eid:
                for ep in (v.get("episodes") or []):
                    if str(ep.get("episode_id")) == str(eid):
                        url = fix_video_url(ep.get("url") or "")
                        break
            if not url:
                lines = v.get("video_line") or []
                url = fix_video_url((lines[0].get("url") if lines else "") or "")
            if not url:
                url = fix_video_url(v.get("url") or "")

        if not url:
            return {"parse": 1, "playUrl": "", "url": "", "header": hdr,
                    "msg": "取不到播放地址（分集或线路接口返回空）"}

        # 试看 → 完整片；拉不到清单再退回试看
        cands = []
        if UPGRADE_FULL_PLAY:
            cands.append(upgrade_to_full(url))
        if url not in cands:
            cands.append(url)
        cands.append(preview_url(url))

        text = ""
        used = ""
        for c in cands:
            if not c:
                continue
            key = "m3u8:" + c
            got = self._m3u8_cache.get(key)
            if got is None:
                got = cli.fetch_m3u8(c) or ""
                self._m3u8_cache.set(key, got)
            if got:
                text, used = got, c
                break
        if not text:
            # 清单都拉不到：把地址原样交给壳，至少不会"暂无播放数据"
            return {"parse": 0, "playUrl": "", "url": url, "header": hdr}

        if USE_PARSE and PARSE_FLAG:
            return {"parse": 1, "jx": 0, "playUrl": PARSE_FLAG + used,
                    "url": used, "header": hdr}

        port = _ensure_httpd()
        if port:
            tok = "%x" % (abs(hash(used)) & 0x7FFFFFFF)
            key_m = re.search(r'#EXT-X-KEY[^\n]*URI="([^"]+)"', text)
            item = {
                "text": self._localize(text, tok, port),
                "key": key_m.group(1) if key_m else "",
                "segs": [l.strip() for l in text.splitlines() if l.strip().startswith("http")],
                "headers": hdr,
            }
            _play_put(tok, item)
            return {"parse": 0, "playUrl": "",
                    "url": "http://127.0.0.1:%d/play/%s/index.m3u8" % (port, tok),
                    "header": hdr}
        # 没有可用端口：把绝对地址清单整段丢给壳（部分壳支持）
        return {"parse": 0, "playUrl": "", "url": text, "header": hdr}

    @staticmethod
    def _localize(text, token, port):
        """KEY 指向本机代理；分片默认保持绝对地址直连 CDN（PROXY_SEGS 可切换）"""
        base = "http://127.0.0.1:%d/play/%s/" % (port, token)
        out, n = [], 0
        for raw in text.splitlines():
            ln = raw.strip()
            if not ln:
                continue
            if ln.startswith("#EXT-X-KEY"):
                out.append(re.sub(r'URI="[^"]+"', 'URI="%skey"' % base, ln))
            elif ln.startswith("#EXT-X-MAP"):
                out.append(ln)
            elif ln.startswith("#"):
                out.append(ln)
            else:
                if PROXY_SEGS:
                    out.append("%sseg/%d" % (base, n))
                else:
                    out.append(ln)
                n += 1
        return "\n".join(out) + "\n"

    # ---------------- 搜索 ----------------
    def searchContent(self, key, quick=False, pg="1"):
        try:
            page = max(1, int(pg or 1))
        except Exception:
            page = 1
        kw = (key or "").strip()
        if not kw:
            return {"list": [], "page": 1, "pagecount": 1, "limit": PAGE_SIZE, "total": 0}
        r = self._client().post("/video/search_list",
                                {"keyword": kw, "page": page}) or {}
        data = r.get("data") if r.get("code") == 1 else []
        lst = data if isinstance(data, list) else (data or {}).get("list") or []
        vods = self._fmt_list(lst)
        pagecount = page + 1 if len(lst) >= 10 else page
        return {"list": vods, "page": page, "pagecount": max(1, pagecount),
                "limit": PAGE_SIZE, "total": pagecount * 10}

    def searchContentPage(self, key, quick=False, pg="1"):
        return self.searchContent(key, quick, pg)

    # ---------------- 兼容壳子 ----------------
    def localProxy(self, param):
        try:
            if isinstance(param, str):
                param = dict(urllib.parse.parse_qsl(param))
            param = param or {}
            raw = (param.get("u") or param.get("url") or "").strip()
            if not raw:
                return [404, "text/plain", b""]
            txt = self._client().fetch_m3u8(raw)
            if not txt:
                return [502, "text/plain", b"manifest fetch failed"]
            return [200, "application/vnd.apple.mpegurl", txt.encode("utf-8")]
        except Exception as e:
            return [500, "text/plain", str(e).encode("utf-8")]


# =============================================================================
# 模块级入口：TVBox 直接调这些函数
# =============================================================================
_SP = None
_SP_TS = 0.0


def _inst():
    global _SP, _SP_TS
    if _SP is None or time.time() - _SP_TS > 8 * 3600:
        _SP = Spider()
        _SP_TS = time.time()
    return _SP


def init(extend=""):
    return _inst().init(extend)


def getName():
    return _inst().getName()


def homeContent(filter=None):
    return _inst().homeContent(filter)


def homeVideoContent():
    return _inst().homeVideoContent()


def categoryContent(tid, pg=1, filter=None, extend=None):
    return _inst().categoryContent(tid, pg, filter, extend)


def detailContent(ids):
    return _inst().detailContent(ids)


def playerContent(flag, id, vipFlags=None):
    return _inst().playerContent(flag, id, vipFlags)


def searchContent(key, quick=False, pg="1"):
    return _inst().searchContent(key, quick, pg)


def searchContentPage(key, quick=False, pg="1"):
    return _inst().searchContentPage(key, quick, pg)


def localProxy(param):
    return _inst().localProxy(param)


def isVideoFormat(url):
    return _inst().isVideoFormat(url)


def manualVideoCheck():
    return False


# =============================================================================
# 自测：python3 tvbox_spider_fixed.py
# =============================================================================
if __name__ == "__main__":
    sp = _inst()
    sp.init()
    print("== 身份 ==", sp._client().priv, "api:", sp._client().api)
    hc = sp.homeContent(True)
    print("== 分类 ==", [(c["type_id"], c["type_name"]) for c in hc["class"]][:8])
    print("== 首页 ==", len(hc.get("list") or []))
    for tid in ("update", "38", "live"):
        cat = sp.categoryContent(tid, 1, True, None)
        print("== 分类 %s ==" % tid, "条数", len(cat["list"]), "pagecount", cat["pagecount"])
        for v in cat["list"][:2]:
            print("   ", v["vod_id"], v["vod_name"][:26], "|", v["vod_pic"][:60])
    cat = sp.categoryContent("update", 1, True, None)
    if cat["list"]:
        vid = cat["list"][0]["vod_id"]
        d = sp.detailContent([vid])
        if d["list"]:
            v = d["list"][0]
            print("== 详情 ==", v["vod_name"][:30], "|", v["vod_play_from"],
                  "|", v["vod_play_url"][:100])
            pl = sp.playerContent(PLAY_FROM, v["vod_play_url"].split("$")[-1], None)
            print("== 播放 ==", json.dumps(pl, ensure_ascii=False)[:220])
    sr = sp.searchContent("短剧", False, "1")
    print("== 搜索 ==", len(sr["list"]), sr["list"][0]["vod_name"][:24] if sr["list"] else "")
