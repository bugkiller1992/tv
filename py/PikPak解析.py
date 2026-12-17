#!/usr/bin/python
# coding=utf-8
# PikPak解析-pikpak - PikPak 网盘（登录）+ 分享链接解析
# v1.8.46 - 2026-12-17
import hashlib
import html
import json
import os
import re
import time
from urllib.parse import quote, unquote

import requests
from base.spider import Spider

CLIENT_ID = "YUMx5nI8ZU8Ap8pm"
CLIENT_SECRET = "dbw2OtmVEeuUvIptb1Coyg"
CLIENT_VERSION = "2.0.0"
PACKAGE_NAME = "mypikpak.com"
API_HOST = "https://api-drive.mypikpak.com"
USER_HOST = "https://user.mypikpak.com"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/117.0.0.0 Safari/537.36")
SALTS = [
    "C9qPpZLN8ucRTaTiUMWYS9cQvWOE", "+r6CQVxjzJV6LCV", "F", "pFJRC",
    "9WXYIDGrwTCz2OiVlgZa90qpECPD6olt", "/750aCr4lm/Sly/c", "RB+DT/gZCrbV",
    "", "CyLsf7hdkIRxRm215hl", "7xHvLi2tOYP0Y92b", "ZGTXXxu8E/MIWaEDB+Sm/",
    "1UI3", "E7fP5Pfijd+7K+t6Tg/NhuLq0eEUVChpJSkrKxpO",
    "ihtqpG6FMt65+Xk+tWUH2", "NhXXU9rg4XXdzo7u5o",
]
AUDIO_EXTS = (".mp3", ".flac", ".ogg", ".oga", ".m4a", ".m4b", ".wav",
              ".aac", ".opus", ".wma", ".ape", ".aiff", ".aif", ".alac")
VIDEO_EXTS = (".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".ts",
              ".m2ts", ".flv", ".wmv", ".mpg", ".mpeg", ".3gp", ".rmvb",
              ".ogv", ".f4v", ".vob")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp",
              ".bmp", ".avif")
TEXT_EXTS = (".txt", ".md")


def _md5(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def _kind_of(name, drive_kind=""):
    if drive_kind == "drive#folder":
        return "folder"
    low = (name or "").lower()
    if low.endswith(AUDIO_EXTS):
        return "audio"
    if low.endswith(VIDEO_EXTS):
        return "video"
    if low.endswith(IMAGE_EXTS):
        return "image"
    if low.endswith(TEXT_EXTS):
        return "text"
    return "other"


def _size_text(n):
    try:
        n = int(n or 0)
    except Exception:
        return ""
    if n <= 0:
        return ""
    if n < 1024 * 1024:
        return "%.0f KB" % (n / 1024.0)
    if n < 1024 * 1024 * 1024:
        return "%.1f MB" % (n / 1048576.0)
    return "%.2f GB" % (n / 1073741824.0)


def _parse_share(raw):
    """分享链接/文案 -> (share_id, parent_id, pass_code)，认不出回空 id。"""
    s = (raw or "").strip()
    if not s:
        return "", "", ""
    m = re.search(r"(?:pass_code|passcode|pwd|password)=([A-Za-z0-9]{4,16})", s)
    pass_code = m.group(1) if m else ""
    if not pass_code:
        m = re.search(r"(?:提取码|密码|口令)[:：\s]*([A-Za-z0-9]{4})", s)
        pass_code = m.group(1) if m else ""
    if not pass_code:
        # 链接$$$提取码 / 链接 后面单独跟一个 4 位提取码
        m = re.search(r"\$\$\$([A-Za-z0-9]{4,16})", s)
        if not m:
            m = re.search(r"/s/[A-Za-z0-9_-]{6,64}(?:/[A-Za-z0-9_-]{6,64})?"
                          r"\s+([A-Za-z0-9]{4})(?:\s|$)", s)
        pass_code = m.group(1) if m else ""
    m = re.search(r"(?:mypikpak\.(?:com|net)|pikpak\.com)/s/([A-Za-z0-9_-]{6,64})"
                  r"(?:/([A-Za-z0-9_-]{6,64}))?", s, re.I)
    if m:
        return m.group(1), m.group(2) or "", pass_code
    bare = s.split()[0].strip() if s.split() else ""
    if re.fullmatch(r"[A-Za-z0-9_-]{6,64}", bare):
        return bare, "", pass_code
    return "", "", pass_code


class Spider(Spider):
    def __init__(self):
        super().__init__()
        self.name = "PikPak解析"
        self.username = ""
        self.password = ""
        self.share_id = ""
        self.share_parent = ""
        self.share_raw = ""
        self.pass_code = ""
        self._ext_set = False
        self.pass_code_token = ""
        self.share_title = ""
        self.captcha_token = ""
        self.access_token = ""
        self.refresh_token = ""
        self.user_id = ""
        self.device_id = _md5("rocket-pikpak-device")
        self._session = None
        self._login_error = ""
        self._login_error_ts = 0  # 登录失败时刻：60 秒内不重复打，之后可重试
        self._cache = {}  # (scope,指纹,parent) -> entries
        self.saved_shares = []  # 已保存分享链接 [{raw,title,saved}]，新在前
        self.ext_shares = []  # ext 填的分享合集 [{raw,name}]，ext 优先排前面
        self._ctx_cache = {}  # 合集 key -> 独立上下文（pass_code_token 等）
        self.stored_refresh_token = ""  # 本机保存的 refresh_token
        self.account_source = ""  # 账号来源文案用（壳里填入保存）

    def getName(self):
        return self.name

    # ---------- 状态：壳里输入保存（local KV / dict / 文件兜底） ----------
    # 不同壳的 local 契约不一样：有的给 get/set/delete KV，有的只给
    # 一个 dict（内存里，冷启动就没），有的什么都不给。账号/链接
    # 存不下来就是「填了没生效」，所以 dict 和无 local 时落文件兜底。
    def _state_file(self):
        if getattr(self, "_state_path", None):
            return self._state_path
        import os
        import tempfile
        dirs = []
        try:
            dirs.append(os.path.dirname(os.path.abspath(__file__)))
        except Exception:
            pass
        dirs.extend(["/storage/emulated/0/Download",
                     "/sdcard/Download"])
        dirs.append(tempfile.gettempdir())
        # 已有非空状态文件优先（换壳回来读旧配置，不清零）
        for d in dirs:
            path = os.path.join(d, "pikpak_state.json")
            try:
                if os.path.getsize(path) > 2:
                    self._state_path = path
                    return path
            except Exception:
                continue
        for d in dirs:
            path = os.path.join(d, "pikpak_state.json")
            try:
                with open(path, "a", encoding="utf-8"):
                    pass
                self._state_path = path
                return path
            except Exception:
                continue
        self._state_path = ""
        return ""

    def _file_state(self):
        if getattr(self, "_file_cache", None) is None:
            self._file_cache = {}
            path = self._state_file()
            if path:
                try:
                    with open(path, encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, dict):
                        self._file_cache = data
                except Exception:
                    pass
        return self._file_cache

    def _file_save(self):
        path = self._state_file()
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self._file_cache or {}, f, ensure_ascii=False)
        except Exception:
            pass

    def _kv(self):
        local = getattr(self, "local", None)
        if local is not None and hasattr(local, "get") \
                and hasattr(local, "set"):
            return local
        return None

    def _store_get(self, key):
        kv = self._kv()
        if kv is not None:
            try:
                value = kv.get(key, "") or ""
                if value:
                    return value
            except Exception:
                pass
        local = getattr(self, "local", None)
        if isinstance(local, dict) and local.get(key):
            return local[key]
        return self._file_state().get(key, "") or ""

    _CREDENTIAL_KEYS = {"pikpak_password", "pikpak_refresh_token",
                        "pikpak_access_token", "pikpak_dav_pass"}

    def _store_set(self, key, value):
        # 双写：宿主保存 + 状态文件。换壳加载/宿主保存被清时，
        # 还能从状态文件读回全部配置，不再清零。
        kv = self._kv()
        if kv is not None:
            try:
                kv.set(key, value)
            except Exception:
                pass
        local = getattr(self, "local", None)
        if isinstance(local, dict):
            local[key] = value
        self._file_state()[key] = value
        self._file_save()

    def _store_delete(self, key):
        kv = self._kv()
        if kv is not None:
            try:
                if hasattr(kv, "delete"):
                    kv.delete(key)
                else:
                    kv.set(key, "")
            except Exception:
                pass
        local = getattr(self, "local", None)
        if isinstance(local, dict):
            local.pop(key, None)
        self._file_state().pop(key, None)
        self._file_save()

    def _save_state(self):
        # 只存本机（宿主每源独立 local KV，删源连目录一起清）；
        # 凭据不打印、不进日志。pikpak_share 留当前一条兼容旧版。
        self._store_set("pikpak_share", self.share_raw)
        self._store_set("pikpak_username", self.username)
        self._store_set("pikpak_password", self.password)
        self._save_shares()

    @staticmethod
    def _share_key(sid, parent):
        # 卡片 id 只带哈希键，分享链接本身不进条目 id（不进宿主日志）
        return _md5((sid or "") + "|" + (parent or ""))[:12]

    def _load_saved_shares(self):
        self.saved_shares = []
        raw = str(self._store_get("pikpak_shares") or "")
        if raw:
            try:
                data = json.loads(raw)
            except Exception:
                data = []
            if isinstance(data, list):
                seen = set()
                for e in data:
                    if not isinstance(e, dict):
                        continue
                    link = str(e.get("raw") or "").strip()
                    sid, parent, _code = _parse_share(link)
                    if not sid:
                        continue
                    key = self._share_key(sid, parent)
                    if key in seen:
                        continue
                    seen.add(key)
                    self.saved_shares.append({
                        "raw": link,
                        "title": str(e.get("title") or ""),
                        "saved": int(e.get("saved") or 0),
                    })
        if not raw and not self.saved_shares:
            # 旧版只存一条（pikpak_share）：仅从未存过列表时迁移，
            # 别让用户丢链接；列表删空后 raw="[]"，不许复活已删记录
            legacy = str(self._store_get("pikpak_share") or "").strip()
            if legacy and _parse_share(legacy)[0]:
                self.saved_shares = [{"raw": legacy, "title": "",
                                      "saved": 0}]
                self._save_shares()
        self.saved_shares = self.saved_shares[:50]

    def _save_shares(self):
        self._store_set("pikpak_shares",
                        json.dumps(self.saved_shares[:50],
                                   ensure_ascii=False))
        self._auto_backup()

    def _auto_backup(self):
        """静默写备份文件（含配置）：壳数据被清后可自动恢复。"""
        if getattr(self, "_auto_backup_busy", False):
            return
        if not self.saved_shares and not self.username:
            return
        self._auto_backup_busy = True
        try:
            self._local_backup()
        except Exception:
            pass
        finally:
            self._auto_backup_busy = False

    def _remember_share(self, raw, title=""):
        sid, parent, _code = _parse_share(raw)
        if not sid:
            return
        key = self._share_key(sid, parent)
        old = next((e for e in self.saved_shares
                    if self._share_key(*_parse_share(e["raw"])[:2]) == key),
                   None)
        new_raw = (raw or "").strip()
        if old and _parse_share(old["raw"])[2] \
                and not _parse_share(new_raw)[2]:
            new_raw = old["raw"]  # 重加无码版不覆盖已保存的带码版
        entry = {
            "raw": new_raw,
            "title": title or (old or {}).get("title") or "",
            "saved": int(time.time()),
        }
        self.saved_shares = [entry] + [
            e for e in self.saved_shares
            if self._share_key(*_parse_share(e["raw"])[:2]) != key]
        self.saved_shares = self.saved_shares[:50]
        self._save_shares()

    def _find_saved(self, key):
        for e in self.saved_shares:
            sid, parent, _code = _parse_share(e["raw"])
            if self._share_key(sid, parent) == key:
                return e
        return None

    @staticmethod
    def _mask_sid(sid):
        sid = sid or ""
        if len(sid) <= 8:
            return sid[:2] + "…"
        return sid[:4] + "…" + sid[-4:]

    def _mask_account(self):
        u = self.username or ""
        if "@" in u:
            head, _, domain = u.partition("@")
            return (head[:1] or "*") + "***@" + domain
        if len(u) > 4:
            return u[:2] + "***" + u[-2:]
        return u[:1] + "***" if u else ""

    def _account_status_text(self):
        if not self.username and self.stored_refresh_token:
            if self.access_token:
                return "👤 已登录（refresh_token）"
            text = "👤 已填 refresh_token 未登录（打开「我的网盘」自动登录）"
            if self._login_error:
                text += "\n上次登录失败：" + self._login_error
            return text
        if self.username:
            who = self._mask_account() if self.username else "refresh_token"
            src = "（%s）" % self.account_source if self.account_source else ""
            if self.access_token:
                return "👤 已登录：%s%s" % (who, src)
            text = ("👤 已填账号未登录：%s%s"
                    "（打开「我的网盘」自动登录）" % (who, src))
            if self._login_error:
                text += "\n上次登录失败：" + self._login_error
            return text
        return "还没登录网盘（可只用分享链接，或点下面登录）"

    def _saved_label(self, entry):
        title = str(entry.get("title") or "").strip()
        if title:
            return title
        sid, _parent, _code = _parse_share(entry.get("raw") or "")
        return "分享链接 /s/" + self._mask_sid(sid)

    def _reset_session(self):
        self.captcha_token = ""
        self.access_token = ""
        self.refresh_token = ""
        self.pass_code_token = ""
        self.user_id = ""
        self._login_error = ""
        self._login_error_ts = 0
        self._cache = {}

    def _apply_share(self, raw, code_override="", remember=True):
        sid, parent, code = _parse_share(raw)
        if not sid:
            return False
        code = (code_override or "").strip() or code
        self.share_id, self.share_parent, self.pass_code = sid, parent, code
        if code:
            # 保存成带提取码的标准链接，下次从「我的分享」打开不用重填
            self.share_raw = "https://mypikpak.com/s/" + sid
            if parent:
                self.share_raw += "/" + parent
            self.share_raw += "?pass_code=" + code
        else:
            self.share_raw = (raw or "").strip()
        self.pass_code_token = ""
        self._cache = {k: v for k, v in self._cache.items()
                       if k[0] != "share"}
        if remember:
            self._remember_share(self.share_raw)
        return True

    def _add_share_flow(self, raw, code_override=""):
        """添加分享链接（壳里添加/搜索框粘贴共用）：
        重复的不重复添加并提示，补码的更新，直接打开合集。
        回 list items；认不出链接回 None。"""
        sid, parent, code = _parse_share(raw)
        if not sid:
            return None
        code = (code_override or "").strip() or code
        key = self._share_key(sid, parent)
        self._refresh_saved()
        existing = self._find_saved(key)
        if existing is not None:
            index = self.saved_shares.index(existing) + 1
            if code and not _parse_share(existing["raw"])[2]:
                # 已有但没码，这次带码：补码更新，不新增一条
                self._apply_share(raw, code)
                self._save_state()
                return [self._info_item(
                    "这条已在「我的分享」第 %d 条，已补上提取码"
                    % index)] + self._scope_page("col:" + key, "")["list"]
            self._apply_share(existing["raw"], remember=False)
            return [self._info_item(
                "这条分享已经添加过了（「我的分享」第 %d 条），"
                "没有重复添加" % index)] \
                + self._scope_page("col:" + key, "")["list"]
        ext_entry = next(
            (e for e in self.ext_shares
             if self._share_key(*_parse_share(e["raw"])[:2]) == key), None)
        if ext_entry is not None and not (
                code and not _parse_share(ext_entry["raw"])[2]):
            self._apply_share(ext_entry["raw"], remember=False)
            return [self._info_item(
                "ext 里已经有这条分享，没有重复添加")] \
                + self._scope_page("col:" + key, "")["list"]
        self._apply_share(raw, code)
        self._save_state()
        return self._scope_page("col:" + key, "")["list"]

    def _apply_account(self, username, password):
        self.username = (username or "").strip()
        self.password = password or ""
        if self.username:
            self.device_id = _md5("rocket-pikpak-" + self.username)
        # 脚本内换了账号：旧账号的 refresh_token 作废，别串号登录
        self.stored_refresh_token = ""
        self._store_delete("pikpak_refresh_token")
        self._store_delete("pikpak_refresh_user")
        self._store_delete("pikpak_access_token")
        self._store_delete("pikpak_access_expiry")
        self.account_source = "本机保存"
        self._reset_session()

    @staticmethod
    def _ext_share_entries(value, pass_code=""):
        """ext 的 share/shares -> [{raw,name}]，认不出的条目丢弃。"""
        out = []
        if isinstance(value, str):
            # 一条字符串里可贴多条链接（换行/空格/$$$ 分隔）
            links = re.findall(
                r"https?://(?:mypikpak\.(?:com|net)|pikpak\.com)/s/"
                r"[A-Za-z0-9_-]{6,64}(?:/[A-Za-z0-9_-]{6,64})?"
                r"(?:\?[^\s|]*)?", value, re.I)
            if links:
                for link in links:
                    out.append({"raw": link, "name": ""})
            elif _parse_share(value)[0]:
                out.append({"raw": value.strip(), "name": ""})
        elif isinstance(value, list):
            for e in value:
                if isinstance(e, str):
                    out.extend(Spider._ext_share_entries(e))
                elif isinstance(e, dict):
                    link = str(e.get("url") or e.get("share")
                               or e.get("link") or "").strip()
                    code = str(e.get("pass_code") or e.get("code") or "")
                    if link and code and "pass_code=" not in link:
                        link += ("&" if "?" in link else "?") \
                            + "pass_code=" + code
                    if _parse_share(link)[0]:
                        out.append({
                            "raw": link,
                            "name": str(e.get("name") or e.get("title")
                                        or "").strip(),
                        })
        if pass_code:
            for e in out:
                if "pass_code=" not in e["raw"] \
                        and not _parse_share(e["raw"])[2]:
                    e["raw"] += ("&" if "?" in e["raw"] else "?") \
                        + "pass_code=" + pass_code
        return out

    @classmethod
    def _parse_ext(cls, ext):
        """ext 只认分享链接 -> [{raw,name}]；认不出回空列表。
        账号不在 ext 里填，ext 里写了账号字段也忽略。"""
        text = (ext or "").strip()
        if not text:
            return []
        for candidate in (text, unquote(text)):
            if candidate.startswith(("{", "[")):
                try:
                    data = json.loads(candidate)
                except Exception:
                    data = None
                if isinstance(data, list):
                    return cls._ext_share_entries(data)
                if isinstance(data, dict):
                    shares = []
                    for key in ("shares", "share_urls", "links"):
                        if data.get(key):
                            shares.extend(
                                cls._ext_share_entries(data.get(key)))
                    single = data.get("share") or data.get("share_url") \
                        or data.get("url")
                    if single:
                        shares.extend(cls._ext_share_entries(
                            single, str(data.get("pass_code") or "")))
                    return shares
        return cls._ext_share_entries(text)

    _EXT_CONFIG_MAP = {
        "username": "pikpak_username", "password": "pikpak_password",
        "refresh_token": "pikpak_refresh_token",
        "dav_user": "pikpak_dav_user", "dav_pass": "pikpak_dav_pass",
        "dav_path": "pikpak_dav_path",
        "backup_path": "pikpak_backup_path",
    }

    _CONFIG_PLACEHOLDERS = {
        "PikPak账号邮箱", "PikPak密码（或只填 refresh_token）",
        "坚果云账号邮箱", "坚果云应用密码",
    }

    def _apply_external_config(self, cfg, source="ext"):
        """ext/本地配置文件里的配置。

        按来源记指纹：内容没变时只补本机缺的，不覆盖壳里
        弹窗改的配置；内容变了（用户改了 ext 或配置文件）
        就以新内容为准覆盖，否则改密码永远不生效。
        模板占位文字不当真凭据。"""
        if not isinstance(cfg, dict):
            return
        values = {}
        for field in self._EXT_CONFIG_MAP:
            value = str(cfg.get(field) or "").strip()
            if value and value not in self._CONFIG_PLACEHOLDERS:
                values[field] = value
        if not values:
            return
        fingerprint = _md5(json.dumps(values, sort_keys=True,
                                      ensure_ascii=False))
        hash_key = "pikpak_%s_config_hash" % source
        changed = str(self._store_get(hash_key) or "") != fingerprint
        account_changed = False
        for field, key in self._EXT_CONFIG_MAP.items():
            value = values.get(field, "")
            if not value:
                continue
            current = str(self._store_get(key) or "")
            if current == value:
                continue
            if current and not changed:
                continue  # 没改过 ext/文件：壳里设的优先
            self._store_set(key, value)
            if key in ("pikpak_username", "pikpak_password"):
                account_changed = True
            if key == "pikpak_refresh_token":
                self._store_set("pikpak_refresh_user",
                                values.get("username", ""))
        if account_changed and "refresh_token" not in values:
            # 账号/密码换了：旧账号的令牌作废，别串号登录
            self._store_delete("pikpak_refresh_token")
            self._store_delete("pikpak_refresh_user")
            self._store_delete("pikpak_access_token")
            self._store_delete("pikpak_access_expiry")
        if changed:
            self._store_set(hash_key, fingerprint)

    def _load_local_config_file(self):
        """读 Download/pikpak_config.json（不弹窗的壳改这个文件）。"""
        import os
        for folder in ("/storage/emulated/0/Download",
                       "/sdcard/Download"):
            path = os.path.join(folder, "pikpak_config.json")
            try:
                with open(path, encoding="utf-8") as f:
                    cfg = json.loads(f.read())
                self._apply_external_config(cfg, source="file")
                return
            except Exception:
                continue

    def init(self, extend=""):
        if isinstance(extend, (dict, list)):
            # 配置里 ext 写成 JSON 对象时宿主可能直接传对象进来
            extend = json.dumps(extend, ensure_ascii=False)
        ext = (extend or "").strip()
        self._load_local_config_file()
        if ext.startswith("{"):
            try:
                self._apply_external_config(json.loads(ext))
            except Exception:
                pass
        self._load_saved_shares()
        # 账号只认壳里填入保存的那份，ext 有没有链接都不影响读账号
        # （旧版 ext 非空就整份跳过本机保存，壳里填的账号读不出来，
        # 这就是「填了账号还是未登录」的根源）
        self.username = str(self._store_get("pikpak_username") or "").strip()
        self.password = str(self._store_get("pikpak_password") or "")
        self.account_source = "本机保存" if self.username else ""
        # 本机 refresh_token 只认保存它的那个账号
        self.stored_refresh_token = ""
        refresh_user = str(self._store_get("pikpak_refresh_user") or "")
        if not self.username or refresh_user == self.username:
            self.stored_refresh_token = str(
                self._store_get("pikpak_refresh_token") or "")
            # 未过期的 access_token 直接用，冷启动不再刷令牌/登录
            try:
                expiry = int(self._store_get("pikpak_access_expiry")
                             or 0)
            except Exception:
                expiry = 0
            if expiry > int(time.time()) + 300:
                self.access_token = str(
                    self._store_get("pikpak_access_token") or "")
                self.refresh_token = self.stored_refresh_token
        # ext 只用于分享链接（可多条，每条一个合集文件夹）
        self.ext_shares = self._parse_ext(ext)
        self._ext_set = bool(self.ext_shares)
        stored_raw = str(self._store_get("pikpak_share") or "")
        if not _parse_share(stored_raw)[0] and self.saved_shares:
            stored_raw = self.saved_shares[0]["raw"]
        raw = self.ext_shares[0]["raw"] if self.ext_shares else stored_raw
        if raw:
            self.share_id, self.share_parent, self.pass_code = \
                _parse_share(raw)
            self.share_raw = raw
        if not self.saved_shares and not self.username:
            self._auto_restore()
        if self.username:
            # 设备号跟账号走（只取 md5，不落明文）；后缀可轮换
            suffix = str(self._store_get("pikpak_device_suffix") or "")
            self.device_id = _md5("rocket-pikpak-" + self.username
                                  + ("-" + suffix if suffix else ""))
        return True

    def isVideoFormat(self, url):
        low = (url or "").lower()
        return any(e in low for e in VIDEO_EXTS + AUDIO_EXTS + (".m3u8",))

    def manualVideoCheck(self):
        return False

    # ---------- HTTP 基础 ----------
    def _sess(self):
        if self._session is None:
            self._session = requests.Session()
            adapter = requests.adapters.HTTPAdapter(
                pool_connections=32, pool_maxsize=32)
            self._session.mount("https://", adapter)
            self._session.mount("http://", adapter)
        return self._session

    def _headers(self, auth=False):
        h = {
            "User-Agent": UA,
            "X-Client-ID": CLIENT_ID,
            "X-Device-ID": self.device_id,
            "X-Captcha-Token": self.captcha_token,
            "Accept": "application/json",
        }
        if auth and self.access_token:
            h["Authorization"] = "Bearer " + self.access_token
        return h

    def _req(self, method, url, body=None, auth=False):
        """回 (json_dict, error_text)。错误只带服务端原话，不带凭据。"""
        try:
            resp = self._sess().request(
                method, url, json=body, headers=self._headers(auth),
                timeout=25)
        except Exception as e:
            return None, "连不上 PikPak（%s），开 VPN 或选个节点再试" % type(e).__name__
        try:
            data = resp.json()
        except Exception:
            return None, "PikPak 回了认不出的数据（HTTP %d）" % resp.status_code
        return data, ""

    def _captcha_sign(self, ts):
        cur = CLIENT_ID + CLIENT_VERSION + PACKAGE_NAME + self.device_id + str(ts)
        for salt in SALTS:
            cur = _md5(cur + salt)
        return "1." + cur

    def _refresh_captcha(self, action, meta_extra=None):
        # 主域名拿不到令牌时换 .net 域名重试一次（清旧令牌、新时间戳）
        err = self._captcha_init(USER_HOST, action, meta_extra)
        if not err:
            return ""
        alt = ("https://user.mypikpak.net"
               if USER_HOST.endswith(".com")
               else "https://user.mypikpak.com")
        self.captcha_token = ""
        alt_err = self._captcha_init(alt, action, meta_extra)
        if not alt_err:
            return ""
        if action == "POST:/v1/auth/signin":
            # 设备标识可能被风控标记：换一个新标识再试一次
            suffix = _md5(str(time.time()) + self.username)[:8]
            self._store_set("pikpak_device_suffix", suffix)
            self.device_id = _md5("rocket-pikpak-" + self.username
                                  + "-" + suffix)
            self.captcha_token = ""
            if not self._captcha_init(USER_HOST, action, meta_extra):
                return ""
        return err

    def _captcha_init(self, host, action, meta_extra=None):
        ts = int(time.time() * 1000)
        meta = {
            "client_version": CLIENT_VERSION,
            "package_name": PACKAGE_NAME,
            "user_id": self.user_id or "",
            "timestamp": str(ts),
            "captcha_sign": self._captcha_sign(ts),
        }
        if meta_extra:
            meta = dict(meta_extra)
            # 重试时时间戳与签名必须刷新，旧的会被拒
            meta["timestamp"] = str(ts)
            meta["captcha_sign"] = self._captcha_sign(ts)
        body = {
            "action": action,
            "captcha_token": self.captcha_token,
            "client_id": CLIENT_ID,
            "device_id": self.device_id,
            "meta": meta,
            "redirect_uri": "",
        }
        data, err = self._req(
            "POST", host + "/v1/shield/captcha/init?client_id=" + CLIENT_ID,
            body)
        if err:
            return err
        token = (data or {}).get("captcha_token") or ""
        if not token:
            if (data or {}).get("url"):
                return "PikPak 要求人机验证，这次被拦。换个节点或稍后再试"
            return "PikPak 没发验证令牌（error_code %s）：%s" % (
                (data or {}).get("error_code"), self._err_text(data))
        self.captcha_token = token
        return ""

    def _err_text(self, data):
        if not isinstance(data, dict):
            return "未知原因"
        text = str(data.get("error_description") or data.get("error")
                   or "未知原因")
        # 服务端错误可能回显账号标识，一律脱敏，凭据不进界面与日志
        for secret in (self.username, self.password):
            if secret:
                text = text.replace(secret, "***")
        return text[:200]

    def _authed_get(self, url, action, auth=False):
        """带 captcha 的 GET：error_code 9 刷令牌重试一次，10 明说频繁。"""
        if not self.captcha_token:
            err = self._refresh_captcha(action)
            if err:
                return None, err
        data, err = self._req("GET", url, auth=auth)
        if err:
            return None, err
        code = (data or {}).get("error_code") or 0
        if code == 9:
            err = self._refresh_captcha(action)
            if err:
                return None, err
            data, err = self._req("GET", url, auth=auth)
            if err:
                return None, err
            code = (data or {}).get("error_code") or 0
        if code == 10:
            return None, "PikPak 说操作太频繁，稍等一会儿再试"
        if code:
            return None, "PikPak 拒绝了这次请求：" + self._err_text(data)
        return data, ""

    # ---------- 登录 ----------
    def _login_failed(self, err):
        self._login_error = err
        self._login_error_ts = int(time.time())
        return err

    def _login_ok(self, data):
        self.access_token = (data or {}).get("access_token") or ""
        self.refresh_token = (data or {}).get("refresh_token") \
            or self.refresh_token
        self.user_id = str((data or {}).get("sub") or self.user_id)
        if not self.access_token:
            return self._login_failed("登录失败：PikPak 没回登录令牌")
        self._login_error = ""
        self._login_error_ts = 0
        # refresh_token 存本机（绑定账号）：下次冷启动直接刷新登录，
        # 不用再走密码+captcha，也少触发风控
        if self.refresh_token and self.username:
            self.stored_refresh_token = self.refresh_token
            self._store_set("pikpak_refresh_token", self.refresh_token)
            self._store_set("pikpak_refresh_user", self.username)
        try:
            expires_in = int((data or {}).get("expires_in") or 3600)
        except Exception:
            expires_in = 3600
        self._store_set("pikpak_access_token", self.access_token)
        self._store_set("pikpak_access_expiry",
                        str(int(time.time()) + max(expires_in, 600)))
        return ""

    def _token_refresh(self, refresh_token):
        """用 refresh_token 换 access_token；回 (data, error)。"""
        # 网页客户端是公开客户端，刷新不带 client_secret，
        # 带了会被服务端以 error_code 7 拒绝
        body = {
            "client_id": CLIENT_ID,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        }
        data, err = self._req(
            "POST", USER_HOST + "/v1/auth/token?client_id=" + CLIENT_ID, body)
        if err:
            return None, err
        if (data or {}).get("error_code"):
            return None, ("refresh_token 刷新被拒（error_code %s）：%s"
                          % (data.get("error_code"),
                             self._err_text(data)))
        return data, ""

    def _signin_once(self):
        """一次密码登录；回 (data, error, 是否captcha被拒)。"""
        # 登录 captcha 的 meta 带账号标识（邮箱/手机号/用户名三选一）
        if re.fullmatch(r"\w+([-+.]\w+)*@\w+([-.]\w+)*\.\w+([-.]\w+)*",
                        self.username):
            meta = {"email": self.username}
        elif 11 <= len(self.username) <= 18 and self.username.replace("+", "").isdigit():
            meta = {"phone_number": self.username}
        else:
            meta = {"username": self.username}
        ts = int(time.time() * 1000)
        meta.update({
            "client_version": CLIENT_VERSION,
            "package_name": PACKAGE_NAME,
            "user_id": "",
            "timestamp": str(ts),
            "captcha_sign": self._captcha_sign(ts),
        })
        err = self._refresh_captcha("POST:/v1/auth/signin", meta_extra=meta)
        if err:
            return None, err, False
        body = {
            "captcha_token": self.captcha_token,
            "client_id": CLIENT_ID,
            "client_secret": CLIENT_SECRET,
            "username": self.username,
            "password": self.password,
        }
        data, err = self._req(
            "POST", USER_HOST + "/v1/auth/signin?client_id=" + CLIENT_ID, body)
        if err:
            return None, err, False
        if (data or {}).get("error_code"):
            # 只说归类后的原因：服务端原文是调试转储且可能回显账号，
            # 不原样上屏、不回显密码
            raw = self._err_text(data).lower()
            code = (data or {}).get("error_code")
            if code == 9 or "captcha" in raw:
                return None, "captcha", True
            if "review" in raw or "verify" in raw:
                why = "PikPak 要求人机验证或触发风控，换个节点/网络或稍后再试"
            elif "password" in raw or "credential" in raw or "invalid" in raw:
                why = "账号或密码不对，点「设置」重填"
            elif "not found" in raw or "not exist" in raw:
                why = "账号不存在，点「设置」核对账号"
            else:
                why = "PikPak 拒绝登录（error_code %s）" % code
            return None, "登录失败：" + why, False
        return data, "", False

    def _login(self):
        if self.access_token:
            return ""
        # 失败不永久缓存：60 秒内不重复打（防频繁风控），之后可重试
        if self._login_error and \
                int(time.time()) - self._login_error_ts < 60:
            return self._login_error
        # refresh_token 优先：绕开密码登录风控。刷新失败保留
        # 令牌（可能只是网页会话轮换/临时拒绝），报错写明原因，
        # 不被后面密码登录的风控提示盖住。
        token_err = ""
        if self.stored_refresh_token:
            data, err = self._token_refresh(self.stored_refresh_token)
            if not err:
                self.refresh_token = self.stored_refresh_token
                return self._login_ok(data)
            token_err = err
        if not self.username or not self.password:
            if token_err:
                return self._login_failed(
                    "登录失败：" + token_err
                    + "。令牌要在无痕窗口登录后取、取完关窗，"
                    "网页会话继续用会轮换令牌使复制的失效")
            return self._login_failed(
                "还没登录：点「设置」->「登录/换账号网盘」"
                "填账号密码，或贴分享链接看分享")
        data, err, captcha_rejected = self._signin_once()
        if captcha_rejected:
            # captcha 令牌被拒：刷一个新令牌再试一次（旧版直接判死）
            self.captcha_token = ""
            data, err, captcha_rejected = self._signin_once()
            if captcha_rejected:
                err = ("登录失败：PikPak 要求人机验证或触发风控，"
                       "换个节点/网络或稍后再试")
        if err:
            if token_err:
                err = ("refresh_token 刷新失败（%s）；"
                       "密码登录也失败：%s" % (token_err, err))
            return self._login_failed(err)
        return self._login_ok(data)

    def _refresh_access(self):
        if not self.refresh_token:
            self.access_token = ""
            self._login_error = ""
            self._login_error_ts = 0
            return self._login()
        data, err = self._token_refresh(self.refresh_token)
        if err:
            self.access_token = ""
            self.refresh_token = ""
            self._login_error = ""
            self._login_error_ts = 0
            return self._login()
        return self._login_ok(data)

    # ---------- 列表 ----------
    @staticmethod
    def _entries(files):
        out = []
        for f in files or []:
            fid = str(f.get("id") or "")
            name = str(f.get("name") or "")
            if not fid or not name:
                continue
            out.append({
                "id": fid,
                "name": name,
                "kind": _kind_of(name, str(f.get("kind") or "")),
                "size": f.get("size") or 0,
                "thumb": str(f.get("thumbnail_link") or ""),
            })
        out.sort(key=lambda e: (0 if e["kind"] == "folder" else 1,
                                e["name"].lower()))
        return out

    def _list_drive(self, parent_id):
        err = self._login()
        if err:
            return None, err
        entries = []
        page_token = ""
        for _ in range(10):
            q = ("parent_id=%s&thumbnail_size=SIZE_LARGE&with_audit=true"
                 "&limit=100&filters=%s&page_token=%s" % (
                     quote(parent_id, safe=""),
                     quote('{"phase":{"eq":"PHASE_TYPE_COMPLETE"},'
                           '"trashed":{"eq":false}}', safe=""),
                     quote(page_token, safe="")))
            data, err = self._authed_get(
                API_HOST + "/drive/v1/files?" + q, "GET:/drive/v1/files",
                auth=True)
            if err:
                return None, err
            if (data or {}).get("error_code") in (4121, 4122, 16):
                err = self._refresh_access()
                if err:
                    return None, err
                continue
            entries.extend(self._entries((data or {}).get("files")))
            page_token = str((data or {}).get("next_page_token") or "")
            if not page_token:
                break
        return entries, ""

    def _share_status_error(self, data):
        status = str((data or {}).get("share_status") or "")
        text = str((data or {}).get("share_status_text") or "")
        if status in ("OK", ""):
            return ""
        known = {
            "NOT_FOUND": "这个分享不存在或已被删除，检查链接是不是贴全了",
            "PASS_CODE_EMPTY": "这个分享要提取码：点下面「编辑这条」"
                               "补上提取码就能打开",
            "PASS_CODE_ERROR": "提取码不对：点下面「编辑这条」"
                               "核对提取码再填",
            "EXPIRED": "这个分享已过期，让分享的人重新发一条",
            "SHARE_EXPIRED": "这个分享已过期，让分享的人重新发一条",
            "DELETED": "这个分享已被删除",
            "SHARE_DELETED": "这个分享已被删除",
            "FORBIDDEN": "这个分享被 PikPak 限制访问，免登录解析不了",
            "BANNED": "这个分享被 PikPak 限制访问，免登录解析不了",
        }
        if status in known:
            return known[status]
        return "PikPak 回了状态 %s%s，这个分享现在解析不了" % (
            status, "（%s）" % text if text else "")

    def _share_ctx(self, raw):
        """一条分享链接的独立上下文（合集文件夹各一份，互不串扰）。"""
        sid, parent, code = _parse_share(raw)
        key = self._share_key(sid, parent)
        ctx = self._ctx_cache.get(key)
        if ctx is None:
            ctx = {"key": key, "sid": sid, "parent": parent, "code": code,
                   "pass_code_token": "", "title": ""}
            self._ctx_cache[key] = ctx
        elif code and code != ctx["code"]:
            ctx["code"] = code
            ctx["pass_code_token"] = ""
        return ctx

    def _current_ctx(self):
        ctx = self._share_ctx(self.share_raw) if self.share_raw else {
            "key": "", "sid": self.share_id, "parent": self.share_parent,
            "code": self.pass_code, "pass_code_token": self.pass_code_token,
            "title": self.share_title}
        if self.pass_code_token and not ctx["pass_code_token"]:
            ctx["pass_code_token"] = self.pass_code_token
        return ctx

    def _open_share_ctx(self, ctx):
        """打开分享拿 pass_code_token 与标题；回 (根目录 entries, error)。"""
        if not ctx["code"]:
            coll = self._resolve_collection(ctx["key"])
            if coll:
                code = _parse_share(coll["raw"])[2]
                if code:
                    ctx["code"] = code
                    ctx["pass_code_token"] = ""
        if not ctx["sid"]:
            return None, ("还没填分享链接：点「点这里填分享链接/登录」"
                          "粘贴，或去搜索框直接粘贴分享链接")
        q = ("share_id=%s&pass_code=%s&thumbnail_size=SIZE_LARGE&limit=100"
             % (quote(ctx["sid"], safe=""), quote(ctx["code"], safe="")))
        data, err = self._authed_get(
            API_HOST + "/drive/v1/share?" + q, "GET:/drive/v1/share")
        if err:
            return None, err
        err = self._share_status_error(data)
        if err:
            return None, err
        if (data or {}).get("pass_code_token"):
            ctx["pass_code_token"] = str(data["pass_code_token"])
        ctx["title"] = str((data or {}).get("title") or "") or "PikPak 分享"
        if ctx["title"] != "PikPak 分享":
            # 标题记住：已保存链接写回列表，ext 合集存本机标题表，
            # 下次冷启动文件夹直接显示真名
            for e in self.saved_shares:
                if self._share_key(*_parse_share(e["raw"])[:2]) == ctx["key"] \
                        and e.get("title") != ctx["title"]:
                    e["title"] = ctx["title"]
                    self._save_shares()
                    break
            self._remember_ext_title(ctx["key"], ctx["title"])
        return self._entries((data or {}).get("files")), ""

    def _list_share_ctx(self, ctx, parent_id):
        if not parent_id:
            entries, err = self._open_share_ctx(ctx)
            if err:
                return None, err
            if ctx["parent"]:
                deeper, err = self._list_share_detail(ctx, ctx["parent"])
                if err:
                    # 链接第二段不是有效子文件夹（部分分享链接带
                    # 这种尾巴）：回退根目录，别整条打不开
                    ctx["parent"] = ""
                else:
                    entries = deeper
            # 层级优化：根目录只有一个文件夹包裹（合集常见）时自动
            # 穿透，点开合集直接出文件，少点一层；最多穿 3 层
            for _ in range(3):
                if len(entries) != 1 or entries[0]["kind"] != "folder":
                    break
                deeper, err = self._list_share_detail(ctx, entries[0]["id"])
                if err or not deeper:
                    break
                entries = deeper
            return entries, ""
        return self._list_share_detail(ctx, parent_id)

    def _list_share_detail(self, ctx, parent_id):
        if not ctx["pass_code_token"]:
            _, err = self._open_share_ctx(ctx)
            if err:
                return None, err
        entries = []
        page_token = ""
        for _ in range(10):
            q = ("parent_id=%s&share_id=%s&thumbnail_size=SIZE_LARGE"
                 "&with_audit=true&limit=100&filters=%s&page_token=%s"
                 "&pass_code_token=%s" % (
                     quote(parent_id, safe=""),
                     quote(ctx["sid"], safe=""),
                     quote('{"phase":{"eq":"PHASE_TYPE_COMPLETE"},'
                           '"trashed":{"eq":false}}', safe=""),
                     quote(page_token, safe=""),
                     quote(ctx["pass_code_token"], safe="")))
            data, err = self._authed_get(
                API_HOST + "/drive/v1/share/detail?" + q,
                "GET:/drive/v1/share/detail")
            if err:
                return None, err
            err = self._share_status_error(data)
            if err:
                return None, err
            if (data or {}).get("pass_code_token"):
                ctx["pass_code_token"] = str(data["pass_code_token"])
            entries.extend(self._entries((data or {}).get("files")))
            page_token = str((data or {}).get("next_page_token") or "")
            if not page_token:
                break
        return entries, ""

    def _open_share(self):
        ctx = self._current_ctx()
        entries, err = self._open_share_ctx(ctx)
        self.pass_code_token = ctx["pass_code_token"]
        self.share_title = ctx["title"]
        return entries, err

    def _list_share(self, parent_id):
        ctx = self._current_ctx()
        entries, err = self._list_share_ctx(ctx, parent_id)
        self.pass_code_token = ctx["pass_code_token"]
        if ctx["title"]:
            self.share_title = ctx["title"]
        return entries, err

    # ---------- 分享合集（每条链接一个独立文件夹） ----------
    def _ext_titles(self):
        raw = str(self._store_get("pikpak_ext_titles") or "")
        try:
            data = json.loads(raw) if raw else {}
        except Exception:
            data = {}
        return data if isinstance(data, dict) else {}

    def _remember_ext_title(self, key, title):
        if not key or not title:
            return
        titles = self._ext_titles()
        if titles.get(key) != title:
            titles[key] = title
            self._store_set("pikpak_ext_titles",
                            json.dumps(titles, ensure_ascii=False))

    def _refresh_saved(self):
        # 渲染前从本机保存重读：宿主可能多实例并存，
        # 另一个实例删的记录这边不能还显示
        self._load_saved_shares()

    def _collections(self):
        """全部合集：ext 的排前面，已保存的补后面，去重。
        调用前先 _refresh_saved 的入口：homeContent/分类渲染。
        同一链接 ext 没填提取码、已保存的补了码时，用带码的那份，
        不然编辑补码会被 ext 的无码版盖住、怎么改都打不开。"""
        out = []
        by_key = {}
        ext_titles = self._ext_titles()
        candidates = []
        for e in self.ext_shares:
            candidates.append((e["raw"], "ext", e.get("name") or ""))
        for e in self.saved_shares:
            candidates.append((e["raw"], "saved", e.get("title") or ""))
        for raw, source, name in candidates:
            sid, parent, code = _parse_share(raw)
            if not sid:
                continue
            key = self._share_key(sid, parent)
            ctx = self._ctx_cache.get(key) or {}
            entry = {
                "key": key, "raw": raw, "source": source,
                "name": name or ctx.get("title")
                or ext_titles.get(key) or "",
            }
            old = by_key.get(key)
            if old is None:
                by_key[key] = entry
                out.append(entry)
            elif code and not _parse_share(old["raw"])[2]:
                # 后来的这份带提取码、已有的没码：换成带码的（位置不变）
                entry["name"] = old["name"] or entry["name"]
                out[out.index(old)] = entry
                by_key[key] = entry
            elif not old["name"] and entry["name"]:
                old["name"] = entry["name"]
        return out

    def _coll_fp(self, key):
        """合集内容指纹：编辑补码后指纹变，宿主列表缓存不会串旧页。"""
        coll = self._resolve_collection(key)
        return _md5(coll["raw"])[:6] if coll else ""

    def _resolve_collection(self, key):
        for c in self._collections():
            if c["key"] == key:
                return c
        # 壳推送的单条链接：不在 ext/已保存里，靠本机存的
        # 最近一条推送链接解析（不进「我的分享」）
        for h in self._push_history():
            sid, parent, _code = _parse_share(h["raw"])
            if sid and self._share_key(sid, parent) == key:
                return {"key": key, "raw": h["raw"],
                        "source": "push", "name": h.get("title") or ""}
        return None

    def _collection_items(self):
        """「分享合集」分类：每条合集一个独立文件夹。"""
        self._refresh_saved()
        items = []
        for c in self._collections():
            sid, _parent, code = _parse_share(c["raw"])
            name = c["name"] or ("分享合集 /s/" + self._mask_sid(sid))
            items.append({
                "vod_id": "col|%s||%s" % (c["key"], _md5(c["raw"])[:6]),
                "vod_name": name,
                "vod_pic": "",
                "vod_remarks": "分享合集 · %s%s" % (
                    "ext" if c["source"] == "ext" else "已保存",
                    " · 有提取码" if code else ""),
                "vod_tag": "folder",
            })
        if not items:
            items = [self._info_item(
                "还没有分享合集：在 ext 里贴分享链接（可多条），"
                "或去「我的分享」添加")]
        return items

    def _scope_fp(self, scope):
        if scope == "share":
            return self.share_id
        if scope.startswith("col:"):
            return scope[4:]
        return _md5(self.username)[:8] if self.username else ""

    def _list(self, scope, parent_id):
        key = (scope, self._scope_fp(scope), parent_id)
        if key in self._cache:
            return self._cache[key], ""
        if scope == "drive":
            entries, err = self._list_drive(parent_id)
        elif scope.startswith("col:"):
            coll = self._resolve_collection(scope[4:])
            if coll is None:
                return None, "这个合集不在了（ext 或已保存链接里没有它）"
            entries, err = self._list_share_ctx(
                self._share_ctx(coll["raw"]), parent_id)
        else:
            entries, err = self._list_share(parent_id)
        if not err and entries is not None:
            self._cache[key] = entries
        return entries, err

    # ---------- 宿主契约 ----------
    def _tid(self, scope, parent_id):
        # 分类 id 带状态指纹：换了分享/账号，宿主列表缓存不会串旧的
        return "%s|%s|%s" % (scope, self._scope_fp(scope), parent_id or "")

    def _root_parent(self, scope):
        return self.share_parent if scope == "share" else ""

    def homeContent(self, filter=False):
        # 分类各司其职：分享合集=浏览，网盘=浏览，
        # 我的分享=链接管理（添加/编辑/删除），设置=账号与清除
        self._refresh_saved()
        classes = []
        if self._collections():
            classes.append({"type_id": "collections",
                            "type_name": "分享合集"})
        # 网盘分类常驻：登录后不用冷启动才出现
        classes.append({"type_id": self._tid("drive", ""),
                        "type_name": "我的网盘"})
        classes.append({"type_id": "myshares|" + _md5(
            "|".join(e["raw"] for e in self.saved_shares))[:6],
            "type_name": "我的分享"})
        # 设置 id 带配置指纹：改路径/登录后壳不拿旧缓存
        fp = _md5("|".join([
            self.username, str(bool(self.stored_refresh_token)),
            str(self._store_get("pikpak_backup_path") or ""),
            str(self._store_get("pikpak_dav_path") or ""),
            str(self._store_get("pikpak_dav_user") or "")]))[:6]
        classes.append({"type_id": "resource", "type_name": "资源入口"})
        classes.append({"type_id": "input|" + fp, "type_name": "设置"})
        filters = {"collections": [{
            "key": "kind", "name": "类型",
            "value": [{"n": n, "v": v} for v, n in (
                ("all", "全部"), ("video", "视频"),
                ("image", "图片"), ("text", "文字"),
                ("audio", "音频"))]}],
            "resource": [{
            "key": "cat", "name": "分类",
            "value": [{"n": n, "v": v}
                      for v, n in self._RESOURCE_CATS]}]}
        return {"class": classes, "filters": filters}

    def homeVideoContent(self):
        # 不做首页推荐：内容与「分享合集」重复，回空让壳隐藏该分类
        return {"list": []}

    @staticmethod
    def _error_item(text):
        return {"vod_id": "error|" + quote(text, safe=""),
                "vod_name": text, "vod_pic": "",
                "vod_remarks": "PikPak解析"}

    @staticmethod
    def _info_item(text):
        return {"vod_id": "error|" + quote(text, safe=""),
                "vod_name": text, "vod_pic": "",
                "vod_remarks": "PikPak解析"}

    def _add_share_item(self, prefill="", code=""):
        cfg = {
            "actionId": "pikpak_share", "type": "multiInput",
            "title": "添加 PikPak 分享链接",
            "msg": "贴分享链接（或整段分享文案）；有提取码就填下面一栏，"
                   "没有可空。填完直接出文件列表，并存进「我的分享」。",
            "input": [
                {"id": "share", "name": "分享链接",
                 "tip": "https://mypikpak.com/s/...",
                 "value": prefill},
                {"id": "pass_code", "name": "提取码（没有可空）",
                 "tip": "4 位提取码", "value": code},
            ],
        }
        return {"vod_id": json.dumps(cfg, ensure_ascii=False),
                "vod_name": "添加分享链接", "vod_pic": "",
                "vod_remarks": "贴链接直接出列表 · 存进「我的分享」",
                "vod_tag": "action"}




    _RESOURCE_CATS = (
        ("all", "全部"), ("recent", "最近更新"),
        ("aidrama", "AI短剧"), ("myfans", "MyFans"),
        ("onlyfans", "OnlyFans"), ("fc2", "FC2"),
        ("twitter", "Twitter"), ("cosplay", "Cosplay"),
        ("cn", "华人"), ("jav", "日本AV"),
    )

    def _resource_catalog(self):
        """share.pikpak.fans 目录：本地缓存 6 小时，过期重爬。"""
        cache = getattr(self, "_resource_cache", None)
        if cache and int(time.time()) - cache[0] < 21600:
            return cache[1], ""
        path = os.path.join(
            os.path.dirname(self._state_file() or "."),
            "pikpak_resource_cache.json")
        try:
            with open(path, encoding="utf-8") as f:
                saved = json.load(f)
            if int(time.time()) - int(saved.get("time") or 0) < 21600:
                self._resource_cache = (int(saved["time"]),
                                        saved["items"])
                return saved["items"], ""
        except Exception:
            pass
        try:
            import base64
            resp = requests.get(
                "https://share.pikpak.fans/data.js", timeout=30,
                headers={"User-Agent": UA})
            m = re.search(r"decodePayload\('([A-Za-z0-9+/=]+)'\)",
                          resp.text)
            items = json.loads(base64.b64decode(
                m.group(1)[::-1]).decode("utf-8"))
        except Exception as e:
            return None, "资源站目录拉取失败：%s" % type(e).__name__
        self._resource_cache = (int(time.time()), items)
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"time": int(time.time()), "items": items},
                          f, ensure_ascii=False)
        except Exception:
            pass
        return items, ""

    @staticmethod
    def _resource_url(item):
        import base64
        try:
            return base64.b64decode(
                str(item.get("encodedUrl") or "")[::-1]
            ).decode("utf-8", "replace")
        except Exception:
            return ""

    def _resource_page(self, cat, pg):
        items, err = self._resource_catalog()
        if err:
            return self._page([self._error_item(err)])
        if cat == "recent":
            picked = sorted(
                items,
                key=lambda i: int(i.get("activityAt") or 0),
                reverse=True)
        elif cat and cat != "all":
            picked = [i for i in items if i.get("category") == cat]
        else:
            picked = list(items)
        labels = dict(self._RESOURCE_CATS)
        page_size = 30
        total = len(picked)
        pagecount = max(1, (total + page_size - 1) // page_size)
        try:
            page = max(1, min(int(pg or 1), pagecount))
        except Exception:
            page = 1
        out = []
        for i in picked[(page - 1) * page_size: page * page_size]:
            titles = i.get("titles") or {}
            name = titles.get("zh") or i.get("original") or "资源"
            thumb = str(i.get("thumb") or "")
            if thumb and not thumb.startswith("http"):
                thumb = "https://share.pikpak.fans/" + thumb
            out.append({
                "vod_id": "res|" + str(i.get("id") or ""),
                "vod_name": name,
                "vod_pic": thumb,
                "vod_year": self._relative_time(
                    i.get("activityAt") or i.get("contentUpdatedAt")),
                "vod_remarks": " · ".join(x for x in (
                    self._relative_time(
                        i.get("activityAt")
                        or i.get("contentUpdatedAt")),
                    self._resource_remarks(i, labels)) if x),
                "vod_tag": "folder",
            })
        return {"list": self._fill_icons(out), "page": page,
                "pagecount": pagecount, "limit": page_size,
                "total": total}


    @staticmethod
    def _relative_time(ts):
        try:
            ts = int(ts or 0)
        except Exception:
            return ""
        if ts > 10 ** 12:
            ts //= 1000
        if not ts:
            return ""
        diff = int(time.time()) - ts
        if diff < 3600:
            return "%d分钟前" % max(1, diff // 60)
        if diff < 86400:
            return "%d小时前" % (diff // 3600)
        if diff < 86400 * 30:
            return "%d天前" % (diff // 86400)
        return time.strftime("%Y-%m-%d", time.localtime(ts))

    @staticmethod
    def _resource_remarks(item, labels):
        text = str(item.get("original") or "")
        parts = []
        m = re.search(r"(\d+)\s*V\b", text, re.I)
        if m:
            parts.append(m.group(1) + "V")
        m = re.search(r"([\d.]+\s*(?:TB|GB|MB))", text, re.I)
        if m:
            parts.append(m.group(1).replace(" ", ""))
        if parts:
            return " · ".join(parts)
        return labels.get(item.get("category"),
                          item.get("category") or "")

    def _resource_item(self, rid):
        """按 id 取资源目录条目。回 (item, err)。"""
        items, err = self._resource_catalog()
        if err:
            return None, err
        item = next((i for i in items
                     if str(i.get("id")) == rid), None)
        if item is None:
            return None, "这条资源不在目录里了，返回刷新"
        return item, ""

    _CSE_CX = "5792f4cad1c9e4e22"

    def _cse_search(self, keyword, pg):
        """Google CSE 全网搜 PikPak 分享；回 (items,total,err)。

        参数借参考实现：rurl/sort/移动浏览器 UA，令牌取不到
        用兜底、失败强制刷新重试一次；CSE 不通回退合集站内搜。
        """
        headers = {
            "User-Agent": ("Mozilla/5.0 (Linux; Android 13; "
                           "M2004J7AC) AppleWebKit/537.36 "
                           "(KHTML, like Gecko) "
                           "Chrome/124.0.0.0 Mobile Safari/537.36"),
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Referer": "https://search.pikpak.fans/?lang=zh",
        }
        token, libv = "", "dc6f600a0d4404e5"
        for attempt in range(2):
            try:
                r = self._sess().get(
                    "https://cse.google.com/cse.js?cx="
                    + self._CSE_CX, headers=headers, timeout=12)
                m = re.search(
                    r"cse_token[\"']?\s*[:=]\s*[\"']([^\"']+)[\"']",
                    r.text)
                if m:
                    token = m.group(1)
                lib_m = re.search(
                    r"cselib(?:v|Version)[\"']?\s*[:=]\s*"
                    r"[\"']([^\"']+)[\"']", r.text)
                if lib_m:
                    libv = lib_m.group(1)
            except Exception:
                pass
            if not token:
                token = "AGPd2kXvF_apj84rGEhCXi_7O0Sg:1797248672309"
            params = {
                "rsz": "filtered_cse", "num": 10, "hl": "zh-CN",
                "source": "gcsc",
                "start": max(0, (int(pg or 1) - 1) * 10),
                "cselibv": libv, "cx": self._CSE_CX,
                "q": keyword, "safe": "off", "cse_tok": token,
                "sort": "", "exp": "cc,apo",
                "callback": "google.search.cse.api1192",
                "rurl": "https://search.pikpak.fans/?lang=zh",
            }
            try:
                from urllib.parse import urlencode
                r = self._sess().get(
                    "https://cse.google.com/cse/element/v1?"
                    + urlencode(params), headers=headers, timeout=15)
                text = r.text or ""
                m = re.search(r"\((\{.*\})\)\s*;?\s*$", text, re.S)
                data = json.loads(m.group(1)) if m else None
                if isinstance(data, dict) and "results" in data:
                    return self._cse_items(data)
            except Exception:
                pass
            token = ""
        # CSE 不通：回退合集站内搜（资源目录标题匹配）
        items, total = self._catalog_search(keyword, pg)
        if items:
            return items, total, ""
        return [], 0, ("Google 搜索没通（当前网络可能被风控），"
                       "合集站内也没搜到，换节点或换词再试")

    def _cse_items(self, data):
        items, seen = [], set()
        for res in data.get("results") or []:
            link = str(res.get("unescapedUrl")
                       or res.get("url") or "")
            sid, parent, code = _parse_share(link)
            if not sid or link in seen:
                continue
            seen.add(link)
            title = str(res.get("titleNoFormatting")
                        or res.get("title") or "").strip()
            title = html.unescape(
                re.sub(r"<[^>]+>", "", title)).strip()
            if title.endswith(" - PikPak"):
                title = title[:-len(" - PikPak")].strip()
            rich = res.get("richSnippet") or {}
            thumb = ""
            for key in ("cseThumbnail", "cseImage"):
                node = rich.get(key) or {}
                if isinstance(node, dict) and node.get("src"):
                    thumb = str(node["src"])
                    break
            snippet = str(res.get("contentNoFormatting")
                          or res.get("content") or "").strip()
            snippet = re.sub(r"\s+", " ", html.unescape(
                re.sub(r"<[^>]+>", "", snippet))).strip()
            items.append({
                "vod_id": "srch|" + quote(link, safe="") + "|"
                          + quote(title or "PikPak 分享", safe=""),
                "vod_name": title or "PikPak 分享",
                "vod_pic": thumb,
                "vod_remarks": snippet[:60] or "全网搜索",
                "vod_tag": "folder",
            })
        cursor = data.get("cursor") or {}
        total = 0
        for key in ("estimatedResultCount", "resultCount"):
            try:
                total = int(cursor.get(key))
                break
            except (TypeError, ValueError):
                continue
        return items, max(total, len(items)), ""

    def _catalog_search(self, keyword, pg):
        catalog, err = self._resource_catalog()
        if err or not catalog:
            return [], 0
        tokens = [t for t in re.split(r"\s+", keyword.lower())
                  if t]
        matched = []
        for item in catalog:
            hay = " ".join([
                str(item.get("original") or ""),
                " ".join(str(v) for v in
                         (item.get("titles") or {}).values()),
                " ".join(str(v) for v in
                         (item.get("searchTitles") or [])),
            ]).lower()
            if all(t in hay for t in tokens):
                matched.append(item)
        total = len(matched)
        chunk = matched[(pg - 1) * 10: pg * 10]
        labels = {"aidrama": "AI短剧", "myfans": "MyFans",
                  "onlyfans": "OnlyFans", "fc2": "FC2",
                  "twitter": "Twitter", "cosplay": "Cosplay",
                  "cn": "华人", "jav": "日本AV"}
        items = []
        for item in chunk:
            titles = item.get("titles") or {}
            name = titles.get("zh") or item.get("original") or "资源"
            thumb = str(item.get("thumb") or "")
            if thumb and not thumb.startswith("http"):
                thumb = "https://share.pikpak.fans/" + thumb
            items.append({
                "vod_id": "res|" + str(item.get("id") or ""),
                "vod_name": name, "vod_pic": thumb,
                "vod_remarks": "合集站内搜 · " + labels.get(
                    item.get("category"), ""),
                "vod_tag": "folder",
            })
        return items, total

    def _google_search_items(self, keyword, pg=1):
        items, total, err = self._cse_search(keyword, pg)
        if err:
            return [self._error_item(err)]
        if not items:
            return [self._info_item(
                "没搜到「%s」的 PikPak 分享，换个关键词试试"
                % keyword)]
        out = [self._info_item(
            "「%s」全网搜索第 %d 页，共约 %d 条，点条目选择"
            "直接播放/添加/转存" % (keyword, pg, total))]
        out.extend(items)
        return out

    def _google_search_input_item(self, prefill=""):
        cfg = {
            "actionId": "pikpak_google_search",
            "type": "multiInput",
            "title": "Google全网搜索",
            "msg": "填关键词，搜全网 PikPak 分享链接；"
                   "结果点条目可直接播放/添加/转存。",
            "input": [{"id": "keyword", "name": "关键词",
                       "tip": "如：女子", "value": prefill}],
        }
        return {"vod_id": json.dumps(cfg, ensure_ascii=False),
                "vod_name": "Google全网搜索", "vod_pic": "",
                "vod_remarks": "填关键词搜全网分享",
                "vod_tag": "action"}

    def _search_choice_items(self, url, name):
        sid, parent, code = _parse_share(url)
        if not sid:
            return [self._error_item("这条搜索结果的分享链接认不出")]
        enc = quote(url, safe="") + "|" + quote(name, safe="")
        return [
            {"vod_id": "pushdetail|" + quote(url, safe=""),
             "vod_name": name, "vod_pic": "",
             "vod_remarks": "直接播放 · 不保存 · 点开递归做选集"
                            + (" · 提取码已带上" if code else ""),
             "vod_tag": "video"},
            {"vod_id": "srchadd|" + enc, "vod_name": "添加并打开",
             "vod_pic": "",
             "vod_remarks": "存进「我的分享」· 不用弹窗",
             "vod_tag": "folder"},
            {"vod_id": "srchtransfer|" + enc,
             "vod_name": "转存我的网盘", "vod_pic": "",
             "vod_remarks": "当前条目转存到自己网盘 · 需登录",
             "vod_tag": "folder"},
        ]

    def _resource_choice_items(self, rid):
        """点资源卡片：直接播放或添加并打开，免弹窗。

        链接/提取码爬虫已经知道，不用再让用户在输入卡里确认：
        第一条就是可播放条目（OK影视不弹窗也能点），第二条
        文件夹跳转添加并打开。旧版第一条是标题说明卡、添加/
        推送是需弹窗的输入卡，OK影视点不了，影视+ 还容易
        点到说明卡进空详情。
        """
        item, err = self._resource_item(rid)
        if err:
            return [self._error_item(err)]
        url = self._resource_url(item)
        sid, parent, code = _parse_share(url)
        if not sid:
            return [self._error_item("这条资源的分享链接认不出")]
        titles = item.get("titles") or {}
        name = titles.get("zh") or item.get("original") or "资源"
        thumb = str(item.get("thumb") or "")
        if thumb and not thumb.startswith("http"):
            thumb = "https://share.pikpak.fans/" + thumb
        key = self._share_key(sid, parent)
        out = []
        for h in self._push_history():
            if self._share_key(*_parse_share(h["raw"])[:2]) == key:
                out.append({
                    "vod_id": "pushdetail|" + quote(h["raw"],
                                                    safe=""),
                    "vod_name": h.get("title") or name,
                    "vod_pic": h.get("thumb") or thumb,
                    "vod_remarks": "推送播放 · %s 个文件 · 点开播放"
                                   % (h.get("count") or "?"),
                    "vod_tag": h.get("kind") or "video",
                })
                break
        if not out:
            out.append({
                "vod_id": "pushdetail|" + quote(url, safe=""),
                "vod_name": name,
                "vod_pic": thumb,
                "vod_remarks": "直接播放 · 不保存 · 点开递归做选集"
                               + (" · 提取码已带上" if code else ""),
                "vod_tag": "video",
            })
        out.append({
            "vod_id": "resadd|" + str(rid),
            "vod_name": "添加并打开",
            "vod_pic": "",
            "vod_remarks": "存进「我的分享」· 不用弹窗"
                           + (" · 提取码已带上" if code else ""),
            "vod_tag": "folder",
        })
        out.append({
            "vod_id": "restransfer|" + str(rid),
            "vod_name": "转存我的网盘",
            "vod_pic": "",
            "vod_remarks": "当前条目转存到自己网盘 · 需登录"
                           + (" · 提取码已带上" if code else ""),
            "vod_tag": "folder",
        })
        out.append({
            "vod_id": "googlesearch|",
            "vod_name": "Google全网搜索",
            "vod_pic": "",
            "vod_remarks": "搜全网 PikPak 分享 · 可翻页",
            "vod_tag": "folder",
        })
        return out

    def _push_history(self):
        try:
            hist = json.loads(self._store_get("pikpak_push_history")
                              or "[]")
        except Exception:
            hist = []
        if not isinstance(hist, list):
            hist = []
        if not hist:
            raw = self._store_get("pikpak_push_raw")
            if raw and _parse_share(raw)[0]:
                hist = [{"raw": raw, "title": "", "count": 0,
                         "kind": "video", "thumb": ""}]
        return [h for h in hist
                if isinstance(h, dict) and h.get("raw")][:5]

    def _push_history_add(self, raw, title, count, kind, thumb):
        sid, parent, _c = _parse_share(raw)
        key = self._share_key(sid, parent)
        hist = [h for h in self._push_history()
                if self._share_key(*_parse_share(h["raw"])[:2]) != key]
        hist.insert(0, {"raw": raw, "title": title, "count": count,
                        "kind": kind, "thumb": thumb,
                        "time": int(time.time())})
        self._store_set("pikpak_push_history",
                        json.dumps(hist[:5], ensure_ascii=False))
        self._store_set("pikpak_push_raw", raw)

    def _push_share_item(self):
        fp = _md5(self._store_get("pikpak_push_history")
                  or self._store_get("pikpak_push_raw"))[:6]
        return {"vod_id": "push|" + fp,
                "vod_name": "推送分享链接", "vod_pic": "",
                "vod_remarks": "贴链接直接播放 · 不保存 · 最近5条",
                "vod_tag": "folder"}

    def _push_input_item(self, prefill="", code=""):
        cfg = {
            "actionId": "pikpak_push_share", "type": "multiInput",
            "title": "推送分享链接",
            "msg": "贴分享链接直接播放，不存进「我的分享」；"
                   "有提取码填下面一栏，没有可空。",
            "input": [
                {"id": "share", "name": "分享链接",
                 "tip": "https://mypikpak.com/s/...",
                 "value": prefill},
                {"id": "pass_code", "name": "提取码（没有可空）",
                 "tip": "4 位提取码", "value": code},
            ],
        }
        return {"vod_id": json.dumps(cfg, ensure_ascii=False),
                "vod_name": "推送分享链接", "vod_pic": "",
                "vod_remarks": "贴链接直接播放 · 不保存",
                "vod_tag": "action"}

    def _transfer_share_item(self):
        return {"vod_id": "transfer|",
                "vod_name": "转存我的网盘", "vod_pic": "",
                "vod_remarks": "贴链接转存到自己网盘 · 需登录",
                "vod_tag": "folder"}

    def _transfer_input_item(self):
        cfg = {
            "actionId": "pikpak_transfer_share",
            "type": "multiInput",
            "title": "转存我的网盘",
            "msg": "贴分享链接，把分享里的文件/文件夹转存到"
                   "你自己的 PikPak 网盘根目录；有提取码填"
                   "下面一栏。需要先登录（设置里登录）。",
            "input": [
                {"id": "share", "name": "分享链接",
                 "tip": "https://mypikpak.com/s/...", "value": ""},
                {"id": "pass_code", "name": "提取码（没有可空）",
                 "tip": "4 位提取码", "value": ""},
            ],
        }
        return {"vod_id": json.dumps(cfg, ensure_ascii=False),
                "vod_name": "转存我的网盘", "vod_pic": "",
                "vod_remarks": "贴链接转存 · 需登录",
                "vod_tag": "action"}

    def _transfer_flow(self, raw):
        """分享根目录全部条目转存到自己网盘；回提示文字。"""
        err = self._login()
        if err:
            return "转存需要登录：" + err
        ctx = self._share_ctx(raw)
        entries, err = self._open_share_ctx(ctx)
        if err or not entries:
            return "打开分享失败：" + (err or "分享里没有文件")
        file_ids = [e["id"] for e in entries if e.get("id")]
        if not file_ids:
            return "分享里没有可转存的文件"
        url = ("https://api-drive.mypikpak.com"
               "/drive/v1/share/restore")
        body = {"share_id": ctx["sid"],
                "pass_code_token": ctx["pass_code_token"],
                "file_ids": file_ids}
        for attempt in range(2):
            if not self.captcha_token:
                err = self._refresh_captcha(
                    "POST:/drive/v1/share/restore")
                if err:
                    return "转存失败：" + err
            data, err = self._req("POST", url, body, auth=True)
            if err:
                return "转存失败：" + err
            code = (data or {}).get("error_code") or 0
            if code == 9 and attempt == 0:
                self.captcha_token = ""
                continue
            if code:
                return ("转存被 PikPak 拒绝（error_code %s）：%s"
                        % (code, self._err_text(data)))
            break
        title = ctx.get("title") or "分享"
        return ("已转存 %d 项到你的网盘根目录：%s，"
                "去「我的网盘」看" % (len(file_ids), title))

    def _push_page_items(self):
        """推送页：填链接卡 + 最近 5 条推送记录（点开进详情）。"""
        items = [self._push_input_item()]
        for h in self._push_history():
            items.append({
                "vod_id": "pushdetail|" + quote(h["raw"], safe=""),
                "vod_name": h.get("title") or "推送分享",
                "vod_pic": h.get("thumb") or "",
                "vod_remarks": "推送播放 · %s 个文件 · 点开播放"
                               % (h.get("count") or "?"),
                "vod_tag": h.get("kind") or "video",
            })
        items.append(self._info_item(
            "推送记录保留最近 5 条；填完链接没跳转的话，"
            "返回再进本页，上面会出现可播放条目，点开进详情播放"))
        return items

    def _login_item(self):
        cfg = {
            "actionId": "pikpak_login", "type": "multiInput",
            "title": "登录我的 PikPak 网盘",
            "msg": ("账号密码分开填，只存本机、不进日志；填完直接出网盘文件。"
                    + ("当前已保存账号 " + self._mask_account()
                       if self.username else "")),
            "input": [
                {"id": "username", "name": "账号（邮箱/手机号）",
                 "tip": "PikPak 账号", "value": ""},
                {"id": "password", "name": "密码",
                 "tip": "PikPak 密码", "value": ""},
            ],
        }
        return {"vod_id": json.dumps(cfg, ensure_ascii=False),
                "vod_name": "登录/换账号网盘" if self.username
                else "登录我的网盘", "vod_pic": "",
                "vod_remarks": "账号密码分开填 · 只存本机",
                "vod_tag": "action"}

    def _refresh_token_item(self):
        cfg = {
            "actionId": "pikpak_refresh_token", "type": "multiInput",
            "title": "填 Cookies / refresh_token 登录",
            "msg": "可粘贴网页 Cookies、credentials 内容或 "
                   "refresh_token，自动提取令牌。注意 PikPak 登录态"
                   "在 localStorage 的 credentials 里、不在 Cookies "
                   "中：浏览器登录 mypikpak.com 后 F12 控制台执行 "
                   "Object.keys(localStorage).filter(k=>k.startsWith"
                   "('credentials')).map(k=>JSON.parse(localStorage[k])"
                   ".refresh_token)[0] 复制结果填这里。只存本机。",
            "input": [
                {"id": "refresh_token", "name": "Cookies/refresh_token",
                 "tip": "粘贴 Cookies 或 refresh_token", "value": ""},
            ],
        }
        return {"vod_id": json.dumps(cfg, ensure_ascii=False),
                "vod_name": "填 Cookies / refresh_token 登录",
                "vod_pic": "",
                "vod_remarks": "绕开密码登录的人机验证 · 只存本机",
                "vod_tag": "action"}

    @staticmethod
    def _extract_refresh_token(text):
        """从 Cookies/JSON/纯令牌里提取 refresh_token，提不到回空。"""
        raw = (text or "").strip().strip('"').strip("'")
        if not raw:
            return ""
        import re
        m = re.search(r"refresh_token[\"']?\s*[:=]\s*[\"']?"
                      r"([A-Za-z0-9._\-]{20,})", raw)
        if m:
            return m.group(1)
        # URL 编码的 JSON
        try:
            from urllib.parse import unquote
            decoded = unquote(raw)
        except Exception:
            decoded = raw
        if decoded != raw:
            m = re.search(r"refresh_token[\"']?\s*[:=]\s*[\"']?"
                          r"([A-Za-z0-9._\-]{20,})", decoded)
            if m:
                return m.group(1)
        # 纯令牌（无空格无分号无等号串）
        if re.fullmatch(r"[A-Za-z0-9._\-]{20,}", raw):
            return raw
        return ""

    @classmethod
    def _extract_credentials(cls, text):
        """回 (refresh_token, access_token, access过期时间戳)。"""
        raw = str(text or "")
        refresh = cls._extract_refresh_token(raw)
        access = ""
        expiry = 0
        import re
        m = re.search(r"access_token[\"']?\s*[:=]\s*[\"']?"
                      r"([A-Za-z0-9._\-]{20,})", raw)
        if m:
            access = m.group(1)
        m = re.search(r"expires_at[\"']?\s*[:=]\s*[\"']?"
                      r"([0-9T:\-\.Z+]+)", raw)
        if m:
            try:
                from datetime import datetime, timezone
                dt = datetime.fromisoformat(
                    m.group(1).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                expiry = int(dt.timestamp())
            except Exception:
                expiry = 0
        if access and not expiry:
            expiry = int(time.time()) + 3600
        return refresh, access, expiry

    def _settings_items(self):
        """「设置」：账号状态、登录、备份/恢复、清除、说明，各一份。"""
        items = [self._info_item(self._account_status_text()),
                 self._login_item(), self._refresh_token_item()]
        items.extend(self._backup_items())
        if self.username or self.share_id or self.saved_shares:
            # 文件夹卡跳转确认页（action 卡壳不刷新列表，确认页出不来）
            items.append(
                {"vod_id": "clearconfirm|",
                 "vod_name": "清除全部已保存链接/账号", "vod_pic": "",
                 "vod_remarks": "点进去确认 · 清链接/账号/本地备份",
                 "vod_tag": "folder"})
        items.append(self._info_item(
            "说明：ext 只填分享链接（可多条）；备份/恢复在本页；分享链接也可在"
            "「我的分享」里添加/编辑/删除；搜索框可直接粘贴分享链接，"
            "或搜「提取码1 abcd」补码、「删除分享1」删除。"
            "输入卡不弹窗的壳（如 OK影视）设账号：搜「生成配置模板」，"
            "填好 Download/pikpak_config.json 后重启壳；或在 ext 里顺带写"
            " username/password 等配置字段。注意：OK影视是聚合搜索，"
            "不要在搜索框搜邮箱密码/令牌/应用密码，会发给所有源"))
        return items

    def _edit_share_item(self, entry):
        """编辑卡：预填原链接与提取码，补码/改链接不用重贴整条。"""
        sid, parent, code = _parse_share(entry["raw"])
        key = self._share_key(sid, parent)
        label = self._saved_label(entry)
        cfg = {
            "actionId": "pikpak_edit_share:" + key, "type": "multiInput",
            "shareKey": key,
            "title": "编辑分享链接",
            "msg": "链接已预填；没填提取码打不开的，在下面一栏补上"
                   "提取码，保存后直接打开验证。",
            "input": [
                {"id": "share", "name": "分享链接",
                 "tip": "https://mypikpak.com/s/...",
                 "value": entry["raw"]},
                {"id": "pass_code", "name": "提取码（没有可空）",
                 "tip": "4 位提取码", "value": code},
            ],
        }
        return {"vod_id": json.dumps(cfg, ensure_ascii=False),
                "vod_name": "编辑这条：" + label[:18], "vod_pic": "",
                "vod_remarks": "补/改提取码或链接 · /s/"
                + self._mask_sid(sid),
                "vod_tag": "action"}

    def _delete_share_item(self, entry):
        sid, parent, _code = _parse_share(entry["raw"])
        key = self._share_key(sid, parent)
        label = self._saved_label(entry)
        cfg = {"actionId": "pikpak_delete_share:" + key, "shareKey": key}
        return {"vod_id": json.dumps(cfg, ensure_ascii=False),
                "vod_name": "删除这条：" + label[:18], "vod_pic": "",
                "vod_remarks": "点一下直接删除（只删本机保存）· /s/"
                + self._mask_sid(sid),
                "vod_tag": "action"}

    def _manage_items(self, key):
        """打开失败时错误页上的编辑/删除入口（ext 链接只能去源设置改）。"""
        entry = self._find_saved(key)
        if entry is not None:
            return [self._edit_share_item(entry),
                    self._delete_share_item(entry)]
        if self._resolve_collection(key) is not None:
            return [self._info_item(
                "这条链接填在 ext 里，要改提取码或删除，"
                "去源设置 ext 里改；也可以在壳里重新添加一条带提取码的")]
        return []

    # ---------- 备份/恢复（本地 + 坚果云 WebDAV） ----------
    DAV_BASE = "https://dav.jianguoyun.com/dav/"
    DAV_DEFAULT_FOLDER = "PikPak"

    _CONFIG_KEYS = ("pikpak_username", "pikpak_password",
                    "pikpak_refresh_token", "pikpak_refresh_user",
                    "pikpak_dav_user", "pikpak_dav_pass",
                    "pikpak_dav_path", "pikpak_backup_path",
                    "pikpak_ext_titles", "pikpak_device_suffix")

    def _backup_payload(self):
        self._refresh_saved()
        # 备份含全部配置（账号/令牌/坚果云/路径）：换壳或配置
        # 清零时恢复一并还原。备份文件含凭据，勿外传。
        config = {}
        for key in self._CONFIG_KEYS:
            value = str(self._store_get(key) or "")
            if value:
                config[key] = value
        return json.dumps({
            "app": "pikpak-spider", "version": 2,
            "time": int(time.time()),
            "shares": self.saved_shares,
            "config": config,
        }, ensure_ascii=False)

    def _restore_config(self, config):
        """恢复备份里的配置；回恢复项数。"""
        if not isinstance(config, dict):
            return 0
        count = 0
        for key in self._CONFIG_KEYS:
            value = str(config.get(key) or "")
            if value:
                self._store_set(key, value)
                count += 1
        if count:
            # 让当前实例立刻用上恢复的配置，不用冷启动
            self.username = str(
                self._store_get("pikpak_username") or self.username)
            self.password = str(
                self._store_get("pikpak_password") or self.password)
            self.stored_refresh_token = str(
                self._store_get("pikpak_refresh_token") or "")
            self.access_token = ""
            self._login_error = ""
            self._login_error_ts = 0
            self._cache = {}
        return count

    @staticmethod
    def _normalize_backup_path(path):
        """把用户填的备份路径纠正成绝对路径。
        壳输入可能吞开头斜杠，相对路径会被解析到缓存目录下。"""
        p = str(path or "").strip().strip('"').strip("'")
        if not p:
            return ""
        if p.startswith("storage/"):
            p = "/" + p
        elif p.startswith("sdcard/"):
            p = "/storage/emulated/0/" + p[len("sdcard/"):]
        elif p == "sdcard":
            p = "/storage/emulated/0"
        return p

    def _backup_file(self):
        import os
        custom = self._normalize_backup_path(
            self._store_get("pikpak_backup_path"))
        if custom:
            if custom.lower().endswith(".json"):
                return custom
            return os.path.join(custom, "pikpak_backup.json")
        path = self._state_file()
        if not path:
            return ""
        return os.path.normpath(os.path.join(
            os.path.dirname(path), "pikpak_backup.json"))

    def _local_backup(self):
        """本地备份：本机保存一份 + 备份路径文件一份。
        回 (条数, 文件路径, 文件是否写成)。"""
        payload = self._backup_payload()
        self._store_set("pikpak_backup", payload)
        path = self._backup_file()
        file_ok = False
        if path:
            try:
                import os
                folder = os.path.dirname(path)
                if folder:
                    os.makedirs(folder, exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write(payload)
                file_ok = True
            except Exception:
                file_ok = False
        return len(self.saved_shares), path, file_ok

    def _read_local_backup(self):
        path = self._backup_file()
        if path:
            try:
                with open(path, encoding="utf-8") as f:
                    raw = f.read()
                if raw.strip():
                    return raw
            except Exception:
                pass
        return str(self._store_get("pikpak_backup") or "")

    def _restore_from(self, payload):
        """合并恢复：补回缺的、补提取码，不删现有的。
        回 (恢复条数, 备份时间) 或 (None, 错误)。"""
        try:
            data = json.loads(payload or "")
        except Exception:
            return None, "备份数据认不出来", 0
        shares = data.get("shares") if isinstance(data, dict) else None
        if not isinstance(shares, list):
            return None, "备份数据里没有分享链接", 0
        self._refresh_saved()
        restored = 0
        for e in shares:
            if not isinstance(e, dict):
                continue
            link = str(e.get("raw") or "").strip()
            sid, parent, code = _parse_share(link)
            if not sid:
                continue
            key = self._share_key(sid, parent)
            existing = self._find_saved(key)
            if existing is None:
                self.saved_shares.append({
                    "raw": link,
                    "title": str(e.get("title") or ""),
                    "saved": int(e.get("saved") or 0),
                })
                restored += 1
            elif code and not _parse_share(existing["raw"])[2]:
                existing["raw"] = link
                restored += 1
        self.saved_shares = self.saved_shares[:50]
        self._save_shares()
        cfg_count = self._restore_config(data.get("config"))
        return restored, int(data.get("time") or 0), cfg_count

    def _dav_creds(self):
        return (str(self._store_get("pikpak_dav_user") or "").strip(),
                str(self._store_get("pikpak_dav_pass") or ""))

    def _dav_folder(self):
        folder = str(self._store_get("pikpak_dav_path") or "").strip()
        folder = folder.strip("/")
        if folder in ("根目录", "root"):
            return ""
        if folder == "PikPak备份":
            folder = "PikPak"
        return folder or self.DAV_DEFAULT_FOLDER

    def _dav_rel_path(self):
        folder = self._dav_folder()
        return (folder + "/pikpak_backup.json") if folder \
            else "pikpak_backup.json"

    def _dav_url(self, rel=None):
        from urllib.parse import quote
        return self.DAV_BASE + quote(rel or self._dav_rel_path())

    def _dav_request(self, method, data=None, rel=None):
        """坚果云 WebDAV 请求；回 (status, text, error)。凭据不进日志。"""
        user, password = self._dav_creds()
        if not user or not password:
            return 0, "", "还没填坚果云账号：点「坚果云备份设置」先填"
        try:
            resp = requests.request(
                method, self._dav_url(rel), data=data,
                auth=(user, password), timeout=30,
                headers={"User-Agent": UA})
        except Exception as e:
            return 0, "", "连不上坚果云（%s），检查网络再试" % type(e).__name__
        if resp.status_code == 401:
            return 401, "", ("坚果云拒绝登录：账号或应用密码不对"
                             "（要用应用密码，不是登录密码）")
        return resp.status_code, resp.text, ""

    def _config_template_items(self):
        """写 Download/pikpak_config.json 模板（已存在不覆盖）。"""
        import os
        template = {
            "username": "PikPak账号邮箱",
            "password": "PikPak密码（或只填 refresh_token）",
            "refresh_token": "",
            "dav_user": "坚果云账号邮箱",
            "dav_pass": "坚果云应用密码",
            "dav_path": "PikPak",
            "backup_path": "/storage/emulated/0/Download/",
        }
        for folder in ("/storage/emulated/0/Download",
                       "/sdcard/Download"):
            path = os.path.join(folder, "pikpak_config.json")
            if os.path.exists(path):
                return [self._info_item(
                    "配置文件已存在：" + path
                    + "，用文件管理器编辑它，改完重启壳生效")]
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(json.dumps(template, ensure_ascii=False,
                                       indent=2))
                return [self._info_item(
                    "✅ 配置模板已生成：" + path
                    + "，用文件管理器填好账号密码，重启壳生效")]
            except Exception:
                continue
        return [self._error_item(
            "Download 文件夹写不进去（壳没存储权限），"
            "改用 ext 配置或装影视+设置")]

    def _auto_restore(self):
        """本机数据为空（壳数据被清）时从备份文件自动恢复。"""
        import os
        candidates = []
        path = self._backup_file()
        if path:
            candidates.append(path)
        for folder in ("/storage/emulated/0/Download",
                       "/sdcard/Download"):
            p = os.path.join(folder, "pikpak_backup.json")
            if p not in candidates:
                candidates.append(p)
        for p in candidates:
            try:
                with open(p, encoding="utf-8") as f:
                    payload = f.read()
            except Exception:
                continue
            if not payload.strip():
                continue
            restored, _when, _cfg = self._restore_from(payload)
            if restored is not None:
                self.username = str(
                    self._store_get("pikpak_username") or "")
                self.password = str(
                    self._store_get("pikpak_password") or "")
                self.stored_refresh_token = str(
                    self._store_get("pikpak_refresh_token") or "")
                return

    def _backup_items(self):
        """「我的分享」底部备份/恢复入口。"""
        user, _pw = self._dav_creds()
        dav_state = ("已设置 " + self._mask_account_of(user)) if user \
            else "未设置"
        cfg = {
            "actionId": "pikpak_dav_config", "type": "multiInput",
            "title": "坚果云备份设置",
            "msg": "填坚果云账号邮箱和应用密码（网页版「账户信息 -> "
                   "安全选项 -> 第三方应用管理」里生成，不是登录密码）。"
                   "备份文件存坚果云「备份文件夹/pikpak_backup.json」，"
                   "文件夹不存在会自动创建。只存本机、不进日志。",
            "input": [
                {"id": "dav_user", "name": "坚果云账号（邮箱）",
                 "tip": "you@example.com", "value": user},
                {"id": "dav_pass", "name": "应用密码",
                 "tip": "坚果云生成的应用密码", "value": ""},
                {"id": "dav_path", "name": "备份文件夹",
                 "tip": "默认 PikPak，可改",
                 "value": self._dav_folder()},
            ],
        }
        def card(action_id, name, remarks):
            return {"vod_id": json.dumps({"actionId": action_id},
                                         ensure_ascii=False),
                    "vod_name": name, "vod_pic": "",
                    "vod_remarks": remarks, "vod_tag": "action"}
        path_cfg = {
            "actionId": "pikpak_backup_path", "type": "multiInput",
            "title": "本地备份路径",
            "msg": "填备份文件路径（以 .json 结尾）或文件夹路径；"
                   "留空恢复默认（与爬虫状态文件同目录）。",
            "input": [
                {"id": "backup_path", "name": "备份路径",
                 "tip": "/sdcard/Download/pikpak_backup.json",
                 "value": self._normalize_backup_path(
                     self._store_get("pikpak_backup_path"))},
            ],
        }
        return [
            card("pikpak_backup_local", "备份到本地",
                 "备份到：" + (self._backup_file() or "本机保存")),
            card("pikpak_restore_local", "从本地恢复",
                 "从备份路径合并恢复：补回缺的，不删现有的"),
            {"vod_id": json.dumps(path_cfg, ensure_ascii=False),
             "vod_name": "本地备份路径设置", "vod_pic": "",
             "vod_remarks": "当前：" + (self._backup_file()
                                        or "本机保存"),
             "vod_tag": "action"},
            {"vod_id": json.dumps(cfg, ensure_ascii=False),
             "vod_name": "坚果云备份设置", "vod_pic": "",
             "vod_remarks": dav_state + " · 账号+应用密码",
             "vod_tag": "action"},
            card("pikpak_backup_dav", "备份到坚果云",
                 "上传到坚果云：" + self._dav_rel_path()),
            card("pikpak_restore_dav", "从坚果云恢复",
                 "从坚果云 " + self._dav_rel_path() + " 合并恢复"),
        ]

    @staticmethod
    def _mask_account_of(u):
        if "@" in u:
            head, _, domain = u.partition("@")
            return (head[:1] or "*") + "***@" + domain
        return u[:1] + "***" if u else ""

    def _my_shares_items(self):
        """「我的分享」：已保存链接逐条列出，文件夹打开、挨着编辑/删除。"""
        self._refresh_saved()
        items = [self._info_item(
            "已保存链接保存在本机这个源里（删源会一起清），共 %d 条；"
            "点文件夹打开，✏️ 补提取码，🗑 删除。输入卡没反应的壳："
            "搜索框搜「提取码1 abcd」补码、「删除分享1」删除"
            % len(self.saved_shares))]
        # 添加入口置顶，不用滑到底部找
        items.append(self._add_share_item())
        items.append(self._push_share_item())
        items.append(self._transfer_share_item())
        if not self.saved_shares:
            items.append(self._info_item(
                "还没保存分享链接：点上面「添加分享链接」贴一条，"
                "或去搜索框直接粘贴分享链接"))
        cur_key = self._share_key(self.share_id, self.share_parent)
        for idx, e in enumerate(self.saved_shares, 1):
            sid, parent, code = _parse_share(e["raw"])
            key = self._share_key(sid, parent)
            label = self._saved_label(e)
            when = ""
            if e.get("saved"):
                when = " · " + time.strftime(
                    "%m-%d %H:%M", time.localtime(int(e["saved"]))) + "保存"
            # 打开走文件夹（不依赖 action 契约，哪个壳都能点开）
            items.append({
                "vod_id": "col|%s||%s" % (key, _md5(e["raw"])[:6]),
                "vod_name": "%d. %s" % (idx, label), "vod_pic": "",
                "vod_remarks": "点开看文件 · /s/%s · %s%s%s" % (
                    self._mask_sid(sid),
                    "有提取码" if code else "无提取码", when,
                    " · 当前打开" if key == cur_key else ""),
                "vod_tag": "folder"})
            items.append(self._edit_share_item(e))
            items.append(self._delete_share_item(e))
        return items

    def _items(self, scope, parent_id, entries):
        if scope.startswith("col:"):
            kind_filter = self._store_get(
                "pikpak_kind_filter") or "all"
            if kind_filter in ("video", "image", "text", "audio"):
                entries = [e for e in entries
                           if e["kind"] in ("folder", kind_filter)]
        items = []
        for e in entries:
            if e["kind"] == "folder":
                if scope.startswith("col:"):
                    folder_id = "col|%s|%s|%s" % (
                        scope[4:], e["id"], self._coll_fp(scope[4:]))
                else:
                    folder_id = self._tid(scope, e["id"])
                items.append({
                    "vod_id": folder_id,
                    "vod_name": e["name"],
                    "vod_pic": e["thumb"],
                    "vod_remarks": "文件夹",
                    "vod_tag": "folder",
                })
            elif e["kind"] in ("video", "audio", "image", "text"):
                items.append({
                    "vod_id": "file|%s|%s|%s|%s|%s" % (
                        scope, self._scope_fp(scope), parent_id,
                        e["id"], e["kind"]),
                    "vod_name": e["name"],
                    "vod_pic": e["thumb"],
                    "vod_remarks": ({"video": "视频",
                                     "audio": "音频",
                                     "image": "图片",
                                     "text": "文字"}[e["kind"]]
                                    + " · " + _size_text(e["size"])),
                    "vod_tag": e["kind"],
                })
            else:
                items.append({
                    "vod_id": "other|" + quote(e["name"], safe=""),
                    "vod_name": e["name"],
                    "vod_pic": e["thumb"],
                    "vod_remarks": "文件 · " + _size_text(e["size"]),
                })
        return items


    _ICON_BASE = ("https://cdnjs.cloudflare.com/ajax/libs/"
                  "twemoji/14.0.2/72x72/%s.png")
    _ICON_BY_EMOJI = {
        "\U0001F4C1": "1f4c1", "\U0001F4C2": "1f4c2",
        "\U0001F517": "1f517", "\u270F": "270f",
        "\U0001F5D1": "1f5d1", "\U0001F4CC": "1f4cc",
        "\u26A0": "26a0", "\U0001F464": "1f464",
        "\U0001F511": "1f511", "\U0001F4BE": "1f4be",
        "\u267B": "267b", "\u2601": "2601",
        "\u2705": "2705", "\u2139": "2139",
    }

    _ICON_BY_KEYWORD = (
        ("说明：", "2139"), ("还没保存", "2139"),
        ("推送分享链接", "1f680"), ("转存", "1f4e5"), ("Google全网搜索", "1f50d"), ("清空搜索", "1f5d1"),
        ("添加并打开", "2795"), ("添加分享链接", "1f517"), ("编辑这条", "270f"),
        ("删除这条", "1f5d1"), ("清除全部", "1f5d1"),
        ("确认清除", "26a0"), ("refresh_token", "1f511"),
        ("登录", "1f464"), ("备份到本地", "1f4be"),
        ("备份路径", "1f4c2"), ("坚果云", "2601"),
        ("恢复", "267b"), ("已保存链接", "1f4cc"),
        ("已删除", "2705"), ("已备份", "2705"),
    )
    _ICON_BY_TAG = {"folder": "1f4c1", "video": "1f3ac",
                    "image": "1f5bc", "text": "1f4d6",
                    "audio": "1f3b5"}

    @classmethod
    def _fill_icons(cls, items):
        """空封面填功能图标，避免壳用「?」占位。"""
        for it in items or []:
            if not isinstance(it, dict) or it.get("vod_pic"):
                continue
            name = str(it.get("vod_name") or "")
            if str(it.get("vod_id") or "").startswith("error|"):
                it["vod_pic"] = cls._ICON_BASE % "2139"
                continue
            code = ""
            for kw, c in cls._ICON_BY_KEYWORD:
                if kw in name:
                    code = c
                    break
            if not code:
                code = cls._ICON_BY_TAG.get(
                    str(it.get("vod_tag") or ""), "2139")
            it["vod_pic"] = cls._ICON_BASE % code
        return items

    def _page(self, items):
        items = self._fill_icons(items)
        return {"list": items, "page": 1, "pagecount": 1,
                "limit": len(items), "total": len(items)}

    def _scope_page(self, scope, parent_id):
        entries, err = self._list(scope, parent_id)
        if err:
            # 打开失败（没填提取码等）就地给编辑/删除入口，
            # 不用退出去「我的分享」里找
            manage = []
            if scope == "drive":
                manage = [self._login_item(),
                          self._refresh_token_item()]
            elif scope.startswith("col:"):
                manage = self._manage_items(scope[4:])
            elif scope == "share" and self.share_id:
                manage = self._manage_items(
                    self._share_key(self.share_id, self.share_parent))
            if not manage:
                manage = [self._add_share_item()]
            return self._page([self._error_item(err)] + manage)
        if scope.startswith("col:"):
            kind_filter = self._store_get(
                "pikpak_kind_filter") or "all"
            if kind_filter in ("video", "image", "text", "audio"):
                entries = [e for e in entries
                           if e["kind"] in ("folder", kind_filter)]
        items = self._items(scope, parent_id, entries)
        if not items:
            items = [self._error_item(
                "这个文件夹里没有该类型的文件"
                if scope.startswith("col:") else
                "这个文件夹是空的")]
        return self._page(items)

    @staticmethod
    def _extend_kind(extend):
        if isinstance(extend, str):
            try:
                extend = json.loads(extend)
            except Exception:
                return ""
        if isinstance(extend, dict):
            return str(extend.get("kind") or "")
        return ""

    def categoryContent(self, tid, pg, filter, extend):
        tid = str(tid or "")
        if tid.startswith("{") and "actionId" in tid:
            # 壳不支持 action 契约、把卡片当分类打开时，照样执行
            result = self.action(tid)
            return self._page(result.get("list", []))
        if tid.startswith("collections"):
            kind = self._extend_kind(extend)
            if kind:
                self._store_set("pikpak_kind_filter", kind)
            return self._page(self._collection_items())
        if tid.startswith("col|"):
            # 合集文件夹：col|<合集key>|<parent_id>，逐层展开该合集
            parts = tid.split("|")
            key = parts[1] if len(parts) > 1 else ""
            parent_id = parts[2] if len(parts) > 2 else ""
            kind = self._extend_kind(extend)
            if kind:
                self._store_set("pikpak_kind_filter", kind)
            return self._scope_page("col:" + key, parent_id)
        if tid.startswith("myshares"):
            return self._page(self._my_shares_items())
        if tid.startswith("push|"):
            return self._page(self._push_page_items())
        if tid.startswith("transfer|"):
            return self._page([self._transfer_input_item(),
                               self._info_item(
                                   "转存到你自己网盘的根目录，"
                                   "大合集转存后在「我的网盘」"
                                   "里打开；需要先在「设置」登录")])
        if tid.startswith("resource"):
            cat = ""
            if isinstance(extend, dict):
                cat = str(extend.get("cat") or "")
            return self._resource_page(cat or "all", pg)
        if tid.startswith("res|"):
            return self._page(self._resource_choice_items(tid[4:]))
        if tid.startswith("googlesearchclear|"):
            self._store_set("pikpak_google_keyword", "")
            return self._page([
                self._google_search_input_item(),
                self._info_item("已清空，填新关键词点确定，"
                                "返回本页看结果")])
        if tid.startswith("googlesearch|"):
            keyword = self._store_get("pikpak_google_keyword") or ""
            if not keyword:
                return self._page([
                    self._google_search_input_item(),
                    self._info_item(
                        "填关键词点确定，返回本页看结果；"
                        "搜不到或提示被风控时换节点再试")])
            page = max(1, int(pg or 1))
            items, total, err = self._cse_search(keyword, page)
            if err:
                return self._page([
                    self._google_search_input_item(keyword),
                    {"vod_id": "googlesearchclear|",
                     "vod_name": "清空搜索", "vod_pic": "",
                     "vod_remarks": "清掉当前关键词和结果",
                     "vod_tag": "folder"},
                    self._error_item(err)])
            head = []
            if page == 1:
                head = [self._google_search_input_item(keyword),
                        {"vod_id": "googlesearchclear|",
                         "vod_name": "清空搜索", "vod_pic": "",
                         "vod_remarks": "清掉当前关键词和结果",
                         "vod_tag": "folder"},
                        self._info_item(
                            "「%s」全网搜索，共约 %d 条，"
                            "下滑翻页；换词点上面搜索卡改词"
                            "重搜，或点清空搜索"
                            % (keyword, total))]
            return {"list": self._fill_icons(head + items),
                    "page": page,
                    "pagecount": max(page, (total + 9) // 10),
                    "limit": 10, "total": total}
        if tid.startswith("srchpage|"):
            _k, kw_enc, pg_text = tid.split("|", 2)
            return self._page(self._google_search_items(
                unquote(kw_enc), int(pg_text or 1)))
        if tid.startswith(("srch|", "srchadd|", "srchtransfer|")):
            kind, _, rest = tid.partition("|")
            url_enc, _, name_enc = rest.partition("|")
            url, name = unquote(url_enc), unquote(name_enc)
            if kind == "srch":
                return self._page(self._search_choice_items(url, name))
            if kind == "srchadd":
                sid, parent, code = _parse_share(url)
                items = self._add_share_flow(url, code)
                return self._page(items or [self._error_item(
                    "添加失败：链接认不出")])
            msg = self._transfer_flow(url)
            return self._page([self._info_item(msg)]
                              + self._search_choice_items(url, name))
        if tid.startswith("restransfer|"):
            item, err = self._resource_item(tid.split("|", 1)[1])
            if err:
                return self._page([self._error_item(err)])
            msg = self._transfer_flow(self._resource_url(item))
            return self._page(
                [self._info_item(msg)]
                + self._resource_choice_items(tid.split("|", 1)[1]))
        if tid.startswith("resadd|"):
            # 资源入口「添加并打开」：文件夹跳转直接添加，
            # 不走需弹窗的输入卡，OK影视也能用
            item, err = self._resource_item(tid[7:])
            if err:
                return self._page([self._error_item(err)])
            url = self._resource_url(item)
            _sid, _parent, code = _parse_share(url)
            items = self._add_share_flow(url, code)
            if items is None:
                return self._page([self._error_item(
                    "这条资源的分享链接认不出")])
            return self._page(items)
        if tid.startswith("input") or tid.startswith("help"):
            return self._page(self._settings_items())
        if tid.startswith("clearconfirm"):
            if tid.rstrip("|").endswith("do"):
                result = self.action(json.dumps(
                    {"actionId": "pikpak_clear_confirm"},
                    ensure_ascii=False))
                return self._page(result.get("list", []))
            result = self.action(json.dumps(
                {"actionId": "pikpak_clear"}, ensure_ascii=False))
            return self._page(result.get("list", []))
        parts = tid.split("|")
        scope = parts[0] if parts else ""
        if scope not in ("drive", "share"):
            if not self.username and not self.share_id:
                return self._page(self._my_shares_items())
            scope = "drive" if self.username else "share"
            parent_id = ""
        elif len(parts) >= 3:
            # 新格式 scope|指纹|parent；指纹对不上（换过链接/账号）
            # 就回当前根目录，不拿旧 parent 串新状态
            parent_id = parts[2] if parts[1] == self._scope_fp(scope) else ""
        elif len(parts) == 2:
            parent_id = parts[1]  # 旧格式 scope|parent
        else:
            parent_id = ""
        return self._scope_page(scope, parent_id)

    def action(self, command):
        result = self._action_impl(command)
        if isinstance(result, dict):
            self._fill_icons(result.get("list"))
        return result

    def _action_impl(self, command):
        """脚本内输入回传（宿主输入框填完调这里）：保存并直接出列表。
        凭据只进本机保存，绝不回显、不进日志。"""
        action_id = ""
        values = {}
        raw = str(command or "").strip()
        if raw.startswith("{"):
            try:
                payload = json.loads(raw)
            except Exception:
                payload = {}
            if isinstance(payload, dict):
                action_id = str(payload.get("actionId")
                                or payload.get("action") or "")
                # 各壳回传格式不一：input 可能是 [{id,value}] 列表，
                # 也可能是 {id:value} dict；值也可能直接摊在顶层
                inp = payload.get("input")
                if isinstance(inp, list):
                    for entry in inp:
                        if isinstance(entry, dict) and entry.get("id"):
                            values[str(entry["id"])] = \
                                str(entry.get("value") or "")
                elif isinstance(inp, dict):
                    for k, v in inp.items():
                        values[str(k)] = str(v or "")
                for key in ("username", "password", "share", "pass_code",
                            "code", "shareKey", "text", "backup_path",
                            "refresh_token", "dav_user", "dav_pass", "dav_path"):
                    if payload.get(key):
                        values.setdefault(key, str(payload[key]))
                val = payload.get("value") or payload.get("values")
                if isinstance(val, dict):
                    for k, v in val.items():
                        values.setdefault(str(k), str(v or ""))
                elif isinstance(val, str) and val:
                    values.setdefault(str(payload.get("id") or "text"), val)
        else:
            action_id = raw
        # 条目标识嵌在 actionId 后缀（宿主可能不回传 shareKey 字段）
        if ":" in action_id:
            action_id, _, suffix_key = action_id.partition(":")
            if suffix_key:
                values.setdefault("shareKey", suffix_key)
        if action_id == "pikpak_share":
            share = values.get("share") or values.get("text") or ""
            code = values.get("pass_code") or values.get("code") or ""
            items = self._add_share_flow(share, code)
            if items is None:
                return {"list": [self._error_item(
                    "没认出分享链接：贴 mypikpak.com/s/... 整条链接，"
                    "提取码填下面一栏")] + self._my_shares_items()}
            return {"list": items}
        if action_id == "pikpak_google_search":
            keyword = (values.get("keyword")
                       or values.get("text") or "").strip()
            if not keyword:
                return {"list": [self._error_item(
                    "没填关键词")], "toast": "没填关键词"}
            self._store_set("pikpak_google_keyword", keyword)
            return {"list": self._fill_icons(
                self._google_search_items(keyword, 1)),
                "toast": "已搜索，返回本页看结果"}
        if action_id == "pikpak_transfer_share":
            share = values.get("share") or values.get("text") or ""
            code = (values.get("pass_code")
                    or values.get("code") or "").strip()
            sid, parent, parsed_code = _parse_share(share)
            if not sid:
                return {"list": [self._error_item(
                    "没认出分享链接：贴 mypikpak.com/s/... 整条链接，"
                    "提取码填下面一栏")] + self._my_shares_items()}
            code = code or parsed_code
            raw = "https://mypikpak.com/s/" + sid
            if parent:
                raw += "/" + parent
            if code:
                raw += "?pass_code=" + code
            msg = self._transfer_flow(raw)
            return {"list": [self._info_item(msg),
                             self._transfer_input_item()]
                    + self._my_shares_items(),
                    "toast": msg[:60]}
        if action_id == "pikpak_push_share":
            share = values.get("share") or values.get("text") or ""
            code = (values.get("pass_code")
                    or values.get("code") or "").strip()
            sid, parent, parsed_code = _parse_share(share)
            if not sid:
                return {"list": [self._error_item(
                    "没认出分享链接：贴 mypikpak.com/s/... 整条链接，"
                    "提取码填下面一栏")] + self._my_shares_items()}
            code = code or parsed_code
            raw = "https://mypikpak.com/s/" + sid
            if parent:
                raw += "/" + parent
            if code:
                raw += "?pass_code=" + code
            self._store_set("pikpak_push_raw", raw)
            ctx = self._share_ctx(raw)
            picked, err = self._collect_share_media(ctx)
            if err or picked is None:
                return {"list": [self._error_item(
                    err or "这个分享里没有文件")]
                    + self._my_shares_items()}
            title = ctx.get("title") or (
                picked[0]["name"] if picked else "推送分享")
            self._push_history_add(
                raw, title, len(picked),
                picked[0]["kind"] if picked else "video",
                (picked[0].get("thumb") or "") if picked else "")
            return {"list": [{
                "vod_id": "pushdetail|" + quote(raw, safe=""),
                "vod_name": title,
                "vod_pic": (picked[0].get("thumb") or "")
                           if picked else "",
                "vod_remarks": "推送播放 · %d 个文件 · 点开播放"
                               % len(picked),
                "vod_tag": picked[0]["kind"] if picked else "folder",
            }], "toast": "已推送，返回本页点条目播放"}
        if action_id == "pikpak_login":
            username = values.get("username") or ""
            password = values.get("password") or ""
            if not username.strip() or not password:
                return {"list": [self._error_item(
                    "账号和密码都要填")] + self._settings_items()}
            self._apply_account(username, password)
            self._save_state()
            self._auto_backup()
            return {"list": self._scope_page("drive", "")["list"]}
        if action_id == "pikpak_my_shares":
            return {"list": self._my_shares_items()}
        if action_id == "pikpak_edit_share":
            entry = self._find_saved(values.get("shareKey") or "")
            share = values.get("share") or values.get("text") or ""
            code = values.get("pass_code") or values.get("code") or ""
            sid, parent, parsed_code = _parse_share(share)
            if entry is None and sid:
                # 宿主没回传 shareKey：按链接匹配已保存条目，
                # 匹配不到就当新增保存，补的码不白填
                entry = self._find_saved(self._share_key(sid, parent)) \
                    or {"raw": share, "title": "", "saved": 0}
                if entry not in self.saved_shares:
                    self.saved_shares.insert(0, entry)
            if entry is None or not sid:
                return {"list": [self._error_item(
                    "没认出分享链接：贴 mypikpak.com/s/... 整条链接，"
                    "提取码填下面一栏")] + self._my_shares_items()}
            code = code.strip() or parsed_code
            raw = "https://mypikpak.com/s/" + sid
            if parent:
                raw += "/" + parent
            if code:
                raw += "?pass_code=" + code
            old_key = self._share_key(*_parse_share(entry["raw"])[:2])
            new_key = self._share_key(sid, parent)
            # 原地替换（位置不变）；与另一条重复则去掉另一条
            index = self.saved_shares.index(entry)
            self.saved_shares = [
                e for e in self.saved_shares
                if self._share_key(*_parse_share(e["raw"])[:2])
                not in (old_key, new_key)]
            entry = {"raw": raw, "title": entry.get("title") or "",
                     "saved": entry.get("saved") or int(time.time())}
            self.saved_shares.insert(min(index, len(self.saved_shares)),
                                     entry)
            self._save_shares()
            # 旧上下文/缓存作废，补码后立刻重新打开验证
            self._ctx_cache.pop(old_key, None)
            self._ctx_cache.pop(new_key, None)
            self._cache = {k: v for k, v in self._cache.items()
                           if k[0] not in ("share", "col:" + old_key,
                                           "col:" + new_key)}
            self._apply_share(raw)
            self._store_set("pikpak_share", self.share_raw)
            return {"list": self._scope_page("col:" + new_key, "")["list"]}
        if action_id == "pikpak_open_share":
            entry = self._find_saved(values.get("shareKey") or "")
            if entry is None or not self._apply_share(entry["raw"]):
                return {"list": [self._error_item(
                    "这条已保存链接找不到了，返回「我的分享」重新选")]
                    + self._my_shares_items()}
            self._store_set("pikpak_share", self.share_raw)
            return {"list": self._scope_page("share", "")["list"]}
        if action_id in ("pikpak_delete_share",
                         "pikpak_delete_share_yes"):
            # 一步到位直接删（只删本机保存，不影响分享本身）；
            # 两步确认的确认页在部分壳里不刷新，等于删不掉
            key = values.get("shareKey") or ""
            entry = self._find_saved(key)
            deleted_label = ""
            if entry is not None:
                self._local_backup()  # 删除前自动快照，误删可恢复
                deleted_label = self._saved_label(entry)
                sid, parent, _code = _parse_share(entry["raw"])
                self.saved_shares = [
                    e for e in self.saved_shares
                    if self._share_key(*_parse_share(e["raw"])[:2]) != key]
                self._save_shares()
                legacy = str(self._store_get("pikpak_share") or "")
                if legacy and self._share_key(
                        *_parse_share(legacy)[:2]) == key:
                    self._store_set(
                        "pikpak_share",
                        self.saved_shares[0]["raw"]
                        if self.saved_shares else "")
                if self._share_key(self.share_id,
                                   self.share_parent) == key:
                    # 删的是当前打开的那条：当前切到剩下第一条，没有就清空
                    if self.saved_shares:
                        self._apply_share(self.saved_shares[0]["raw"])
                    else:
                        self.share_id = ""
                        self.share_parent = ""
                        self.share_raw = ""
                        self.pass_code = ""
                        self.pass_code_token = ""
                    self._store_set("pikpak_share", self.share_raw)
            items = self._my_shares_items()
            if deleted_label:
                items = [self._info_item(
                    "已删除：" + deleted_label)] + items
            return {"list": items,
                    "toast": "已删除" if deleted_label else ""}
        if action_id == "pikpak_refresh_token":
            token, access, expiry = self._extract_credentials(
                values.get("refresh_token") or "")
            if not token:
                return {"list": [self._error_item(
                    "这段内容里没找到 refresh_token。PikPak 登录态"
                    "不在 Cookies 里，在 localStorage 的 credentials "
                    "中：网页登录后 F12 控制台执行卡片说明里的命令，"
                    "把输出填进来")] + self._settings_items(),
                    "toast": "没找到 refresh_token"}
            self.stored_refresh_token = token
            self._store_set("pikpak_refresh_token", token)
            self._store_set("pikpak_refresh_user", self.username)
            self.access_token = ""
            if access and expiry > int(time.time()) + 60:
                self.access_token = access
                self.refresh_token = token
                self._store_set("pikpak_access_token", access)
                self._store_set("pikpak_access_expiry", str(expiry))
            self._login_error = ""
            self._login_error_ts = 0
            return {"list": self._scope_page("drive", "")["list"]}
        if action_id == "pikpak_backup_local":
            count, path, file_ok = self._local_backup()
            if path and not file_ok:
                return {"list": [self._error_item(
                    "备份文件写不进去：%s（路径不可写，"
                    "点「本地备份路径设置」换个路径；"
                    "本机保存里已有一份）" % path)]
                    + self._settings_items(),
                    "toast": "备份路径不可写，已存本机保存"}
            return {"list": [self._info_item(
                "已备份 %d 条分享链接到本地\n%s"
                % (count, path or "本机保存"))]
                + self._settings_items(),
                "toast": "已备份 %d 条到本地" % count}
        if action_id == "pikpak_backup_path":
            raw_path = values.get("backup_path")
            if raw_path is None:
                # 壳可能把值放在别的键里：找带 / 的那个
                for v in values.values():
                    if v and "/" in v:
                        raw_path = v
                        break
            if raw_path is None or not str(raw_path).strip():
                return {"list": [self._error_item(
                    "没收到路径输入，已存路径保持不变："
                    + (self._backup_file() or "本机保存")
                    + "。请重新点「本地备份路径设置」填写")]
                    + self._settings_items(),
                    "toast": "没收到路径输入"}
            if str(raw_path).strip() in ("默认", "default"):
                self._store_delete("pikpak_backup_path")
                self._file_state().pop("pikpak_backup_path", None)
                self._file_save()
            else:
                self._store_set("pikpak_backup_path",
                                self._normalize_backup_path(raw_path))
            return {"list": [self._info_item(
                "✅ 本地备份路径：" + (self._backup_file()
                                       or "本机保存"))]
                + self._settings_items(),
                "toast": "✅ 备份路径已设置"}
        if action_id == "pikpak_restore_local":
            payload = self._read_local_backup()
            if not payload:
                return {"list": [self._error_item(
                    "本地还没有备份：先点「备份到本地」")]
                    + self._settings_items(),
                    "toast": "本地还没有备份"}
            restored, when, cfg_count = self._restore_from(payload)
            if restored is None:
                return {"list": [self._error_item("恢复失败：" + when)]
                    + self._settings_items(),
                    "toast": "恢复失败：" + when}
            when_text = ("（备份于 %s）" % time.strftime(
                "%m-%d %H:%M", time.localtime(when))) if when else ""
            return {"list": [self._info_item(
                "✅ 已从本地恢复 %d 条%s，现共 %d 条%s"
                % (restored, when_text, len(self.saved_shares),
                   "，配置 %d 项已还原" % cfg_count if cfg_count
                   else ""))]
                + self._settings_items(),
                "toast": "✅ 已从本地恢复 %d 条" % restored}
        if action_id == "pikpak_dav_config":
            user = (values.get("dav_user") or "").strip()
            password = values.get("dav_pass") or ""
            if not user or not password:
                return {"list": [self._error_item(
                    "坚果云账号和应用密码都要填")]
                    + self._settings_items(),
                    "toast": "坚果云账号和应用密码都要填"}
            self._store_set("pikpak_dav_user", user)
            self._store_set("pikpak_dav_pass", password)
            if values.get("dav_path") is not None:
                self._store_set("pikpak_dav_path",
                                str(values["dav_path"]).strip())
            return {"list": [self._info_item(
                "✅ 坚果云备份已设置："
                + self._mask_account_of(user)
                + "\n备份文件：坚果云/" + self._dav_rel_path())]
                + self._settings_items(),
                "toast": "✅ 坚果云备份已设置"}
        if action_id == "pikpak_backup_dav":
            payload = self._backup_payload()
            status, _text, err = self._dav_request(
                "PUT", data=payload.encode("utf-8"))
            if not err and status in (404, 409) and self._dav_folder():
                # 文件夹不存在：逐级创建后重试
                parts = self._dav_folder().split("/")
                for i in range(1, len(parts) + 1):
                    self._dav_request("MKCOL",
                                      rel="/".join(parts[:i]) + "/")
                status, _text, err = self._dav_request(
                    "PUT", data=payload.encode("utf-8"))
            if err:
                return {"list": [self._error_item("备份到坚果云失败："
                                                 + err)]
                    + self._settings_items(),
                    "toast": "备份到坚果云失败：" + err}
            if status not in (200, 201, 204):
                return {"list": [self._error_item(
                    "备份到坚果云失败：坚果云回了 HTTP %d" % status)]
                    + self._settings_items(),
                    "toast": "备份到坚果云失败：HTTP %d" % status}
            self._local_backup()
            return {"list": [self._info_item(
                "已备份 %d 条分享链接到坚果云\n坚果云/%s"
                % (len(self.saved_shares), self._dav_rel_path()))]
                + self._settings_items(),
                "toast": "已备份 %d 条到坚果云"
                % len(self.saved_shares)}
        if action_id == "pikpak_restore_dav":
            status, text, err = self._dav_request("GET")
            if err:
                return {"list": [self._error_item("从坚果云恢复失败："
                                                 + err)]
                    + self._settings_items(),
                    "toast": "从坚果云恢复失败：" + err}
            if status == 404:
                return {"list": [self._error_item(
                    "坚果云上还没有备份（%s 不存在）："
                    "先点「备份到坚果云」" % self._dav_rel_path())]
                    + self._settings_items(),
                    "toast": "坚果云上还没有备份"}
            if status != 200:
                return {"list": [self._error_item(
                    "从坚果云恢复失败：坚果云回了 HTTP %d" % status)]
                    + self._settings_items(),
                    "toast": "从坚果云恢复失败：HTTP %d" % status}
            restored, when, cfg_count = self._restore_from(text)
            if restored is None:
                return {"list": [self._error_item("恢复失败：" + when)]
                    + self._settings_items(),
                    "toast": "恢复失败：" + when}
            when_text = ("（备份于 %s）" % time.strftime(
                "%m-%d %H:%M", time.localtime(when))) if when else ""
            return {"list": [self._info_item(
                "✅ 已从坚果云恢复 %d 条%s，现共 %d 条%s"
                % (restored, when_text, len(self.saved_shares),
                   "，配置 %d 项已还原" % cfg_count if cfg_count
                   else ""))]
                + self._settings_items(),
                "toast": "✅ 已从坚果云恢复 %d 条" % restored}
        if action_id == "pikpak_clear":
            # 二次确认，防误删
            confirm = {"vod_id": "clearconfirm|do",
                "vod_name": "确认清除全部", "vod_pic": "",
                "vod_remarks": "点这里才真清；返回即取消",
                "vod_tag": "folder"}
            return {"list": [self._error_item(
                "将清除本机全部已保存链接、账号、令牌和本地备份，"
                "回到未填状态。坚果云备份还在，可云端恢复。"
                "确定要清吗？"), confirm] + self._settings_items()}
        if action_id == "pikpak_clear_confirm":
            # 清除=回到未填状态：本地备份一并删，否则自动恢复复活
            self._store_delete("pikpak_backup")
            try:
                import os
                path = self._backup_file()
                if path and os.path.exists(path):
                    os.remove(path)
            except Exception:
                pass
            self._store_delete("pikpak_share")
            self._store_delete("pikpak_shares")
            self._store_delete("pikpak_username")
            self._store_delete("pikpak_password")
            self._store_delete("pikpak_refresh_token")
            self._store_delete("pikpak_refresh_user")
            self._store_delete("pikpak_access_token")
            self._store_delete("pikpak_access_expiry")
            self._store_delete("pikpak_ext_titles")
            self.saved_shares = []
            self.stored_refresh_token = ""
            if self._ext_set:
                return {"list": [self._info_item(
                    "壳里保存已清；ext 里填的分享链接还在，"
                    "要去掉去源设置 ext 里删")]
                    + self._settings_items()}
            self.username = ""
            self.password = ""
            self.share_id = ""
            self.share_parent = ""
            self.share_raw = ""
            self.pass_code = ""
            self._reset_session()
            return {"list": [self._info_item(
                "✅ 本机链接/账号/本地备份已清。坚果云备份还在"
                "（可云端恢复）；Download/pikpak_config.json 若存在"
                "重启会重新读入，要彻底清请手动删掉它")]
                + self._settings_items(),
                "toast": "✅ 已清除"}
        return {"toast": ""}



    def _collect_share_media(self, ctx):
        """递归收集分享内全部视频/音频（并行+时限+续挖）。

        一个文件夹上千视频的列目录很快，不用缓存；几百个
        子文件夹各放一个视频的才挖不完。只给挖不完的写
        缓存续挖，全部缓存合并一个文件，1 天全部回收。
        回 (picked, err)。
        """
        cache_dirs = []
        try:
            cache_dirs.append(
                os.path.dirname(os.path.abspath(__file__)))
        except Exception:
            pass
        cache_dirs.append(os.getcwd())
        cache_dirs.append(
            os.path.dirname(self._state_file() or "."))
        cache_dirs.extend(["/storage/emulated/0/Download",
                           "/sdcard/Download"])
        cache_dirs = list(dict.fromkeys(
            d for d in cache_dirs if d))
        cache_path = os.path.join(cache_dirs[0],
                                  "pikpak_collect_cache.json")
        cache = {}
        for d in cache_dirs:
            try:
                with open(os.path.join(
                        d, "pikpak_collect_cache.json"),
                        encoding="utf-8") as f:
                    cache = json.load(f) or {}
                cache_path = os.path.join(
                    d, "pikpak_collect_cache.json")
                break
            except Exception:
                continue
        # 1 天全部回收 + 清旧版单文件缓存
        cutoff = time.time() - 86400
        cache = {k: v for k, v in cache.items()
                 if (v or {}).get("ts", 0) >= cutoff}
        try:
            cache_dir = cache_dirs[0]
            for name in os.listdir(cache_dir):
                if name.startswith("pikpak_collect_") \
                        and name != "pikpak_collect_cache.json":
                    os.remove(os.path.join(cache_dir, name))
        except Exception:
            pass
        entry = cache.get(ctx["key"]) or {}
        state = entry.get("state")
        resumed = bool(state)
        if state and state.get("done"):
            ctx["partial"] = False
            return state.get("picked") or [], ""
        if not state:
            entries, err = self._list_share_ctx(ctx, "")
            if err or not entries:
                return None, err or "这个分享里没有文件"
            state = {"picked": [], "pending": [], "seen_files": [],
                     "seen_folders": [], "done": False}
            self._collect_absorb(state, entries, "")
        if not ctx.get("pass_code_token"):
            _e, err = self._open_share_ctx(ctx)
            if err:
                return None, err
        deadline = time.time() + 15
        from concurrent.futures import ThreadPoolExecutor
        def _list_one(folder):
            fid, fname = folder
            deeper, derr = self._list_share_detail(ctx, fid)
            if derr:
                deeper, derr = self._list_share_detail(ctx, fid)
            return (deeper or [], fname) if not derr else ([], fname)
        while state["pending"] and time.time() < deadline:
            batch = state["pending"][:24]
            state["pending"] = state["pending"][24:]
            with ThreadPoolExecutor(max_workers=32) as pool:
                for deeper, fname in pool.map(_list_one, batch):
                    self._collect_absorb(state, deeper, fname)
            if len(state["picked"]) >= 5000:
                state["pending"] = []
                break
        state["done"] = not state["pending"]
        ctx["partial"] = not state["done"]
        # 一次挖完不写缓存；挖不完/续挖完成的才写
        if ctx["partial"] or resumed:
            cache[ctx["key"]] = {"ts": time.time(), "state": state}
        else:
            cache.pop(ctx["key"], None)
        if cache:
            payload = json.dumps(cache, ensure_ascii=False)
            for d in cache_dirs:
                path = os.path.join(d, "pikpak_collect_cache.json")
                try:
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(payload)
                    # 回读校验：写成功才算数
                    if os.path.getsize(path) == len(
                            payload.encode("utf-8")):
                        break
                except Exception:
                    continue
        else:
            for d in cache_dirs:
                try:
                    os.remove(os.path.join(
                        d, "pikpak_collect_cache.json"))
                except Exception:
                    pass
        return state["picked"][:5000], ""

    @staticmethod
    def _collect_absorb(state, entries, path):
        seen_files = set(state["seen_files"])
        seen_folders = set(state["seen_folders"])
        for e in entries:
            if e["kind"] == "folder":
                if e["id"] in seen_folders:
                    continue
                if len(seen_folders) >= 1000:
                    continue
                seen_folders.add(e["id"])
                state["pending"].append(
                    [e["id"], (path + "/" + e["name"]) if path
                     else e["name"]])
            elif e["kind"] in ("video", "audio", "image", "text"):
                if e["id"] in seen_files:
                    continue
                seen_files.add(e["id"])
                item = dict(e)
                if path:
                    item["name"] = path + "/" + e["name"]
                state["picked"].append(item)
        state["seen_files"] = list(seen_files)
        state["seen_folders"] = list(seen_folders)

    def _media_lines(self, scope, entries):
        """按类型生成线路：视频三线/音乐/图片/小说。"""
        groups = {k: [e for e in entries if e["kind"] == k]
                  for k in ("video", "audio", "image", "text")}
        froms, urls = [], []
        def eps_of(items, kind):
            eps, seen = [], {}
            for e in items:
                nm = re.sub(r"[$#]", " ", e["name"])
                parts = nm.split("/")
                if len(parts) > 2:
                    nm = "/".join(parts[-2:])
                if len(nm) > 60:
                    nm = nm[-60:]
                if nm in seen:
                    seen[nm] += 1
                    nm = "%s (%d)" % (nm[:56], seen[nm])
                else:
                    seen[nm] = 1
                eps.append("%s$play|%s|%s|%s"
                           % (nm, scope, e["id"], kind))
            return eps
        if groups["video"]:
            eps = eps_of(groups["video"], "video")
            froms.extend(["原画", "流畅720", "流畅480"])
            urls.extend("#".join(e + "|" + q for e in eps)
                        for q in ("origin", "720", "480"))
        if groups["audio"]:
            froms.append("音乐")
            urls.append("#".join(eps_of(groups["audio"], "audio")))
        if groups["image"]:
            froms.append("图片")
            head = "全部图片$play|%s|picsall|image" % scope
            urls.append(head + "#" + "#".join(
                eps_of(groups["image"], "image")))
        if groups["text"]:
            froms.append("小说")
            urls.append("#".join(eps_of(groups["text"], "text")))
        return "$$$".join(froms), "$$$".join(urls)

    def _push_detail(self, raw):
        sid, parent, _code = _parse_share(raw)
        key = self._share_key(sid, parent)
        self._store_set("pikpak_push_raw", raw)
        ctx = self._share_ctx(raw)
        picked, err = self._collect_share_media(ctx)
        if err or picked is None:
            text = err or "这个分享里没有文件"
            vod = {"vod_id": raw, "vod_name": text, "vod_pic": "",
                   "vod_content": text, "vod_play_from": "PikPak解析",
                   "vod_play_url": ""}
            return {"list": [vod]}
        if not picked:
            text = "这个分享里没有可播放的视频/音频/图片/小说文件"
            vod = {"vod_id": raw, "vod_name": text, "vod_pic": "",
                   "vod_content": text, "vod_play_from": "PikPak解析",
                   "vod_play_url": ""}
            return {"list": [vod]}
        kind = next((k for k in ("video", "audio", "image",
                                  "text")
                     if any(e["kind"] == k for e in picked)),
                    picked[0]["kind"])
        scope = "col:" + key
        title = ctx.get("title") or picked[0]["name"]
        self._push_history_add(
            raw, title, len(picked), kind,
            picked[0].get("thumb") or "")
        counts = " · ".join(
            "%s %d" % (label, n) for label, n in (
                ("视频", sum(1 for e in picked
                             if e["kind"] == "video")),
                ("音频", sum(1 for e in picked
                             if e["kind"] == "audio")),
                ("图片", sum(1 for e in picked
                             if e["kind"] == "image")),
                ("小说", sum(1 for e in picked
                             if e["kind"] == "text"))) if n)
        play_from, play_url = self._media_lines(scope, picked)
        vod = {
            "vod_id": raw,
            "vod_name": title,
            "vod_pic": picked[0].get("thumb") or "",
            "type_name": {"video": "视频", "audio": "音乐",
                          "image": "图片", "text": "小说"}[kind],
            "vod_remarks": ("推送播放 · %d 个文件（%s）"
                            % (len(picked), counts)
                            + (" · 还在挖，再打开一次继续"
                               if ctx.get("partial") else "")),
            "vod_content": "来源：PikPak 分享推送（未存入「我的分享」）",
            "vod_play_from": play_from,
            "vod_play_url": play_url,
        }
        self._fill_icons([vod])
        return {"list": [vod]}

    def detailContent(self, ids):
        raw = str(ids[0]).strip() if ids else ""
        if raw.startswith("pushdetail|"):
            return self._push_detail(unquote(raw.split("|", 1)[1]))
        if "/s/" in raw and _parse_share(raw)[0]:
            # 壳推送：分享链接直接进详情，单条快速播放，
            # 不添加到「我的分享」
            return self._push_detail(raw)
        if raw.startswith("{") and "actionId" in raw:
            # 壳不支持 action 契约、把卡片当详情打开：
            # 删除类直接执行并汇报；输入类说明兜底填法，不假装填上了
            try:
                payload = json.loads(raw)
            except Exception:
                payload = {}
            action_id = str(payload.get("actionId") or "")
            if action_id.startswith("pikpak_delete_share"):
                # 用户点「删除这条」即执行（只删本机保存的链接，
                # 不影响分享本身）
                self.action(raw)
                text = "已删除这条已保存链接。返回「我的分享」查看剩余链接。"
                vod = {"vod_id": raw, "vod_name": "已删除",
                       "vod_pic": "", "vod_content": text,
                       "vod_play_from": "PikPak解析", "vod_play_url": ""}
                return {"list": [vod]}
            if action_id.startswith(("pikpak_backup", "pikpak_restore",
                                     "pikpak_clear")):
                # 备份/恢复/清除被壳当详情打开：直接执行，
                # 结果写进详情，不再点了没反应
                result = self.action(raw)
                text = result.get("toast") or ""
                if not text and result.get("list"):
                    text = result["list"][0].get("vod_name", "")
                vod = {"vod_id": raw, "vod_name": text or "已执行",
                       "vod_pic": "", "vod_content": text,
                       "vod_play_from": "PikPak解析", "vod_play_url": ""}
                return {"list": [vod]}
            text = ("这个壳不支持脚本内输入卡，换个填法：\n"
                    "· 分享链接：去搜索框直接粘贴链接，搜出来就是列表；"
                    "或填到源设置 ext 里（可多条）\n"
                    "· 补提取码：搜索框搜「提取码1 abcd」（序号见"
                    "「我的分享」列表）\n"
                    "· 删除链接：搜索框搜「删除分享1」\n"
                    "· 登录网盘：搜索框搜「邮箱$$$密码」\n"
                    + self._account_status_text())
            vod = {"vod_id": raw, "vod_name": "填链接/登录说明",
                   "vod_pic": "", "vod_content": text,
                   "vod_play_from": "PikPak解析", "vod_play_url": ""}
            return {"list": [vod]}
        if raw.startswith("error|") or raw.startswith("other|"):
            text = unquote(raw.split("|", 1)[1])
            vod = {"vod_id": raw, "vod_name": text, "vod_pic": "",
                   "vod_content": text, "vod_play_from": "PikPak解析",
                   "vod_play_url": ""}
            return {"list": [vod]}
        parts = raw.split("|")
        if len(parts) == 6 and parts[0] == "file":
            _, scope, _fp, parent_id, file_id, kind = parts
        elif len(parts) == 5 and parts[0] == "file":
            _, scope, parent_id, file_id, kind = parts
        else:
            vod = {"vod_id": raw, "vod_name": "PikPak解析", "vod_pic": "",
                   "vod_content": "条目认不出，返回列表重新打开",
                   "vod_play_from": "PikPak解析", "vod_play_url": ""}
            return {"list": [vod]}
        entries, err = self._list(scope, parent_id)
        if err:
            vod = {"vod_id": raw, "vod_name": err, "vod_pic": "",
                   "vod_content": err, "vod_play_from": "PikPak解析",
                   "vod_play_url": ""}
            return {"list": [vod]}
        # 同文件夹媒体按类型分线路（视频/音乐/图片/小说）
        siblings = [e for e in entries
                    if e["kind"] in ("video", "audio",
                                     "image", "text")]
        current = next((e for e in siblings if e["id"] == file_id), None)
        if current is None:
            vod = {"vod_id": raw, "vod_name": "文件不在了", "vod_pic": "",
                   "vod_content": "这个文件可能已被删除或移动",
                   "vod_play_from": "PikPak解析", "vod_play_url": ""}
            return {"list": [vod]}
        # 点选的那条在自己线路排第一，队列从它开始续播
        siblings.sort(key=lambda e: 0 if e["id"] == file_id else 1)
        title = current["name"]
        if kind in ("audio", "text"):
            title = re.sub(r"\.[A-Za-z0-9]+$", "", title)
        label = {"video": "视频", "audio": "音乐",
                 "image": "图片", "text": "小说"}[kind]
        play_from, play_url = self._media_lines(scope, siblings)
        vod = {
            "vod_id": raw,
            "vod_name": title,
            "vod_pic": current["thumb"],
            "type_name": label,
            "vod_remarks": label + " · " + _size_text(current["size"]),
            "vod_content": "来源：PikPak %s" % (
                "网盘" if scope == "drive" else "分享"),
            "vod_play_from": play_from,
            "vod_play_url": play_url,
        }
        return {"list": [vod]}

    def searchContent(self, key, quick, pg="1"):
        result = self._search_impl(key, quick, pg)
        if isinstance(result, dict):
            self._fill_icons(result.get("list"))
        return result

    def _search_impl(self, key, quick, pg="1"):
        raw = str(key or "").strip()
        if not raw:
            return self._page([])
        # 搜索框直接粘贴分享链接：认出就保存并出文件列表（导入即用）
        if "/s/" in raw and _parse_share(raw)[0]:
            items = self._add_share_flow(raw)
            if items is not None:
                return self._page(items)
        # 壳不支持输入卡时的登录兜底：搜索框搜「邮箱$$$密码」
        # （坚果云命令也带 $$$，靠首段是纯邮箱区分）
        if "$$$" in raw and re.fullmatch(
                r"\S+@\S+", raw.split("$$$")[0].strip()):
            username, _, password = raw.partition("$$$")
            if username.strip() and password:
                self._apply_account(username.strip(), password)
                self._save_state()
                return self._scope_page("drive", "")
        if raw in ("登录", "账号", "设置", "pikpak登录", "PikPak登录"):
            return self._page(self._settings_items())
        # 不弹窗的壳（OK影视等）搜索框命令兜底：全部设置可搜
        m = re.fullmatch(r"(?:设置)?备份路径\s*[:： ]\s*(.+)", raw)
        if m:
            result = self.action(json.dumps(
                {"actionId": "pikpak_backup_path",
                 "input": {"backup_path": m.group(1).strip()}},
                ensure_ascii=False))
            return self._page(result.get("list", []))
        m = re.fullmatch(r"坚果云\s+(.+)", raw)
        if m and "$$$" in m.group(1):
            parts = m.group(1).split("$$$")
            result = self.action(json.dumps(
                {"actionId": "pikpak_dav_config",
                 "input": {"dav_user": parts[0].strip(),
                           "dav_pass": parts[1] if len(parts) > 1 else "",
                           "dav_path": parts[2].strip()
                           if len(parts) > 2 else self._dav_folder()}},
                ensure_ascii=False))
            return self._page(result.get("list", []))
        if raw in ("生成配置模板", "配置模板"):
            return self._page(self._config_template_items())
        cmd_map = {"本地备份": "pikpak_backup_local",
                   "本地恢复": "pikpak_restore_local",
                   "坚果云备份": "pikpak_backup_dav",
                   "坚果云恢复": "pikpak_restore_dav"}
        if raw in cmd_map:
            result = self.action(json.dumps(
                {"actionId": cmd_map[raw]}, ensure_ascii=False))
            return self._page(result.get("list", []))
        if "refresh_token" in raw or \
                re.fullmatch(r"[A-Za-z0-9._\-]{40,}", raw):
            result = self.action(json.dumps(
                {"actionId": "pikpak_refresh_token",
                 "input": {"refresh_token": raw}}, ensure_ascii=False))
            return self._page(result.get("list", []))
        # 壳不支持输入卡时的管理兜底（序号见「我的分享」列表）
        m = re.fullmatch(r"删除分享\s*(\d+)", raw)
        if m:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(self.saved_shares):
                entry = self.saved_shares[idx]
                key = self._share_key(*_parse_share(entry["raw"])[:2])
                self.action(json.dumps(
                    {"actionId": "pikpak_delete_share:" + key},
                    ensure_ascii=False))
            return self._page(self._my_shares_items())
        m = re.fullmatch(r"提取码\s*(\d+)\s*[:： ]\s*([A-Za-z0-9]{4,16})",
                         raw)
        if m:
            idx = int(m.group(1)) - 1
            if 0 <= idx < len(self.saved_shares):
                entry = self.saved_shares[idx]
                key = self._share_key(*_parse_share(entry["raw"])[:2])
                result = self.action(json.dumps(
                    {"actionId": "pikpak_edit_share:" + key,
                     "input": {"share": entry["raw"],
                               "pass_code": m.group(2)}},
                    ensure_ascii=False))
                return self._page(result.get("list", []))
            return self._page(self._my_shares_items())
        items, total, err = self._cse_search(raw, pg)
        if items:
            page = max(1, int(pg or 1))
            return {"list": items, "page": page,
                    "pagecount": max(page, (total + 9) // 10),
                    "limit": 10, "total": total}
        if err and int(pg or 1) > 1:
            return {"list": [self._error_item(err)], "page": int(pg),
                    "pagecount": int(pg), "limit": 10, "total": 0}
        needle = raw.lower()
        items = []
        scopes = []
        if self.username:
            scopes.append("drive")
        # 合集逐个搜根目录（ext 优先的都在里面）；没有合集才搜当前分享
        coll_scopes = ["col:" + c["key"] for c in self._collections()]
        scopes.extend(coll_scopes)
        if self.share_id and not coll_scopes:
            scopes.append("share")
        for scope in scopes:
            parent_id = self._root_parent(scope)
            entries, err = self._list(scope, parent_id)
            if err:
                continue
            matched = [e for e in entries if needle in e["name"].lower()]
            items.extend(self._items(scope, parent_id, matched))
        if err:
            items.insert(0, self._error_item(
                err + "；下面是本机合集/网盘里的匹配"))
        return self._page(items)

    # ---------- 取链播放 ----------
    @staticmethod
    def _pick_link(info, quality="origin"):
        direct = str((info or {}).get("web_content_link") or "")
        origin = direct if direct.startswith("http") else ""
        transcodes = []
        for m in (info or {}).get("medias") or []:
            url = str(((m or {}).get("link") or {}).get("url") or "")
            if not url.startswith("http"):
                continue
            if (m or {}).get("is_origin") or str(
                    (m or {}).get("category") or "") == "category_origin":
                origin = origin or url
            else:
                h = int(((m or {}).get("video") or {}).get("height")
                        or 0)
                transcodes.append((h, url))
        if quality in ("720", "480") and transcodes:
            want = int(quality)
            under = [(h, u) for h, u in transcodes if h <= want]
            if under:
                return max(under)[1]
            return min(transcodes)[1]
        if origin:
            return origin
        if transcodes:
            return max(transcodes)[1]
        return ""

    def _file_link(self, scope, file_id, kind, quality="origin"):
        if scope == "drive":
            err = self._login()
            if err:
                return "", err
            url = (API_HOST + "/drive/v1/files/" + quote(file_id, safe="")
                   + "?usage=FETCH")
            data, err = self._authed_get(url, "GET:/drive/v1/files", auth=True)
            if err:
                return "", err
            link = self._pick_link(data, quality)
        else:
            if scope.startswith("col:"):
                coll = self._resolve_collection(scope[4:])
                if coll is None:
                    return "", "这个合集不在了（ext 或已保存链接里没有它）"
                ctx = self._share_ctx(coll["raw"])
            else:
                ctx = self._current_ctx()
            if not ctx["pass_code_token"]:
                _, err = self._open_share_ctx(ctx)
                if err:
                    return "", err
                if scope == "share":
                    self.pass_code_token = ctx["pass_code_token"]
            q = ("share_id=%s&file_id=%s&pass_code_token=%s" % (
                quote(ctx["sid"], safe=""), quote(file_id, safe=""),
                quote(ctx["pass_code_token"], safe="")))
            data, err = self._authed_get(
                API_HOST + "/drive/v1/share/file_info?" + q,
                "GET:/drive/v1/share/file_info")
            if err:
                return "", err
            link = self._pick_link(
                (data or {}).get("file_info") or {}, quality)
        if link:
            return link, ""
        if scope != "drive" and kind == "audio":
            return "", ("PikPak 免登录不给音频直链（只给视频），这首播不了；"
                        "登录网盘里的音频可以播")
        if kind == "video":
            return "", "这个视频 PikPak 没给直链（可能还在转码或被限制）"
        return "", "这个文件拿不到直链，播不了"

    def playerContent(self, flag, id, vipFlags):
        raw = str(id or "").strip()
        # 私有协议直达（壳回传时原样给回）
        if raw.startswith(("music://", "pics://", "novel://")):
            return {"parse": 0, "url": raw, "header": ""}
        parts = raw.split("|")
        if len(parts) not in (4, 5) or parts[0] != "play":
            return {"parse": 0, "url": "", "header": ""}
        _, scope, file_id, kind = parts[:4]
        quality = parts[4] if len(parts) == 5 else "origin"
        header = ("User-Agent: %s\nReferer: https://mypikpak.com/"
                  % UA)
        if kind == "image" and file_id == "picsall":
            return self._pics_all(scope)
        link, err = self._file_link(scope, file_id, kind, quality)
        if not link:
            return {"parse": 0, "url": "", "header": "", "msg": err}
        if kind == "audio" or flag == "音乐":
            return {"parse": 0, "url": "music://" + link,
                    "header": header}
        if kind == "image" or flag == "图片":
            return {"parse": 0, "url": "pics://" + link,
                    "header": header}
        if kind == "text" or flag == "小说":
            return self._novel(link)
        return {"parse": 0, "url": link, "header": header}

    def _pics_all(self, scope):
        """图片线路「全部图片」：pics://图1&&图2&&..."""
        images = []
        if scope.startswith("col:"):
            coll = self._resolve_collection(scope[4:])
            if coll is None:
                return {"parse": 0, "url": "", "header": "",
                        "msg": "这个合集不在了"}
            ctx = self._share_ctx(coll["raw"])
            picked, err = self._collect_share_media(ctx)
            if err or not picked:
                return {"parse": 0, "url": "", "header": "",
                        "msg": err or "没有图片"}
            images = [e for e in picked if e["kind"] == "image"]
        if not images:
            return {"parse": 0, "url": "", "header": "",
                    "msg": "没有图片"}
        from concurrent.futures import ThreadPoolExecutor
        def _one(e):
            link, _err = self._file_link(scope, e["id"], "image")
            return link
        with ThreadPoolExecutor(max_workers=16) as pool:
            links = [x for x in pool.map(_one, images[:300]) if x]
        if not links:
            return {"parse": 0, "url": "", "header": "",
                    "msg": "图片直链取不到"}
        return {"parse": 0, "url": "pics://" + "&&".join(links),
                "header": "User-Agent: %s\n"
                          "Referer: https://mypikpak.com/" % UA}

    def _novel(self, link):
        """小说线路：下载 txt，novel://{title,content}。"""
        try:
            resp = self._sess().get(
                link, headers={"User-Agent": UA},
                timeout=30, stream=True)
            raw = resp.raw.read(4 * 1024 * 1024)
        except Exception as exc:
            return {"parse": 0, "url": "", "header": "",
                    "msg": "小说下载失败：%s" % exc}
        text = ""
        for enc in ("utf-8", "gb18030", "big5"):
            try:
                text = raw.decode(enc)
                break
            except Exception:
                continue
        if not text:
            text = raw.decode("utf-8", "ignore")
        text = text[:200000]
        payload = json.dumps(
            {"title": "小说",
             "content": text.replace("$", "￥").replace("#", "＃")},
            ensure_ascii=False)
        return {"parse": 0, "url": "novel://" + payload,
                "header": ""}
