# -*- coding: utf-8 -*-
"""X/Twitter 推文媒体下载核心逻辑：图片原图 + 最高画质视频/GIF。

解析走公开的 fxtwitter 接口（免登录、免 Cookie）：
    GET https://api.fxtwitter.com/status/<推文ID>

画质策略（清晰度拉满）：
  * 图片：强制 name=orig（原图）。
  * 视频/GIF：在所有 mp4 格式里选码率最高的 H.264 版本；
    没有 mp4 直链时才走 m3u8，并自动选最高码率的清晰度，下载后合并为 mp4。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36"
)
HEADERS = {"User-Agent": UA, "Accept": "*/*"}
API_TEMPLATE = "https://api.fxtwitter.com/status/{id}"

TWEET_URL_RE = re.compile(
    r"(?:https?://)?(?:[\w-]+\.)*(?:x|twitter|vxtwitter|fxtwitter|fixvx|twittpr)\.com/"
    r"(?:[^\s/]+/)*status(?:es)?/(\d+)",
    re.I,
)
DIGITS_RE = re.compile(r"^\d{5,25}$")
RES_RE = re.compile(r"/(\d{2,5})x(\d{2,5})(?:/|$)")
CT_EXT = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/gif": "gif",
    "video/mp4": "mp4",
}


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------

@dataclass
class MediaJob:
    kind: str                 # photo / video / gif
    url: str                  # 下载地址（图片=orig 原图；视频=最高码率 mp4 或 m3u8）
    is_hls: bool = False
    ext: str = "jpg"          # 图片扩展名（视频固定 mp4）
    width: int = 0
    height: int = 0
    bitrate: int = 0
    quality: str = ""         # 人类可读的画质说明
    index: int = 1


@dataclass
class TweetMedia:
    input_url: str
    tweet_id: str = ""
    author: str = ""
    text: str = ""
    url: str = ""
    ok: bool = False
    error: str = ""
    note: str = ""
    items: List[MediaJob] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 输入解析
# ---------------------------------------------------------------------------

def parse_input_text(text: str) -> Tuple[List[Tuple[str, str]], List[str]]:
    """从多行文本里提取推文链接。

    返回 (links, invalid)：
      links   = [(推文ID, 原始链接文本), ...]，按输入顺序去重
      invalid = 认不出来的行
    """
    links: List[Tuple[str, str]] = []
    invalid: List[str] = []
    seen = set()
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        found = False
        for m in TWEET_URL_RE.finditer(line):
            found = True
            tid = m.group(1)
            if tid not in seen:
                seen.add(tid)
                links.append((tid, m.group(0)))
        if not found:
            if DIGITS_RE.match(line):
                if line not in seen:
                    seen.add(line)
                    links.append((line, line))
            else:
                invalid.append(line)
    return links, invalid


def original_photo_url(url: str) -> str:
    """把 pbs.twimg.com 图片地址改成 name=orig 原图地址。"""
    p = urlparse(url)
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if k.lower() != "name"]
    q.append(("name", "orig"))
    return urlunparse(p._replace(query=urlencode(q)))


# ---------------------------------------------------------------------------
# 代理 / 会话
# ---------------------------------------------------------------------------

def detect_proxy() -> Optional[Dict[str, str]]:
    """读取环境变量 / Windows 系统代理 / 常见本地代理端口。"""
    for key in (
        "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy",
        "ALL_PROXY", "all_proxy",
    ):
        value = os.environ.get(key)
        if value and value.strip():
            value = value.strip()
            return {"http": value, "https": value}

    if os.name == "nt":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            ) as key:
                try:
                    enabled, _ = winreg.QueryValueEx(key, "ProxyEnable")
                except FileNotFoundError:
                    enabled = 0
                try:
                    server, _ = winreg.QueryValueEx(key, "ProxyServer")
                except FileNotFoundError:
                    server = ""
                if enabled and server:
                    parts = {}
                    for seg in str(server).split(";"):
                        seg = seg.strip()
                        if not seg:
                            continue
                        if "=" in seg:
                            name, val = seg.split("=", 1)
                            parts[name.strip().lower()] = val.strip()
                        else:
                            parts["http"] = seg
                            parts["https"] = seg

                    def fix(v: str) -> str:
                        return v if v.lower().startswith("http") else "http://" + v

                    proxies = {}
                    if parts.get("http"):
                        proxies["http"] = fix(parts["http"])
                    if parts.get("https"):
                        proxies["https"] = fix(parts["https"])
                    if proxies:
                        return proxies
        except Exception:
            pass

    for port in (7897, 7890, 10809, 1080, 7891, 8889):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.15):
                pass
            value = f"http://127.0.0.1:{port}"
            return {"http": value, "https": value}
        except OSError:
            continue
    return None


def make_sessions(proxy_mode: str = "auto", manual_proxy: str = ""):
    """返回 (主 session, 直连回退 session)。"""
    primary = requests.Session()
    primary.headers.update({"User-Agent": UA})
    if proxy_mode == "direct":
        primary.trust_env = False
        primary.proxies = {}
    elif proxy_mode == "manual" and manual_proxy.strip():
        value = manual_proxy.strip()
        if not value.lower().startswith("http"):
            value = "http://" + value
        primary.proxies = {"http": value, "https": value}
    else:
        proxies = detect_proxy()
        if proxies:
            primary.proxies.update(proxies)

    direct = requests.Session()
    direct.headers.update({"User-Agent": UA})
    direct.trust_env = False
    direct.proxies = {}
    return primary, direct


# ---------------------------------------------------------------------------
# fxtwitter 接口解析
# ---------------------------------------------------------------------------

def _fetch_tweet_json(tweet_id: str, sessions) -> Tuple[Optional[dict], Optional[str]]:
    url = API_TEMPLATE.format(id=tweet_id)
    errors: List[str] = []
    for sess in sessions:
        for attempt in range(2):
            try:
                resp = sess.get(url, headers={"User-Agent": UA, "Accept": "application/json"},
                                timeout=(15, 30))
                code = resp.status_code
                if code == 200:
                    try:
                        data = resp.json()
                    except ValueError:
                        errors.append("接口返回内容无法解析")
                        break
                    api_code = data.get("code", 200)
                    tweet = data.get("tweet")
                    if api_code == 200 and isinstance(tweet, dict):
                        return tweet, None
                    msg = str(data.get("message") or "")
                    if api_code == 404:
                        return None, "推文不存在或已被删除"
                    if api_code in (401, 403):
                        return None, "推文不可见（私密账号或受限）"
                    return None, f"接口返回错误：{msg or api_code}"
                if code == 404:
                    return None, "推文不存在或已被删除"
                if code == 403:
                    return None, "推文不可见（私密账号或受限）"
                if code == 429:
                    errors.append("请求太频繁（HTTP 429）")
                    time.sleep(1.5)
                    continue
                errors.append(f"HTTP {code}")
            except requests.RequestException as exc:
                errors.append(str(exc)[:120])
                time.sleep(0.4)
    return None, "解析失败：" + (errors[-1] if errors else "网络错误") + "（检查网络/代理）"


def _fmt_quality(width: int, height: int, bitrate: int) -> str:
    parts: List[str] = []
    if width and height:
        parts.append(f"{width}x{height}")
    if bitrate:
        if bitrate >= 1_000_000:
            parts.append(f"{bitrate / 1e6:.1f} Mbps")
        else:
            parts.append(f"{bitrate / 1000:.0f} kbps")
    return " · ".join(parts)


def _fmt_res(url: str, fallback_w: int = 0, fallback_h: int = 0) -> Tuple[int, int]:
    m = RES_RE.search(urlparse(url).path)
    if m:
        return int(m.group(1)), int(m.group(2))
    return int(fallback_w or 0), int(fallback_h or 0)


def _photo_ext(url: str, fmt: str = "") -> str:
    fmt = (fmt or "").strip().lower()
    if fmt in ("jpg", "jpeg", "png", "webp", "gif"):
        return "jpg" if fmt == "jpeg" else fmt
    q = dict(parse_qsl(urlparse(url).query))
    f = (q.get("format") or "").lower()
    if f in ("jpg", "jpeg", "png", "webp", "gif"):
        return "jpg" if f == "jpeg" else f
    ext = Path(urlparse(url).path).suffix.lower().lstrip(".")
    return "jpg" if ext == "jpeg" else (ext if ext in ("jpg", "png", "webp", "gif") else "jpg")


def pick_best_video(item: dict):
    """从一条视频/GIF 媒体里挑最高画质的下载地址。

    返回 (url, is_hls, quality, width, height, bitrate) 或 None。
    规则：所有 mp4 里优先 H.264（兼容性最好），按 码率 > 分辨率面积 > 文件大小 取最大；
    没有 mp4 时才退回 m3u8（下载时再选最高码率子流）。
    """
    formats = item.get("formats") or []
    main_url = (item.get("url") or "").strip()
    item_w = int(item.get("width") or 0)
    item_h = int(item.get("height") or 0)

    mp4s: List[dict] = []
    m3u8_urls: List[str] = []
    for f in formats:
        if not isinstance(f, dict):
            continue
        u = (f.get("url") or "").strip()
        if not u:
            continue
        path = urlparse(u).path.lower()
        container = (f.get("container") or "").lower()
        if container == "mp4" or path.endswith(".mp4"):
            mp4s.append(f)
        elif container == "m3u8" or path.endswith(".m3u8"):
            m3u8_urls.append(u)

    if not mp4s and main_url:
        mp = urlparse(main_url).path.lower()
        if mp.endswith(".mp4"):
            mp4s.append({"url": main_url, "bitrate": 0, "codec": "",
                         "width": item_w, "height": item_h})
        elif mp.endswith(".m3u8"):
            m3u8_urls.append(main_url)

    def score(f: dict):
        w, h = _fmt_res(f.get("url") or "", f.get("width") or 0, f.get("height") or 0)
        return (int(f.get("bitrate") or 0), w * h, int(f.get("size") or 0))

    if mp4s:
        h264 = [f for f in mp4s
                if (f.get("codec") or "").strip().lower() in ("", "h264", "avc1")]
        pool = h264 or mp4s
        best = max(pool, key=score)
        w, h = _fmt_res(best.get("url") or "", best.get("width") or item_w,
                        best.get("height") or item_h)
        if not w or not h:
            w, h = item_w, item_h
        br = int(best.get("bitrate") or 0)
        q = _fmt_quality(w, h, br) or "最高画质 mp4"
        return best["url"], False, q, w, h, br

    if m3u8_urls:
        return m3u8_urls[0], True, "HLS 流（自动选最高码率清晰度）", item_w, item_h, 0

    if main_url:
        return main_url, (".m3u8" in urlparse(main_url).path.lower()), "原画", item_w, item_h, 0
    return None


def build_media_jobs(tweet: dict) -> List[MediaJob]:
    media = tweet.get("media") or {}
    all_items = media.get("all")
    if not all_items:
        all_items = list(media.get("photos") or []) + list(media.get("videos") or [])
    jobs: List[MediaJob] = []
    for item in all_items:
        if not isinstance(item, dict):
            continue
        typ = (item.get("type") or "").lower()
        url = (item.get("url") or "").strip()
        formats = item.get("formats") or []
        is_photo = typ == "photo" or (
            typ == "gif" and not formats and url and "video.twimg.com" not in url
        )
        if is_photo:
            if not url:
                continue
            w = int(item.get("width") or 0)
            h = int(item.get("height") or 0)
            quality = (_fmt_quality(w, h, 0) + " 原图") if (w and h) else "原图"
            jobs.append(MediaJob(
                kind="photo", url=original_photo_url(url),
                ext=_photo_ext(url, item.get("format") or ""),
                width=w, height=h, quality=quality, index=len(jobs) + 1,
            ))
            continue
        best = pick_best_video(item)
        if not best:
            continue
        vurl, is_hls, quality, w, h, br = best
        jobs.append(MediaJob(
            kind=("gif" if typ == "gif" else "video"), url=vurl, is_hls=is_hls,
            ext="mp4", width=w, height=h, bitrate=br, quality=quality,
            index=len(jobs) + 1,
        ))
    return jobs


def resolve_tweet(tweet_id: str, sessions) -> TweetMedia:
    tweet, err = _fetch_tweet_json(tweet_id, sessions)
    if tweet is None:
        return TweetMedia(input_url=tweet_id, tweet_id=tweet_id, error=err or "解析失败")
    tm = TweetMedia(input_url=tweet_id, tweet_id=str(tweet.get("id") or tweet_id), ok=True)
    author = tweet.get("author") or {}
    tm.author = sanitize_name(str(author.get("screen_name") or "unknown")) or "unknown"
    tm.text = " ".join(str(tweet.get("text") or "").split())
    tm.url = str(tweet.get("url") or f"https://x.com/i/status/{tweet_id}")
    tm.items = build_media_jobs(tweet)
    if not tm.items:
        quote = tweet.get("quote") or {}
        qmedia = quote.get("media") or {}
        if qmedia.get("all") or qmedia.get("photos") or qmedia.get("videos"):
            tm.note = "这条推文自己没有图片/视频（媒体在引用的推文里，可把引用推文链接也贴进来）"
    return tm


# ---------------------------------------------------------------------------
# 文件命名
# ---------------------------------------------------------------------------

def sanitize_name(name: str) -> str:
    cleaned = re.sub(r"[^\w.-]+", "_", (name or "").strip(), flags=re.UNICODE)
    return cleaned.strip("._")[:80]


def tweet_folder_name(tm: TweetMedia) -> str:
    author = sanitize_name(tm.author) or "unknown"
    return f"{author}_{tm.tweet_id}"


def media_base_name(tweet_id: str, index: int, total: int) -> str:
    return f"{tweet_id}_{index}" if total > 1 else tweet_id


def find_existing(dest_dir: Path, base_name: str) -> Optional[Path]:
    if not dest_dir.is_dir():
        return None
    try:
        for p in dest_dir.glob(base_name + ".*"):
            if p.is_file() and not p.name.endswith(".part") and p.stat().st_size > 0:
                return p
    except OSError:
        pass
    return None


def job_label(job: MediaJob) -> str:
    kind = {"photo": "图片", "video": "视频", "gif": "GIF"}.get(job.kind, job.kind)
    return f"{kind} · {job.quality}" if job.quality else kind


# ---------------------------------------------------------------------------
# 直链下载
# ---------------------------------------------------------------------------

def _unlink(path: Path):
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def _download_file(url: str, dest: Path, sessions,
                   timeout=(20, 90),
                   on_bytes: Optional[Callable[[int], None]] = None) -> Optional[str]:
    """流式下载到 dest，成功返回 None，失败返回错误字符串。"""
    dest = Path(dest)
    last_err = ""
    for sess in sessions:
        for _attempt in range(2):
            try:
                with sess.get(url, headers=HEADERS, stream=True, timeout=timeout) as resp:
                    sc = resp.status_code
                    if sc != 200:
                        last_err = f"HTTP {sc}"
                        if sc in (403, 404):
                            break
                        continue
                    ct = (resp.headers.get("Content-Type") or "").lower()
                    if "text/html" in ct:
                        last_err = "返回了网页而不是文件（可能被拦截或需要代理）"
                        break
                    done = 0
                    with open(dest, "wb") as f:
                        for chunk in resp.iter_content(chunk_size=256 * 1024):
                            if not chunk:
                                continue
                            f.write(chunk)
                            done += len(chunk)
                            if on_bytes:
                                on_bytes(done)
                    if done <= 0:
                        last_err = "下载内容为空"
                        continue
                    return None
            except requests.RequestException as exc:
                last_err = str(exc)[:160]
                time.sleep(0.2)
    return last_err or "下载失败"


def download_media(job: MediaJob, dest_dir: Path, base_name: str, sessions,
                   progress_cb: Optional[Callable[[float, int, int], None]] = None) -> Path:
    """下载单个媒体，返回最终保存路径。progress_cb(frac 0~1, done_bytes, total_bytes)。"""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    if job.is_hls:
        return download_hls_video(job.url, dest_dir, base_name, sessions, progress_cb)

    last_err = ""
    for sess in sessions:
        for _attempt in range(2):
            try:
                with sess.get(job.url, headers=HEADERS, stream=True, timeout=(20, 120)) as resp:
                    sc = resp.status_code
                    if sc != 200:
                        last_err = f"HTTP {sc}"
                        if sc in (403, 404):
                            break
                        continue
                    ct = (resp.headers.get("Content-Type") or "").lower().split(";")[0].strip()
                    if "text/html" in ct:
                        last_err = "返回了网页而不是文件（可能被拦截或需要代理）"
                        break
                    ext = job.ext
                    if job.kind == "photo":
                        ext = CT_EXT.get(ct, ext)
                    else:
                        ext = "mp4"
                    dest = dest_dir / f"{base_name}.{ext}"
                    tmp = dest_dir / f"{base_name}.{ext}.part"
                    total = int(resp.headers.get("Content-Length") or 0)
                    done = 0
                    with open(tmp, "wb") as f:
                        for chunk in resp.iter_content(chunk_size=256 * 1024):
                            if not chunk:
                                continue
                            f.write(chunk)
                            done += len(chunk)
                            if progress_cb:
                                progress_cb((done / total) if total else 0.0, done, total)
                    if done <= 0:
                        last_err = "下载内容为空"
                        _unlink(tmp)
                        continue
                    os.replace(tmp, dest)
                    if progress_cb:
                        progress_cb(1.0, done, total or done)
                    return dest
            except requests.RequestException as exc:
                last_err = str(exc)[:160]
                time.sleep(0.2)
    raise RuntimeError(last_err or "下载失败")


# ---------------------------------------------------------------------------
# m3u8（HLS）兜底支持
# ---------------------------------------------------------------------------

def parse_master_playlist(text: str, base_url: str) -> List[dict]:
    """解析 master m3u8，按带宽从高到低返回 [{bandwidth, url, resolution}]。"""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    variants: List[dict] = []
    seen = set()
    for i, line in enumerate(lines):
        if not line.upper().startswith("#EXT-X-STREAM-INF"):
            continue
        bw = 0
        m = re.search(r"(?<![A-Z-])BANDWIDTH=(\d+)", line)
        if m:
            bw = int(m.group(1))
        res = ""
        mr = re.search(r"RESOLUTION=(\d+x\d+)", line)
        if mr:
            res = mr.group(1)
        j = i + 1
        while j < len(lines) and lines[j].startswith("#"):
            j += 1
        if j < len(lines):
            url = urljoin(base_url, lines[j])
            if url in seen:
                continue
            seen.add(url)
            variants.append({"bandwidth": bw, "url": url, "resolution": res})
    variants.sort(key=lambda v: -v["bandwidth"])
    return variants


def parse_audio_renditions(text: str, base_url: str) -> List[str]:
    """解析 master m3u8 里独立的音频流（TYPE=AUDIO），按质量从高到低返回 URL。"""
    out: List[Tuple[int, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line.upper().startswith("#EXT-X-MEDIA:"):
            continue
        if "TYPE=AUDIO" not in line.upper():
            continue
        m = re.search(r'URI="([^"]+)"', line)
        if not m:
            continue
        score = 0
        mg = re.search(r'GROUP-ID="([^"]+)"', line)
        if mg:
            nums = re.findall(r"\d+", mg.group(1))
            if nums:
                score = int(nums[-1])
        mb = re.search(r"(?<![A-Z-])BANDWIDTH=(\d+)", line)
        if mb:
            score = max(score, int(mb.group(1)))
        out.append((score, urljoin(base_url, m.group(1))))
    out.sort(key=lambda x: -x[0])
    return [u for _, u in out]


def parse_media_playlist(text: str, base_url: str) -> List[Tuple[str, str]]:
    """解析媒体 m3u8，返回 [(kind, url)]，kind 为 map 或 seg。"""
    entries: List[Tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.upper().startswith("#EXT-X-MAP"):
            m = re.search(r'URI="([^"]+)"', line)
            if m:
                entries.append(("map", urljoin(base_url, m.group(1))))
        elif not line.startswith("#"):
            entries.append(("seg", urljoin(base_url, line)))
    return entries


def _playlist_encrypted(text: str) -> bool:
    for raw in text.splitlines():
        line = raw.strip().upper()
        if line.startswith("#EXT-X-KEY") and "METHOD=NONE" not in line:
            return True
    return False


def _get_text(url: str, sessions) -> Tuple[Optional[str], str]:
    last_err = ""
    for sess in sessions:
        try:
            resp = sess.get(url, headers=HEADERS, timeout=(15, 45))
            if resp.status_code != 200:
                last_err = f"HTTP {resp.status_code}"
                continue
            text = resp.text
            if "#EXTM3U" in text.upper():
                return text, ""
            last_err = "不是有效的 m3u8"
        except requests.RequestException as exc:
            last_err = str(exc)[:120]
    return None, last_err or "请求失败"


def _concat_files(paths: List[Path], dest: Path):
    with open(dest, "wb") as out:
        for p in paths:
            with open(p, "rb") as src:
                shutil.copyfileobj(src, out, length=1024 * 1024)


def find_ffmpeg() -> Optional[str]:
    try:
        import imageio_ffmpeg
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and os.path.exists(exe):
            return exe
    except Exception:
        pass
    return shutil.which("ffmpeg")


def _run_ffmpeg(ffmpeg: str, inputs: List[Path], out_tmp: Path) -> bool:
    cmd = [ffmpeg, "-y", "-loglevel", "error"]
    for p in inputs:
        if str(p).lower().endswith(".m3u8"):
            # 只有 HLS 本地播放列表才需要放行扩展名/协议；mp4 输入带这些参数会报
            # "Option allowed_extensions not found" 直接失败。
            cmd += ["-allowed_extensions", "ALL",
                    "-protocol_whitelist", "file,crypto,data,http,https,tcp,tls"]
        cmd += ["-i", str(p)]
    if len(inputs) >= 2:
        cmd += ["-map", "0:v:0", "-map", "1:a:0"]
    cmd += ["-c", "copy", "-movflags", "+faststart", str(out_tmp)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    except Exception:
        return False
    return proc.returncode == 0


def download_hls_video(
    m3u8_url: str,
    dest_dir: Path,
    base_name: str,
    sessions,
    progress_cb: Optional[Callable[[float, int, int], None]] = None,
) -> Path:
    """下载 m3u8（HLS）：选最高码率子流，下载分片并合成 mp4（失败回退 .ts）。"""
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)

    media_text, err = _get_text(m3u8_url, sessions)
    if not media_text:
        raise RuntimeError(f"m3u8 获取失败：{err}")

    audio_url = ""
    audio_text = ""
    media_url = m3u8_url
    if "#EXT-X-STREAM-INF" in media_text.upper():
        master_text = media_text
        variants = parse_master_playlist(master_text, m3u8_url)
        if not variants:
            raise RuntimeError("m3u8 里没有可用的清晰度")
        picked = None
        for v in variants:
            t, _ = _get_text(v["url"], sessions)
            if t and "#EXT-X-STREAM-INF" not in t.upper():
                picked = (t, v["url"])
                break
        if not picked:
            raise RuntimeError("m3u8 子播放列表获取失败")
        media_text, media_url = picked
        for au in parse_audio_renditions(master_text, m3u8_url):
            t, _ = _get_text(au, sessions)
            if t:
                audio_url, audio_text = au, t
                break
    if _playlist_encrypted(media_text) or (audio_text and _playlist_encrypted(audio_text)):
        raise RuntimeError("加密 m3u8 暂不支持")

    entries = parse_media_playlist(media_text, media_url)
    seg_entries = [e for e in entries if e[0] == "seg"]
    if not seg_entries:
        raise RuntimeError("m3u8 里没有视频片段")
    entries = [e for e in entries if e[0] == "map"] + seg_entries

    audio_entries: List[Tuple[str, str]] = []
    if audio_text:
        a_entries = parse_media_playlist(audio_text, audio_url)
        a_segs = [e for e in a_entries if e[0] == "seg"]
        if a_segs:
            audio_entries = [e for e in a_entries if e[0] == "map"] + a_segs

    tmpdir = Path(tempfile.mkdtemp(prefix="xdown_hls_", dir=str(dest_dir)))
    try:
        total_units = len(entries) + len(audio_entries)
        done_units = 0
        bytes_acc = 0

        def emit():
            if progress_cb:
                frac = (done_units / total_units) if total_units else 0.0
                progress_cb(frac, bytes_acc, 0)

        emit()

        def fetch_entries(ent_list: List[Tuple[str, str]], prefix: str):
            nonlocal done_units, bytes_acc
            url_map: Dict[str, str] = {}
            ordered: List[Path] = []
            for idx, (kind, url) in enumerate(ent_list):
                ext = Path(urlparse(url).path).suffix.lower()
                if ext not in (".ts", ".m4s", ".mp4", ".aac", ".m4a"):
                    ext = ".mp4" if kind == "map" else ".m4s"
                name = f"{prefix}_{'init' if kind == 'map' else 'seg'}{idx:05d}{ext}"
                p = tmpdir / name
                st = {"last": 0}

                def on_bytes(n, _st=st):
                    nonlocal bytes_acc
                    bytes_acc += max(0, n - _st["last"])
                    _st["last"] = n
                    emit()

                derr = _download_file(url, p, sessions, timeout=(20, 90), on_bytes=on_bytes)
                if derr:
                    raise RuntimeError(f"m3u8 片段下载失败（{name}）：{derr}")
                url_map[url] = name
                ordered.append(p)
                done_units += 1
                emit()
            return url_map, ordered

        v_map, v_files = fetch_entries(entries, "v")
        a_map: Dict[str, str] = {}
        a_files: List[Path] = []
        if audio_entries:
            a_map, a_files = fetch_entries(audio_entries, "a")

        def write_local_playlist(text: str, base: str, url_map: Dict[str, str], path: Path):
            lines: List[str] = []
            for raw in text.splitlines():
                line = raw.strip()
                if not line:
                    continue
                up = line.upper()
                if up.startswith("#EXT-X-MAP"):
                    m = re.search(r'URI="([^"]+)"', line)
                    if m:
                        u = urljoin(base, m.group(1))
                        if u in url_map:
                            lines.append(f'#EXT-X-MAP:URI="{url_map[u]}"')
                            continue
                    lines.append(line)
                elif line.startswith("#"):
                    if up.startswith("#EXT-X-ENDLIST"):
                        continue
                    lines.append(line)
                else:
                    u = urljoin(base, line)
                    lines.append(url_map.get(u, line))
            if not any(l.upper().startswith("#EXT-X-ENDLIST") for l in lines):
                lines.append("#EXT-X-ENDLIST")
            path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        has_map = any(kind == "map" for kind, _ in entries)
        ffmpeg = find_ffmpeg()
        out_mp4 = dest_dir / f"{base_name}.mp4"
        out_tmp = dest_dir / f"{base_name}.tmp.mp4"

        # TS 流优先用 ffmpeg 合成 mp4
        if not has_map and ffmpeg:
            v_pl = tmpdir / "v_local.m3u8"
            write_local_playlist(media_text, media_url, v_map, v_pl)
            if a_files:
                a_pl = tmpdir / "a_local.m3u8"
                write_local_playlist(audio_text, audio_url, a_map, a_pl)
                ok = _run_ffmpeg(ffmpeg, [v_pl, a_pl], out_tmp)
            else:
                ok = _run_ffmpeg(ffmpeg, [v_pl], out_tmp)
            if ok and out_tmp.exists() and out_tmp.stat().st_size > 0:
                os.replace(out_tmp, out_mp4)
                emit()
                return out_mp4
            _unlink(out_tmp)

        # fMP4（Twitter 现在的 HLS 都是这种）：init + 分片直接拼接就是可播放 mp4
        if has_map:
            v_concat = tmpdir / "v_concat.mp4"
            _concat_files(v_files, v_concat)
            if a_files:
                a_concat = tmpdir / "a_concat.mp4"
                _concat_files(a_files, a_concat)
                if ffmpeg:
                    ok = _run_ffmpeg(ffmpeg, [v_concat, a_concat], out_tmp)
                    if ok and out_tmp.exists() and out_tmp.stat().st_size > 0:
                        os.replace(out_tmp, out_mp4)
                        emit()
                        return out_mp4
                    _unlink(out_tmp)
            shutil.copyfile(v_concat, out_mp4)
            emit()
            return out_mp4

        # TS 流且 ffmpeg 不可用/失败：直接拼成 .ts（VLC 等可播放）
        out_ts = dest_dir / f"{base_name}.ts"
        out_ts_tmp = dest_dir / f"{base_name}.tmp.ts"
        _concat_files(v_files, out_ts_tmp)
        if out_ts_tmp.stat().st_size <= 0:
            raise RuntimeError("合并后的视频为空")
        os.replace(out_ts_tmp, out_ts)
        emit()
        return out_ts
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------

def format_size(size: Optional[int]) -> str:
    if not size:
        return ""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return ""


def format_speed(bytes_per_sec: float) -> str:
    if bytes_per_sec <= 0:
        return ""
    return format_size(int(bytes_per_sec)) + "/s"
