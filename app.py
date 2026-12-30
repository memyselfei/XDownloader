# -*- coding: utf-8 -*-
"""X / Twitter 推文下载器 — Windows 桌面小工具（Tkinter GUI + 命令行模式）。"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox

from core import (
    TweetMedia,
    download_media,
    find_existing,
    format_size,
    format_speed,
    job_label,
    make_sessions,
    media_base_name,
    parse_input_text,
    resolve_tweet,
    tweet_folder_name,
)

APP_TITLE = "X / Twitter 推文下载器"
BG = "#14161a"
PANEL = "#1d2026"
FG = "#e8eaed"
MUTED = "#9aa0a6"
ACCENT = "#4f8cff"
GREEN = "#42c47a"
AMBER = "#e6b450"
RED = "#ef6b6b"


def base_dir() -> Path:
    """打包后以 exe 所在目录为根目录，源码运行时以脚本目录为根目录。"""
    if getattr(os, "frozen", False):
        return Path(os.path.dirname(os.path.abspath(sys.executable)))
    return Path(os.path.dirname(os.path.abspath(__file__)))


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry("1060x740")
        self.root.minsize(900, 620)
        self.root.configure(bg=BG)

        self.ui_queue: "queue.Queue[tuple]" = queue.Queue()
        self.busy = False
        self.worker: threading.Thread | None = None
        self.row_path: dict[str, str] = {}

        self.output_dir = base_dir() / "output"
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

        self._style()
        self._build_ui()
        self.root.after(100, self._poll_queue)

    # ------------------------------------------------------------------ UI
    def _style(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=BG, foreground=FG, fieldbackground=PANEL)
        style.configure("TFrame", background=BG)
        style.configure("TLabel", background=BG, foreground=FG,
                        font=("Microsoft YaHei UI", 10))
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 17, "bold"))
        style.configure("Sub.TLabel", foreground=MUTED,
                        font=("Microsoft YaHei UI", 9))
        style.configure("TButton", font=("Microsoft YaHei UI", 10),
                        padding=(14, 7), background="#2a2f38", foreground=FG,
                        borderwidth=0, focusthickness=0)
        style.map("TButton",
                  background=[("active", "#363d49"), ("disabled", "#20242b")],
                  foreground=[("disabled", "#6b7280")])
        style.configure("Accent.TButton", background=ACCENT, foreground="#ffffff")
        style.map("Accent.TButton",
                  background=[("active", "#6aa1ff"), ("disabled", "#2b3b57")])
        style.configure("TCombobox", fieldbackground=PANEL, background=PANEL,
                        foreground=FG, arrowcolor=FG, padding=4)
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=FG, rowheight=28, borderwidth=0,
                        font=("Microsoft YaHei UI", 9))
        style.configure("Treeview.Heading", background="#242830",
                        foreground=MUTED, relief="flat",
                        font=("Microsoft YaHei UI", 9, "bold"))
        style.map("Treeview", background=[("selected", "#2f4468")],
                  foreground=[("selected", "#ffffff")])

    def _build_ui(self):
        root = self.root
        wrap = ttk.Frame(root, padding=(18, 14, 18, 12))
        wrap.pack(fill="both", expand=True)

        ttk.Label(wrap, text="𝕏 X / Twitter 推文下载器", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            wrap,
            text="粘贴推文链接（一行一条）→ 一键下载这条推文的全部图片原图 + 最高画质视频/GIF（免登录，不用填 Cookie）",
            style="Sub.TLabel",
        ).pack(anchor="w", pady=(2, 8))

        # 输入区
        input_frame = tk.Frame(wrap, bg=PANEL, highlightthickness=1,
                               highlightbackground="#2c313a")
        input_frame.pack(fill="x")
        self.input_text = tk.Text(
            input_frame, height=5, bg=PANEL, fg=FG, insertbackground=FG,
            relief="flat", wrap="word", font=("Consolas", 10),
            padx=10, pady=8, selectbackground="#2f4468",
        )
        self.input_text.pack(fill="x")
        self.input_text.insert("1.0", "https://x.com/用户名/status/1234567890")
        self.input_text.bind("<FocusIn>", self._clear_placeholder)

        # 保存位置
        save_row = ttk.Frame(wrap)
        save_row.pack(fill="x", pady=(10, 2))
        ttk.Label(save_row, text="保存到：").pack(side="left")
        self.out_var = tk.StringVar(value=str(self.output_dir))
        self.out_entry = tk.Entry(
            save_row, textvariable=self.out_var, width=58, bg=PANEL, fg=FG,
            insertbackground=FG, relief="flat", font=("Consolas", 9),
        )
        self.out_entry.pack(side="left", padx=(4, 6), fill="x", expand=True)
        ttk.Button(save_row, text="选择…", command=self.choose_output).pack(side="left")
        ttk.Button(save_row, text="打开输出文件夹", command=self._open_output).pack(
            side="left", padx=(6, 0))

        # 网络 + 画质说明
        opt = ttk.Frame(wrap)
        opt.pack(fill="x", pady=(6, 8))
        ttk.Label(opt, text="网络：").pack(side="left")
        self.proxy_var = tk.StringVar(value="自动")
        self.proxy_combo = ttk.Combobox(
            opt, textvariable=self.proxy_var, values=["自动", "直连", "手动"],
            state="readonly", width=7,
        )
        self.proxy_combo.pack(side="left")
        self.proxy_combo.bind("<<ComboboxSelected>>", self._on_proxy_change)
        self.proxy_entry = tk.Entry(
            opt, width=22, bg=PANEL, fg=FG, insertbackground=FG,
            relief="flat", font=("Consolas", 9),
        )
        self.proxy_entry.insert(0, "http://127.0.0.1:7890")
        self.proxy_entry.configure(state="disabled")
        self.proxy_entry.pack(side="left", padx=(6, 0))
        ttk.Label(opt, text="（自动 = 系统代理 / Clash 常见端口；画质：原图 + 最高码率 mp4）",
                  style="Sub.TLabel").pack(side="left", padx=(8, 0))

        # 按钮行
        btns = ttk.Frame(wrap)
        btns.pack(fill="x", pady=(0, 10))
        self.btn_start = ttk.Button(btns, text="⬇ 开始下载", style="Accent.TButton",
                                    command=self.start_download)
        self.btn_start.pack(side="left")
        ttk.Button(btns, text="清空", command=self.clear_all).pack(side="left", padx=(8, 0))

        # 状态 + 进度条（百分比 + 速度）
        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(wrap, textvariable=self.status_var, style="Sub.TLabel").pack(
            anchor="w", pady=(0, 4)
        )
        prog = ttk.Frame(wrap)
        prog.pack(fill="x", pady=(0, 10))
        self.progress_var = tk.DoubleVar(value=0.0)
        self.progress_bar = ttk.Progressbar(
            prog, variable=self.progress_var, maximum=100.0, mode="determinate"
        )
        self.progress_bar.pack(side="left", fill="x", expand=True)
        self.percent_var = tk.StringVar(value="0%")
        ttk.Label(prog, textvariable=self.percent_var, width=6,
                  font=("Microsoft YaHei UI", 10, "bold")).pack(side="left", padx=(8, 0))
        self.speed_var = tk.StringVar(value="")
        ttk.Label(prog, textvariable=self.speed_var, style="Sub.TLabel",
                  width=16).pack(side="left", padx=(4, 0))

        # 结果表格
        tree_holder = tk.Frame(wrap, bg=BG)
        tree_holder.pack(fill="both", expand=True)
        cols = ("status", "message", "target")
        self.tree = ttk.Treeview(tree_holder, columns=cols, show="headings", height=10)
        self.tree.heading("status", text="状态")
        self.tree.heading("message", text="说明")
        self.tree.heading("target", text="文件 / 链接")
        self.tree.column("status", width=110, minwidth=95, stretch=False)
        self.tree.column("message", width=380, minwidth=220, stretch=True)
        self.tree.column("target", width=480, minwidth=240, stretch=True)
        vsb = ttk.Scrollbar(tree_holder, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=vsb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.tree.tag_configure("ok", foreground=GREEN)
        self.tree.tag_configure("warn", foreground=AMBER)
        self.tree.tag_configure("bad", foreground="#e08a8a")
        self.tree.tag_configure("info", foreground="#8db4ff")
        self.tree.bind("<Double-1>", self._on_double_click)

        # 日志区
        log_frame = tk.Frame(wrap, bg=PANEL, highlightthickness=1,
                             highlightbackground="#2c313a")
        log_frame.pack(fill="x", pady=(10, 0))
        self.log_text = tk.Text(
            log_frame, height=5, bg=PANEL, fg=MUTED, relief="flat",
            wrap="word", font=("Consolas", 9), padx=10, pady=6,
        )
        self.log_text.pack(fill="x")
        self.log_text.configure(state="disabled")

    def _clear_placeholder(self, _event=None):
        content = self.input_text.get("1.0", "end").strip()
        if content.startswith("https://x.com/用户名/status/1234567890"):
            self.input_text.delete("1.0", "end")

    def _on_proxy_change(self, _event=None):
        state = "normal" if self.proxy_var.get() == "手动" else "disabled"
        self.proxy_entry.configure(state=state)

    def _proxy_args(self):
        mode = self.proxy_var.get()
        if mode == "直连":
            return "direct", ""
        if mode == "手动":
            return "manual", self.proxy_entry.get().strip()
        return "auto", ""

    # ---------------------------------------------------------------- 队列
    def _log(self, text: str):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text.rstrip() + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _enqueue(self, kind: str, *payload):
        self.ui_queue.put((kind, payload))

    def _poll_queue(self):
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "log":
                    self._log(payload[0])
                elif kind == "status":
                    self.status_var.set(payload[0])
                elif kind == "progress":
                    pct = max(0.0, min(100.0, float(payload[0])))
                    self.progress_var.set(pct)
                    self.percent_var.set(f"{pct:.0f}%")
                    self.speed_var.set(payload[1] if len(payload) > 1 and payload[1] else "")
                elif kind == "row":
                    self._on_row(*payload[0])
                elif kind == "done":
                    self._on_done(*payload[0])
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _on_row(self, status_text: str, message: str, target: str, tag: str,
                path: str | None):
        item = self.tree.insert("", "end", values=(status_text, message, target), tags=(tag,))
        if path:
            self.row_path[item] = path

    # ---------------------------------------------------------------- 操作
    def _set_busy(self, busy: bool):
        self.busy = busy
        self.btn_start.configure(state="disabled" if busy else "normal")

    def choose_output(self):
        chosen = filedialog.askdirectory(initialdir=self.out_var.get() or str(self.output_dir))
        if chosen:
            self.out_var.set(chosen)

    def _open_output(self):
        target = Path(self.out_var.get().strip() or str(self.output_dir))
        try:
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(str(target))  # type: ignore[attr-defined]
        except Exception:
            webbrowser.open(target.as_uri())

    def clear_all(self):
        if self.busy:
            return
        self.input_text.delete("1.0", "end")
        for item in self.tree.get_children():
            self.tree.delete(item)
        self.row_path.clear()
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self.status_var.set("就绪")
        self.progress_var.set(0.0)
        self.percent_var.set("0%")
        self.speed_var.set("")

    def start_download(self):
        if self.busy:
            return
        raw = self.input_text.get("1.0", "end")
        links, invalid = parse_input_text(raw)
        if not links and not invalid:
            messagebox.showinfo(APP_TITLE, "请先粘贴至少一条推文链接（如 https://x.com/用户名/status/1234567890）。")
            return
        out_dir = Path(self.out_var.get().strip() or str(self.output_dir))
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            messagebox.showerror(APP_TITLE, f"保存目录无法创建：{exc}")
            return

        for item in self.tree.get_children():
            self.tree.delete(item)
        self.row_path.clear()
        self._set_busy(True)
        self.status_var.set("准备下载…")
        self.progress_var.set(0.0)
        self.percent_var.set("0%")
        self.speed_var.set("")
        self._log(f"开始下载 → {out_dir}")

        def worker():
            mode, manual = self._proxy_args()
            primary, direct = make_sessions(mode, manual)
            sessions = [primary, direct]
            ok_files = 0
            fail = 0
            for line in invalid:
                self._enqueue("row", ("❌ 无效链接", "不是 X/Twitter 推文链接", line[:120], "bad", None))
                self._enqueue("log", f"  ❌ 不是推文链接：{line[:100]}")

            n_links = len(links)
            for li, (tid, raw_link) in enumerate(links, 1):
                self._enqueue("log", f"[{li}/{n_links}] {raw_link}")
                self._enqueue("status", f"解析推文 {li}/{n_links}…")
                self._enqueue("progress", (li - 1) / n_links * 100, "")
                try:
                    tm = resolve_tweet(tid, sessions)
                except Exception as exc:  # 防呆，不让线程崩
                    tm = TweetMedia(input_url=raw_link, tweet_id=tid, error=f"解析异常：{exc}")

                if tm.error:
                    fail += 1
                    self._enqueue("row", ("❌ 解析失败", tm.error, raw_link, "bad", None))
                    self._enqueue("log", f"  ❌ {tm.error}")
                    continue
                if not tm.items:
                    msg = tm.note or "这条推文没有图片或视频（纯文字）"
                    self._enqueue("row", ("⚠️ 无媒体", msg, tm.url or raw_link, "warn", None))
                    self._enqueue("log", f"  ⚠️ {msg}")
                    continue

                folder = out_dir / tweet_folder_name(tm)
                try:
                    folder.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    fail += 1
                    self._enqueue("row", ("❌ 无法建目录", str(exc)[:120], str(folder), "bad", None))
                    continue
                n_items = len(tm.items)
                snippet = (tm.text or "").replace("\n", " ")[:64]
                self._enqueue("row", (
                    "🐦 推文", f"@{tm.author} · {n_items} 个媒体" + (f" · {snippet}" if snippet else ""),
                    tm.url or raw_link, "info", None,
                ))
                self._enqueue("log", f"  @{tm.author} · {n_items} 个媒体")

                for j, job in enumerate(tm.items, 1):
                    base = media_base_name(tm.tweet_id, j, n_items)
                    existing = find_existing(folder, base)
                    if existing:
                        try:
                            rel = existing.relative_to(out_dir)
                        except ValueError:
                            rel = existing.name
                        self._enqueue("row", ("⏭ 已存在", job_label(job), str(rel), "warn", str(existing)))
                        self._enqueue("log", f"  ⏭ 已存在，跳过：{rel}")
                        ok_files += 1
                        continue

                    label = job_label(job)
                    self._enqueue("status", f"下载中 {li}/{n_links} · {j}/{n_items}：{label}")
                    state = {"last": 0.0, "start": time.time(), "bytes": 0}

                    def cb(frac, done_bytes, _total, _state=state, _li=li, _j=j,
                           _n=n_items, _nl=n_links):
                        now = time.time()
                        _state["bytes"] = max(_state["bytes"], done_bytes)
                        frac = max(0.0, min(1.0, float(frac or 0.0)))
                        overall = ((_li - 1) + ((_j - 1) + frac) / _n) / _nl * 100.0
                        if now - _state["last"] >= 0.2:
                            _state["last"] = now
                            elapsed = now - _state["start"]
                            sp = format_speed(_state["bytes"] / elapsed) if elapsed > 0.25 else ""
                            self._enqueue("progress", overall, sp)
                            pct_txt = f" {frac * 100:.0f}%" if frac > 0 else ""
                            self._enqueue("status", f"下载中 {_li}/{_nl} · {_j}/{_n}{pct_txt}" +
                                          (f" · {sp}" if sp else ""))

                    try:
                        saved = download_media(job, folder, base, sessions, cb)
                        ok_files += 1
                        self._enqueue("progress", ((li - 1) + j / n_items) / n_links * 100, "")
                        try:
                            rel = saved.relative_to(out_dir)
                        except ValueError:
                            rel = saved.name
                        size_txt = format_size(saved.stat().st_size)
                        self._enqueue("row", (
                            "✅ 已保存", label + (f" · {size_txt}" if size_txt else ""),
                            str(rel), "ok", str(saved),
                        ))
                        self._enqueue("log", f"  ✅ 已保存：{rel}" + (f"（{size_txt}）" if size_txt else ""))
                    except Exception as exc:
                        fail += 1
                        self._enqueue("row", ("❌ 下载失败", f"{label}：{exc}", raw_link, "bad", None))
                        self._enqueue("log", f"  ❌ {label} 失败：{exc}")
                        self._enqueue("progress", ((li - 1) + j / n_items) / n_links * 100, "")

            self._enqueue("log", f"全部结束：成功 {ok_files} 个媒体，失败 {fail} 个")
            self._enqueue("done", (ok_files, fail))

        self.worker = threading.Thread(target=worker, daemon=True)
        self.worker.start()

    def _on_done(self, ok_files: int, fail: int):
        self._set_busy(False)
        if fail == 0 and ok_files > 0:
            self.progress_var.set(100.0)
            self.percent_var.set("100%")
            self.status_var.set(f"下载完成：成功 {ok_files} 个媒体")
        elif ok_files == 0 and fail == 0:
            self.status_var.set("没有可下载的媒体")
        else:
            self.status_var.set(f"结束：成功 {ok_files} 个，失败 {fail} 个")
        self.speed_var.set("完成" if fail == 0 else f"失败 {fail}")

    def _on_double_click(self, _event=None):
        sel = self.tree.selection()
        if not sel:
            return
        item = sel[0]
        path = self.row_path.get(item)
        if path and Path(path).exists():
            if os.name == "nt":
                try:
                    subprocess.Popen(["explorer", "/select,", path])
                    return
                except Exception:
                    pass
            try:
                os.startfile(str(Path(path).parent))  # type: ignore[attr-defined]
            except Exception:
                pass
            return
        values = self.tree.item(item, "values")
        target = values[2] if len(values) > 2 else ""
        if target.startswith("http"):
            webbrowser.open(target)


# --------------------------------------------------------------------- CLI
def run_cli(argv) -> int:
    """命令行模式：XDownloader.exe --url <链接> [--out 目录] [--proxy auto/直连地址] [--log 日志]"""
    import argparse

    parser = argparse.ArgumentParser(
        prog="XDownloader",
        description="X/Twitter 推文下载器（命令行模式）：下载推文里的原图与最高画质视频",
    )
    parser.add_argument("--url", action="append", required=True,
                        help="推文链接或推文ID，可重复传多次")
    parser.add_argument("--out", default="", help="保存目录（默认 exe 同目录 output）")
    parser.add_argument("--proxy", default="auto",
                        help="auto（默认，自动探测系统代理）/ direct / http://127.0.0.1:7897")
    parser.add_argument("--log", default="", help="把输出同时写入该日志文件")
    args = parser.parse_args(argv)

    log_file = None
    if args.log:
        try:
            log_file = open(args.log, "w", encoding="utf-8")
        except OSError:
            log_file = None

    def say(text: str = ""):
        try:
            if sys.stdout is not None:
                print(text, flush=True)
        except Exception:
            pass
        if log_file is not None:
            try:
                log_file.write(text + "\n")
                log_file.flush()
            except Exception:
                pass

    text = "\n".join(args.url)
    links, invalid = parse_input_text(text)
    for line in invalid:
        say(f"跳过无法识别的行：{line}")
    if not links:
        say("没有可用的推文链接")
        return 2

    mode = "auto"
    manual = ""
    if args.proxy == "direct":
        mode = "direct"
    elif args.proxy and args.proxy != "auto":
        mode = "manual"
        manual = args.proxy
    primary, direct = make_sessions(mode, manual)
    sessions = [primary, direct]

    out_dir = Path(args.out) if args.out else base_dir() / "output"
    out_dir.mkdir(parents=True, exist_ok=True)

    ok = fail = 0
    for li, (tid, raw) in enumerate(links, 1):
        say(f"[{li}/{len(links)}] {raw}")
        try:
            tm = resolve_tweet(tid, sessions)
        except Exception as exc:
            tm = TweetMedia(input_url=raw, tweet_id=tid, error=f"解析异常：{exc}")
        if tm.error:
            fail += 1
            say(f"  ERROR: {tm.error}")
            continue
        if not tm.items:
            say(f"  NO MEDIA: {tm.note or '这条推文没有图片或视频'}")
            continue
        folder = out_dir / tweet_folder_name(tm)
        folder.mkdir(parents=True, exist_ok=True)
        n = len(tm.items)
        say(f"  @{tm.author} · {n} 个媒体")
        for j, job in enumerate(tm.items, 1):
            base = media_base_name(tm.tweet_id, j, n)
            old = find_existing(folder, base)
            if old:
                ok += 1
                say(f"  SKIP  {old}")
                continue
            st = {"last": 0.0}

            def cb(frac, done, total, _st=st):
                now = time.time()
                if now - _st["last"] >= 0.5 or frac >= 1.0:
                    _st["last"] = now
                    pct = f"{frac * 100:.0f}%" if frac else format_size(done)
                    say(f"    ... {pct} / {format_size(done)}")

            try:
                saved = download_media(job, folder, base, sessions, cb)
                ok += 1
                size_txt = format_size(saved.stat().st_size)
                say(f"  OK    {job_label(job)} -> {saved} ({size_txt})")
            except Exception as exc:
                fail += 1
                say(f"  FAIL  {job_label(job)}: {exc}")
    say(f"完成：成功 {ok} 个，失败 {fail} 个 -> {out_dir}")
    if log_file is not None:
        log_file.close()
    return 0 if fail == 0 and ok > 0 else 1


def main():
    if "--url" in sys.argv or "--help" in sys.argv or "-h" in sys.argv:
        sys.exit(run_cli(sys.argv[1:]))
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
