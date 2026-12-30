# XDownloader — X / Twitter 推文图片视频下载器

粘贴一条 X/Twitter 推文链接，一次把这条推文里的**全部图片（原图）**和**视频 / GIF（最高画质）**下下来。
电脑版（Windows exe）和安卓版（APK）都有，解析逻辑一致。

- 输入：`x.com` / `twitter.com` / `mobile.twitter.com` / `vxtwitter` / `fxtwitter` 链接都认，也能直接贴推文数字 ID；支持一次贴多条（一行一条）。
- 免登录、免 Cookie：解析走公开的 fxtwitter 接口。
- **清晰度拉满**：
  - 图片强制下载 `name=orig` 原图，不缩水；
  - 视频 / GIF 在所有 mp4 里挑**码率最高的 H.264 版本**（码率相同再比分辨率、文件大小），不重新编码；
  - 遇到只有 m3u8 的推文时，自动选**最高码率**的清晰度流，下载分片后合并成 mp4（Windows 用内置 ffmpeg 兜底，安卓用系统 MediaMuxer 兜底）。
- 保存结构：`作者名_推文ID/推文ID.mp4`，多张图片/多个媒体自动编号 `推文ID_1.jpg`、`推文ID_2.jpg`……已存在的文件自动跳过。

## 电脑版（Windows）

1. 双击 `XDownloader.exe`。
2. 把推文链接粘进输入框（一行一条）。
3. 选保存位置（默认是 exe 旁边的 `output` 文件夹）。
4. 点「⬇ 开始下载」，进度条、百分比、速度都会显示，下完在表格里双击文件即可定位。
5. 网络默认「自动」（读系统代理 / 常见本地代理端口 7897、7890、10809 等）；也可以手动填代理，或选「直连」。

命令行模式（可选，方便脚本调用）：

```bat
XDownloader.exe --url "https://x.com/用户名/status/1234567890" --out "D:\下载" --proxy auto
```

## 安卓版（Android 7.0 及以上）

1. 把 `XDownloader.apk` 传到手机，点击安装（首次需要允许「安装未知来源应用」）。
2. 打开后点「粘贴链接」（或手动粘贴推文链接），点「⬇ 开始下载」。
3. 下载完的图片在相册 `Pictures/XDown/作者名_推文ID/`，视频在 `Movies/XDown/作者名_推文ID/`。

## 网络说明

- `api.fxtwitter.com` 一般可直连；图片/视频 CDN（`pbs.twimg.com`、`video.twimg.com`）在国内通常需要代理。
- 电脑版：开着代理软件（Clash 等）即可，「自动」会自己找到系统代理。
- 安卓版：跟随系统网络；开着代理 App 的 VPN 模式，或在 Wi-Fi 设置里填好代理即可。

## 限制

- 已删除的推文、私密（受保护）账号的推文拿不到，会明确提示。
- 推文如果只是引用了一条带媒体的推文，会提示把被引用推文的链接也贴进来。
- 加密的 m3u8 不支持（Twitter 公开视频不加密）。
- exe 未签名，首次运行 Windows 可能弹 SmartScreen，点「更多信息 → 仍要运行」。

## 从源码运行 / 重新构建

```bat
pip install -r requirements.txt
python app.py

:: 打包 Windows exe
pip install pyinstaller
pyinstaller --noconfirm --onefile --windowed --name XDownloader --collect-all imageio_ffmpeg app.py
```

安卓 APK 由 `.github/workflows/build.yml` 里的 `android-apk` 任务构建（直接用 Android SDK 的 aapt2 / javac / d8 / apksigner，不需要 Gradle）：

```bash
bash android/build-android.sh
```

单元测试（不联网）：

```bash
python -m unittest discover -s tests -v
```
