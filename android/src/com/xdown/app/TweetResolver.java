package com.xdown.app;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 解析推文链接 → 调 fxtwitter 接口 → 产出最高画质的媒体列表。
 * 免登录、免 Cookie。
 */
public class TweetResolver {
    private static final String UA =
            "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36";
    private static final String API = "https://api.fxtwitter.com/status/%s";

    private static final Pattern TWEET_URL = Pattern.compile(
            "(?:https?://)?(?:[\\w-]+\\.)*(?:x|twitter|vxtwitter|fxtwitter|fixvx|twittpr)\\.com/"
                    + "(?:[^\\s/]+/)*status(?:es)?/(\\d+)",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern DIGITS = Pattern.compile("^\\d{5,25}$");
    private static final Pattern RES = Pattern.compile("/(\\d{2,5})x(\\d{2,5})(?:/|$)");
    private static final Pattern BW = Pattern.compile("(?<![A-Z-])BANDWIDTH=(\\d+)");

    public static class MediaItem {
        public String kind;       // photo / video / gif
        public String url;
        public boolean isHls;
        public String ext = "jpg"; // 图片扩展名，视频固定 mp4
        public int width;
        public int height;
        public long bitrate;
        public String quality = "";
    }

    public static class TweetInfo {
        public String id = "";
        public String author = "";
        public String text = "";
        public String url = "";
        public String error = null;
        public String note = "";
        public List<MediaItem> items = new ArrayList<>();
    }

    /** 从一段文本里提取推文 ID（按出现顺序去重）。 */
    public static List<String> parseIds(String text) {
        List<String> ids = new ArrayList<>();
        if (text == null) return ids;
        for (String line : text.split("[\\r\\n]+")) {
            String s = line.trim();
            if (s.isEmpty()) continue;
            Matcher m = TWEET_URL.matcher(s);
            boolean found = false;
            while (m.find()) {
                found = true;
                String id = m.group(1);
                if (!ids.contains(id)) ids.add(id);
            }
            if (!found && DIGITS.matcher(s).matches() && !ids.contains(s)) ids.add(s);
        }
        return ids;
    }

    public static TweetInfo resolve(String id) {
        TweetInfo info = new TweetInfo();
        info.id = id;
        String apiUrl = String.format(Locale.US, API, id);
        IOException last = null;
        for (int attempt = 0; attempt < 2; attempt++) {
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(apiUrl).openConnection();
                conn.setConnectTimeout(15000);
                conn.setReadTimeout(30000);
                conn.setRequestProperty("User-Agent", UA);
                conn.setRequestProperty("Accept", "application/json");
                int code = conn.getResponseCode();
                if (code == 200) {
                    String body = readAll(conn.getInputStream());
                    return parseTweet(body, id);
                }
                if (code == 404) {
                    info.error = "推文不存在或已被删除";
                    return info;
                }
                if (code == 403) {
                    info.error = "推文不可见（私密账号或受限）";
                    return info;
                }
                if (code == 429) {
                    info.error = "请求太频繁，稍后再试";
                    return info;
                }
                last = new IOException("接口返回 HTTP " + code);
            } catch (Exception e) {
                last = (e instanceof IOException) ? (IOException) e : new IOException(String.valueOf(e.getMessage()));
                try {
                    Thread.sleep(500);
                } catch (InterruptedException ignored) {
                }
            } finally {
                if (conn != null) conn.disconnect();
            }
        }
        info.error = "解析失败：" + (last != null && last.getMessage() != null ? last.getMessage() : "网络错误")
                + "（检查网络/代理）";
        return info;
    }

    private static String readAll(InputStream in) throws IOException {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        byte[] buf = new byte[8192];
        int n;
        try {
            while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
        } finally {
            try {
                in.close();
            } catch (IOException ignored) {
            }
        }
        return new String(bos.toByteArray(), StandardCharsets.UTF_8);
    }

    private static TweetInfo parseTweet(String body, String id) {
        TweetInfo info = new TweetInfo();
        info.id = id;
        try {
            JSONObject root = new JSONObject(body);
            int code = root.optInt("code", 200);
            JSONObject tw = root.optJSONObject("tweet");
            if (code != 200 || tw == null) {
                if (code == 404) info.error = "推文不存在或已被删除";
                else if (code == 401 || code == 403) info.error = "推文不可见（私密账号或受限）";
                else info.error = "接口返回错误：" + root.optString("message", String.valueOf(code));
                return info;
            }
            info.id = tw.optString("id", id);
            JSONObject author = tw.optJSONObject("author");
            if (author != null) info.author = sanitize(author.optString("screen_name", "unknown"));
            if (info.author == null || info.author.isEmpty()) info.author = "unknown";
            info.text = tw.optString("text", "").replace('\n', ' ');
            String turl = tw.optString("url", "");
            info.url = turl.isEmpty() ? ("https://x.com/i/status/" + info.id) : turl;

            JSONObject media = tw.optJSONObject("media");
            if (media != null) {
                JSONArray all = media.optJSONArray("all");
                if (all != null) {
                    for (int i = 0; i < all.length(); i++) {
                        JSONObject it = all.optJSONObject(i);
                        if (it == null) continue;
                        MediaItem mi = buildItem(it);
                        if (mi != null) info.items.add(mi);
                    }
                }
            }
            if (info.items.isEmpty()) {
                JSONObject quote = tw.optJSONObject("quote");
                if (quote != null) {
                    JSONObject qm = quote.optJSONObject("media");
                    if (qm != null && hasAnyMedia(qm)) {
                        info.note = "这条推文自己没有图片/视频（媒体在引用的推文里，可把引用推文链接也贴进来）";
                    }
                }
            }
            return info;
        } catch (Exception e) {
            info.error = "接口返回内容无法解析";
            return info;
        }
    }

    private static boolean hasAnyMedia(JSONObject media) {
        JSONArray all = media.optJSONArray("all");
        if (all != null && all.length() > 0) return true;
        JSONArray ph = media.optJSONArray("photos");
        if (ph != null && ph.length() > 0) return true;
        JSONArray vd = media.optJSONArray("videos");
        return vd != null && vd.length() > 0;
    }

    private static MediaItem buildItem(JSONObject item) {
        String type = item.optString("type", "").toLowerCase(Locale.US);
        String url = item.optString("url", "").trim();
        JSONArray formats = item.optJSONArray("formats");
        boolean hasFormats = formats != null && formats.length() > 0;
        boolean isPhoto = type.equals("photo")
                || (type.equals("gif") && !hasFormats && !url.isEmpty() && !url.contains("video.twimg.com"));
        int iw = item.optInt("width", 0);
        int ih = item.optInt("height", 0);

        if (isPhoto) {
            if (url.isEmpty()) return null;
            MediaItem mi = new MediaItem();
            mi.kind = "photo";
            mi.url = originalPhotoUrl(url);
            mi.ext = photoExt(url, item.optString("format", ""));
            mi.width = iw;
            mi.height = ih;
            mi.quality = ((iw > 0 && ih > 0) ? (iw + "x" + ih + " · ") : "") + "原图";
            return mi;
        }

        JSONObject bestH264 = null, bestMp4 = null;
        String m3u8 = null;
        if (formats != null) {
            for (int i = 0; i < formats.length(); i++) {
                JSONObject f = formats.optJSONObject(i);
                if (f == null) continue;
                String fu = f.optString("url", "").trim();
                if (fu.isEmpty()) continue;
                String container = f.optString("container", "").toLowerCase(Locale.US);
                String path = fu.split("\\?")[0].toLowerCase(Locale.US);
                if (container.equals("mp4") || path.endsWith(".mp4")) {
                    if (bestMp4 == null || betterVideo(f, bestMp4)) bestMp4 = f;
                    String codec = f.optString("codec", "").toLowerCase(Locale.US);
                    if ((codec.isEmpty() || codec.equals("h264") || codec.equals("avc1"))
                            && (bestH264 == null || betterVideo(f, bestH264))) {
                        bestH264 = f;
                    }
                } else if (container.equals("m3u8") || path.endsWith(".m3u8")) {
                    if (m3u8 == null) m3u8 = fu;
                }
            }
        }

        JSONObject picked = bestH264 != null ? bestH264 : bestMp4;
        if (picked != null) {
            MediaItem mi = new MediaItem();
            mi.kind = type.equals("gif") ? "gif" : "video";
            mi.url = picked.optString("url", "");
            mi.ext = "mp4";
            int[] wh = parseRes(mi.url, picked.optInt("width", iw), picked.optInt("height", ih));
            mi.width = wh[0];
            mi.height = wh[1];
            mi.bitrate = picked.optLong("bitrate", 0);
            mi.quality = qualityText(mi.width, mi.height, mi.bitrate);
            return mi;
        }

        if (m3u8 != null) {
            MediaItem mi = new MediaItem();
            mi.kind = type.equals("gif") ? "gif" : "video";
            mi.url = m3u8;
            mi.isHls = true;
            mi.ext = "mp4";
            mi.width = iw;
            mi.height = ih;
            mi.quality = "HLS 流（自动选最高码率清晰度）";
            return mi;
        }

        if (!url.isEmpty()) {
            String path = url.split("\\?")[0].toLowerCase(Locale.US);
            if (path.endsWith(".mp4") || path.endsWith(".m3u8")) {
                MediaItem mi = new MediaItem();
                mi.kind = type.equals("gif") ? "gif" : "video";
                mi.url = url;
                mi.isHls = path.endsWith(".m3u8");
                mi.ext = "mp4";
                mi.width = iw;
                mi.height = ih;
                mi.quality = iw > 0 && ih > 0 ? (iw + "x" + ih) : "原画";
                return mi;
            }
        }
        return null;
    }

    private static boolean betterVideo(JSONObject a, JSONObject b) {
        long ba = a.optLong("bitrate", 0), bb = b.optLong("bitrate", 0);
        if (ba != bb) return ba > bb;
        long aa = areaOf(a), ab = areaOf(b);
        if (aa != ab) return aa > ab;
        return a.optLong("size", 0) > b.optLong("size", 0);
    }

    private static long areaOf(JSONObject f) {
        int[] wh = parseRes(f.optString("url", ""), f.optInt("width", 0), f.optInt("height", 0));
        return (long) wh[0] * wh[1];
    }

    private static int[] parseRes(String url, int fw, int fh) {
        Matcher m = RES.matcher(url.split("\\?")[0]);
        if (m.find()) {
            try {
                return new int[]{Integer.parseInt(m.group(1)), Integer.parseInt(m.group(2))};
            } catch (Exception ignored) {
            }
        }
        return new int[]{fw, fh};
    }

    private static String qualityText(int w, int h, long br) {
        StringBuilder sb = new StringBuilder();
        if (w > 0 && h > 0) sb.append(w).append('x').append(h);
        if (br > 0) {
            if (sb.length() > 0) sb.append(" · ");
            if (br >= 1000000) sb.append(String.format(Locale.US, "%.1f Mbps", br / 1e6));
            else sb.append(String.format(Locale.US, "%.0f kbps", br / 1000.0));
        }
        return sb.length() > 0 ? sb.toString() : "最高画质 mp4";
    }

    /** 把 pbs.twimg.com 图片地址改成 name=orig 原图地址。 */
    public static String originalPhotoUrl(String url) {
        String base = url, query = "";
        int q = url.indexOf('?');
        if (q >= 0) {
            base = url.substring(0, q);
            query = url.substring(q + 1);
        }
        StringBuilder sb = new StringBuilder();
        if (!query.isEmpty()) {
            for (String kv : query.split("&")) {
                if (kv.isEmpty()) continue;
                String k = kv;
                int e = kv.indexOf('=');
                if (e >= 0) k = kv.substring(0, e);
                if (k.equalsIgnoreCase("name")) continue;
                if (sb.length() > 0) sb.append('&');
                sb.append(kv);
            }
        }
        if (sb.length() > 0) sb.append('&');
        sb.append("name=orig");
        return base + "?" + sb;
    }

    private static String photoExt(String url, String fmt) {
        String f = fmt == null ? "" : fmt.trim().toLowerCase(Locale.US);
        if (f.equals("jpeg")) f = "jpg";
        if (f.equals("jpg") || f.equals("png") || f.equals("webp") || f.equals("gif")) return f;
        int q = url.indexOf('?');
        if (q >= 0) {
            for (String kv : url.substring(q + 1).split("&")) {
                if (kv.toLowerCase(Locale.US).startsWith("format=")) {
                    String v = kv.substring(7).toLowerCase(Locale.US);
                    if (v.equals("jpeg")) v = "jpg";
                    if (v.equals("jpg") || v.equals("png") || v.equals("webp") || v.equals("gif")) return v;
                }
            }
        }
        String path = url.split("\\?")[0].toLowerCase(Locale.US);
        int dot = path.lastIndexOf('.');
        if (dot >= 0) {
            String ext = path.substring(dot + 1);
            if (ext.equals("jpeg")) ext = "jpg";
            if (ext.equals("jpg") || ext.equals("png") || ext.equals("webp") || ext.equals("gif")) return ext;
        }
        return "jpg";
    }

    public static String sanitize(String name) {
        if (name == null) return "";
        String s = name.replaceAll("[^A-Za-z0-9_.\\-]", "_");
        while (s.startsWith(".") || s.startsWith("_")) s = s.substring(1);
        while (s.endsWith(".") || s.endsWith("_")) s = s.substring(0, Math.max(0, s.length() - 1));
        return s.length() > 60 ? s.substring(0, 60) : s;
    }
}
