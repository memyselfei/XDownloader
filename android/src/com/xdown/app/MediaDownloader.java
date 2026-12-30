package com.xdown.app;

import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.media.MediaCodec;
import android.media.MediaExtractor;
import android.media.MediaFormat;
import android.media.MediaMuxer;
import android.media.MediaScannerConnection;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;

import java.io.BufferedOutputStream;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.ByteBuffer;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * 下载（直链 / m3u8 兜底）并把文件保存到相册（图片 Pictures/XDown、视频 Movies/XDown）。
 */
public class MediaDownloader {
    private static final String UA =
            "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36";
    /** 匹配 BANDWIDTH=xxx，不能误匹配 AVERAGE-BANDWIDTH。 */
    private static final Pattern BW = Pattern.compile("(?<![A-Z-])BANDWIDTH=(\\d+)");

    public interface Progress {
        void onProgress(double frac, long bytes);
    }

    public static class Result {
        public boolean ok;
        public boolean skipped;
        public String displayPath = "";
        public String error = "";
    }

    private static class HlsOut {
        File file;
        String ext;
    }

    /** 下载单个媒体并保存到相册/视频，可在后台线程调用。 */
    public static Result save(Context ctx, TweetResolver.MediaItem item, String authorFolder,
                              String baseName, Progress cb) {
        Result res = new Result();
        File work = new File(ctx.getCacheDir(), "xdown_" + System.nanoTime());
        if (!work.mkdirs()) {
            res.error = "无法创建临时目录";
            return res;
        }
        try {
            File file;
            String ext;
            if (item.isHls) {
                HlsOut h = downloadHls(item.url, work, baseName, cb);
                file = h.file;
                ext = h.ext;
            } else {
                File raw = new File(work, baseName + ".bin");
                String ct = downloadFile(item.url, raw, cb);
                ext = extFor(item, ct);
                file = new File(work, baseName + "." + ext);
                if (!raw.renameTo(file)) {
                    copyFile(raw, file);
                    raw.delete();
                }
            }
            boolean isPhoto = "photo".equals(item.kind);
            String baseDir = dirNameFor(isPhoto, ext);
            String relPath = baseDir + "/XDown/" + authorFolder;
            String display = baseName + "." + ext;

            if (exists(ctx, isPhoto, ext, relPath, display)) {
                res.ok = true;
                res.skipped = true;
                res.displayPath = relPath + "/" + display;
                return res;
            }
            res.displayPath = publish(ctx, file, isPhoto, ext, relPath, display);
            res.ok = true;
            return res;
        } catch (Exception e) {
            String msg = e.getMessage();
            res.error = (msg != null && !msg.isEmpty()) ? msg : e.getClass().getSimpleName();
            return res;
        } finally {
            deleteRecursive(work);
        }
    }

    // ------------------------------------------------------------------ 存储
    private static String dirNameFor(boolean isPhoto, String ext) {
        if (isPhoto) return Environment.DIRECTORY_PICTURES;
        if ("ts".equals(ext)) return Environment.DIRECTORY_DOWNLOADS;
        return Environment.DIRECTORY_MOVIES;
    }

    private static String mimeFor(boolean isPhoto, String ext) {
        if (isPhoto) {
            if ("png".equals(ext)) return "image/png";
            if ("webp".equals(ext)) return "image/webp";
            if ("gif".equals(ext)) return "image/gif";
            return "image/jpeg";
        }
        if ("ts".equals(ext)) return "video/mp2t";
        return "video/mp4";
    }

    private static Uri collectionFor(boolean isPhoto, String ext) {
        if (isPhoto) return MediaStore.Images.Media.EXTERNAL_CONTENT_URI;
        if ("ts".equals(ext)) return MediaStore.Downloads.EXTERNAL_CONTENT_URI;
        return MediaStore.Video.Media.EXTERNAL_CONTENT_URI;
    }

    private static boolean exists(Context ctx, boolean isPhoto, String ext, String relPath, String display) {
        if (Build.VERSION.SDK_INT >= 29) {
            Cursor c = null;
            try {
                c = ctx.getContentResolver().query(
                        collectionFor(isPhoto, ext),
                        new String[]{MediaStore.MediaColumns._ID},
                        MediaStore.MediaColumns.DISPLAY_NAME + "=? AND "
                                + MediaStore.MediaColumns.RELATIVE_PATH + " LIKE ?",
                        new String[]{display, relPath + "%"}, null);
                return c != null && c.moveToFirst();
            } catch (Exception e) {
                return false;
            } finally {
                if (c != null) c.close();
            }
        }
        File f = new File(Environment.getExternalStorageDirectory(), relPath + "/" + display);
        return f.exists() && f.length() > 0;
    }

    private static String publish(Context ctx, File src, boolean isPhoto, String ext,
                                  String relPath, String display) throws IOException {
        String mime = mimeFor(isPhoto, ext);
        if (Build.VERSION.SDK_INT >= 29) {
            ContentResolver cr = ctx.getContentResolver();
            ContentValues cv = new ContentValues();
            cv.put(MediaStore.MediaColumns.DISPLAY_NAME, display);
            cv.put(MediaStore.MediaColumns.MIME_TYPE, mime);
            cv.put(MediaStore.MediaColumns.RELATIVE_PATH, relPath);
            cv.put(MediaStore.MediaColumns.IS_PENDING, 1);
            Uri uri = cr.insert(collectionFor(isPhoto, ext), cv);
            if (uri == null) throw new IOException("无法写入相册（insert 返回空）");
            InputStream in = null;
            OutputStream os = null;
            try {
                os = cr.openOutputStream(uri);
                if (os == null) throw new IOException("无法打开输出流");
                in = new FileInputStream(src);
                byte[] buf = new byte[64 * 1024];
                int n;
                while ((n = in.read(buf)) > 0) os.write(buf, 0, n);
                os.flush();
            } catch (IOException e) {
                try {
                    cr.delete(uri, null, null);
                } catch (Exception ignored) {
                }
                throw e;
            } finally {
                closeQuietly(in);
                closeQuietly(os);
            }
            cv.clear();
            cv.put(MediaStore.MediaColumns.IS_PENDING, 0);
            cr.update(uri, cv, null, null);
            return relPath + "/" + display;
        }
        File dir = new File(Environment.getExternalStorageDirectory(), relPath);
        if (!dir.exists() && !dir.mkdirs()) throw new IOException("无法创建目录：" + dir);
        File out = new File(dir, display);
        copyFile(src, out);
        MediaScannerConnection.scanFile(ctx, new String[]{out.getAbsolutePath()},
                new String[]{mime}, null);
        return relPath + "/" + display;
    }

    // ------------------------------------------------------------------ 直链
    private static String extFor(TweetResolver.MediaItem item, String ct) {
        if ("photo".equals(item.kind)) {
            String c = ct == null ? "" : ct.toLowerCase(Locale.US);
            if (c.contains("png")) return "png";
            if (c.contains("webp")) return "webp";
            if (c.contains("gif")) return "gif";
            if (c.contains("jpeg") || c.contains("jpg")) return "jpg";
            return (item.ext != null && !item.ext.isEmpty()) ? item.ext : "jpg";
        }
        return "mp4";
    }

    private static String downloadFile(String urlStr, File out, Progress cb) throws IOException {
        IOException last = null;
        for (int attempt = 0; attempt < 3; attempt++) {
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(urlStr).openConnection();
                conn.setConnectTimeout(20000);
                conn.setReadTimeout(90000);
                conn.setInstanceFollowRedirects(true);
                conn.setRequestProperty("User-Agent", UA);
                int code = conn.getResponseCode();
                if (code != 200) throw new IOException("HTTP " + code);
                String ct = conn.getContentType();
                if (ct != null && ct.toLowerCase(Locale.US).contains("text/html")) {
                    throw new IOException("返回了网页而不是文件（可能被拦截或需要代理）");
                }
                long total = conn.getContentLengthLong();
                InputStream in = conn.getInputStream();
                OutputStream os = new FileOutputStream(out);
                byte[] buf = new byte[64 * 1024];
                long done = 0;
                int n;
                try {
                    while ((n = in.read(buf)) > 0) {
                        os.write(buf, 0, n);
                        done += n;
                        if (cb != null && total > 0) cb.onProgress((double) done / total, done);
                    }
                } finally {
                    closeQuietly(in);
                    closeQuietly(os);
                }
                if (done <= 0) throw new IOException("下载内容为空");
                if (cb != null) cb.onProgress(1.0, done);
                conn.disconnect();
                return ct == null ? "" : ct;
            } catch (IOException e) {
                last = e;
                if (conn != null) conn.disconnect();
                if (attempt < 2) {
                    try {
                        Thread.sleep(400);
                    } catch (InterruptedException ignored) {
                    }
                }
            }
        }
        throw last != null ? last : new IOException("下载失败");
    }

    // ------------------------------------------------------------------ HLS
    private static String fetchText(String urlStr) throws IOException {
        IOException last = null;
        for (int attempt = 0; attempt < 2; attempt++) {
            HttpURLConnection conn = null;
            try {
                conn = (HttpURLConnection) new URL(urlStr).openConnection();
                conn.setConnectTimeout(20000);
                conn.setReadTimeout(45000);
                conn.setRequestProperty("User-Agent", UA);
                int code = conn.getResponseCode();
                if (code != 200) throw new IOException("HTTP " + code);
                InputStream in = conn.getInputStream();
                ByteArrayOutputStream bos = new ByteArrayOutputStream();
                byte[] buf = new byte[16 * 1024];
                int n;
                try {
                    while ((n = in.read(buf)) > 0) bos.write(buf, 0, n);
                } finally {
                    closeQuietly(in);
                }
                String s = new String(bos.toByteArray(), "UTF-8");
                if (!s.toUpperCase(Locale.US).contains("#EXTM3U")) throw new IOException("不是有效的 m3u8");
                return s;
            } catch (IOException e) {
                last = e;
            } finally {
                if (conn != null) conn.disconnect();
            }
        }
        throw last != null ? last : new IOException("m3u8 获取失败");
    }

    private static String resolveUrl(String base, String ref) {
        try {
            return new URL(new URL(base), ref).toString();
        } catch (Exception e) {
            return ref;
        }
    }

    private static List<String[]> parseVariants(String text, String baseUrl) {
        List<String[]> out = new ArrayList<>();
        String[] lines = text.split("\\r?\\n");
        for (int i = 0; i < lines.length; i++) {
            String line = lines[i].trim();
            if (!line.toUpperCase(Locale.US).startsWith("#EXT-X-STREAM-INF")) continue;
            long bw = 0;
            Matcher m = BW.matcher(line);
            if (m.find()) {
                try {
                    bw = Long.parseLong(m.group(1));
                } catch (Exception ignored) {
                }
            }
            int j = i + 1;
            while (j < lines.length && (lines[j].trim().isEmpty() || lines[j].trim().startsWith("#"))) j++;
            if (j < lines.length) {
                out.add(new String[]{String.valueOf(bw), resolveUrl(baseUrl, lines[j].trim())});
            }
        }
        Collections.sort(out, new Comparator<String[]>() {
            public int compare(String[] a, String[] b) {
                return Long.compare(Long.parseLong(b[0]), Long.parseLong(a[0]));
            }
        });
        return out;
    }

    private static String pickAudioUrl(String master, String baseUrl) {
        String best = null;
        long bestScore = -1;
        Pattern uriPat = Pattern.compile("URI=\"([^\"]+)\"");
        Pattern groupPat = Pattern.compile("GROUP-ID=\"([^\"]+)\"");
        Pattern numPat = Pattern.compile("\\d+");
        for (String raw : master.split("\\r?\\n")) {
            String line = raw.trim();
            String up = line.toUpperCase(Locale.US);
            if (!up.startsWith("#EXT-X-MEDIA:") || !up.contains("TYPE=AUDIO")) continue;
            Matcher mu = uriPat.matcher(line);
            if (!mu.find()) continue;
            long score = 0;
            Matcher mg = groupPat.matcher(line);
            if (mg.find()) {
                Matcher nums = numPat.matcher(mg.group(1));
                while (nums.find()) {
                    try {
                        score = Long.parseLong(nums.group());
                    } catch (Exception ignored) {
                    }
                }
            }
            if (score > bestScore) {
                bestScore = score;
                best = resolveUrl(baseUrl, mu.group(1));
            }
        }
        return best;
    }

    private static List<String[]> parseMediaEntries(String text, String baseUrl) {
        List<String[]> out = new ArrayList<>();
        Pattern uriPat = Pattern.compile("URI=\"([^\"]+)\"");
        for (String raw : text.split("\\r?\\n")) {
            String line = raw.trim();
            if (line.isEmpty()) continue;
            String up = line.toUpperCase(Locale.US);
            if (up.startsWith("#EXT-X-MAP")) {
                Matcher m = uriPat.matcher(line);
                if (m.find()) out.add(new String[]{"map", resolveUrl(baseUrl, m.group(1))});
            } else if (!line.startsWith("#")) {
                out.add(new String[]{"seg", resolveUrl(baseUrl, line)});
            }
        }
        return out;
    }

    private static boolean isEncrypted(String text) {
        for (String raw : text.split("\\r?\\n")) {
            String up = raw.trim().toUpperCase(Locale.US);
            if (up.startsWith("#EXT-X-KEY") && !up.contains("METHOD=NONE")) return true;
        }
        return false;
    }

    private static HlsOut downloadHls(String m3u8Url, File work, String baseName, Progress cb) throws IOException {
        String master = fetchText(m3u8Url);
        String mediaText = master, mediaUrl = m3u8Url;
        String audioText = null, audioUrl = null;

        if (master.toUpperCase(Locale.US).contains("#EXT-X-STREAM-INF")) {
            List<String[]> variants = parseVariants(master, m3u8Url);
            if (variants.isEmpty()) throw new IOException("m3u8 里没有可用的清晰度");
            String pickedText = null, pickedUrl = null;
            for (String[] v : variants) {
                try {
                    String t = fetchText(v[1]);
                    if (!t.toUpperCase(Locale.US).contains("#EXT-X-STREAM-INF")) {
                        pickedText = t;
                        pickedUrl = v[1];
                        break;
                    }
                } catch (IOException ignored) {
                }
            }
            if (pickedText == null) throw new IOException("m3u8 子播放列表获取失败");
            mediaText = pickedText;
            mediaUrl = pickedUrl;
            String aud = pickAudioUrl(master, m3u8Url);
            if (aud != null) {
                try {
                    audioText = fetchText(aud);
                    audioUrl = aud;
                } catch (IOException ignored) {
                }
            }
        }
        if (isEncrypted(mediaText) || (audioText != null && isEncrypted(audioText))) {
            throw new IOException("加密 m3u8 暂不支持");
        }

        List<String[]> vList = new ArrayList<>();
        boolean hasSeg = false;
        for (String[] e : parseMediaEntries(mediaText, mediaUrl)) {
            if (e[0].equals("seg")) hasSeg = true;
            vList.add(e);
        }
        if (!hasSeg) throw new IOException("m3u8 里没有视频片段");
        List<String[]> aList = new ArrayList<>();
        if (audioText != null) {
            boolean aSeg = false;
            for (String[] e : parseMediaEntries(audioText, audioUrl)) {
                if (e[0].equals("seg")) aSeg = true;
                aList.add(e);
            }
            if (!aSeg) aList.clear();
        }

        int totalUnits = vList.size() + aList.size();
        int doneUnits = 0;
        long bytesAcc = 0;
        List<File> vFiles = new ArrayList<>();
        List<File> aFiles = new ArrayList<>();
        File segDir = new File(work, "hls");
        segDir.mkdirs();

        for (int pass = 0; pass < 2; pass++) {
            List<String[]> list = pass == 0 ? vList : aList;
            List<File> target = pass == 0 ? vFiles : aFiles;
            for (int i = 0; i < list.size(); i++) {
                String[] e = list.get(i);
                String u = e[1];
                String path = u.split("\\?")[0].toLowerCase(Locale.US);
                String suffix = e[0].equals("map") ? ".mp4" : ".m4s";
                int dot = path.lastIndexOf('.');
                if (dot >= 0) {
                    String s = path.substring(dot);
                    if (s.equals(".ts") || s.equals(".m4s") || s.equals(".mp4")
                            || s.equals(".aac") || s.equals(".m4a")) suffix = s;
                }
                File seg = new File(segDir, (pass == 0 ? "v" : "a") + "_" + i + suffix);
                final int doneBefore = doneUnits;
                final int totalRef = totalUnits;
                final long bytesBefore = bytesAcc;
                downloadFile(u, seg, new Progress() {
                    public void onProgress(double frac, long bytes) {
                        if (cb != null && totalRef > 0) {
                            double f = (doneBefore + Math.max(0.0, Math.min(1.0, frac))) / totalRef;
                            cb.onProgress(Math.min(1.0, f), bytesBefore + bytes);
                        }
                    }
                });
                bytesAcc += seg.length();
                doneUnits++;
                if (cb != null && totalUnits > 0) cb.onProgress((double) doneUnits / totalUnits, bytesAcc);
                target.add(seg);
            }
        }

        boolean vHasMap = false;
        for (String[] e : vList) {
            if (e[0].equals("map")) {
                vHasMap = true;
                break;
            }
        }
        HlsOut out = new HlsOut();
        if (vHasMap) {
            File vMp4 = new File(work, "video_concat.mp4");
            concat(vFiles, vMp4);
            if (!aFiles.isEmpty()) {
                File aMp4 = new File(work, "audio_concat.mp4");
                concat(aFiles, aMp4);
                File muxed = new File(work, "muxed.mp4");
                if (muxTwo(vMp4, aMp4, muxed) && muxed.length() > 0) {
                    out.file = muxed;
                    out.ext = "mp4";
                    return out;
                }
            }
            out.file = vMp4;
            out.ext = "mp4";
            return out;
        }
        File ts = new File(work, "video_concat.ts");
        concat(vFiles, ts);
        File mp4 = new File(work, "video_remux.mp4");
        if (remux(ts, mp4) && mp4.length() > 0) {
            out.file = mp4;
            out.ext = "mp4";
            return out;
        }
        out.file = ts;
        out.ext = "ts";
        return out;
    }

    // ------------------------------------------------------------- 合并 / 封装
    private static void concat(List<File> files, File out) throws IOException {
        OutputStream os = new BufferedOutputStream(new FileOutputStream(out));
        byte[] buf = new byte[1024 * 1024];
        try {
            for (File f : files) {
                InputStream in = new FileInputStream(f);
                try {
                    int n;
                    while ((n = in.read(buf)) > 0) os.write(buf, 0, n);
                } finally {
                    closeQuietly(in);
                }
            }
        } finally {
            closeQuietly(os);
        }
    }

    private static boolean copySamples(MediaExtractor ex, int track, MediaMuxer muxer, int outTrack,
                                       ByteBuffer buf, MediaCodec.BufferInfo bi) {
        boolean wrote = false;
        ex.selectTrack(track);
        while (true) {
            int size = ex.readSampleData(buf, 0);
            if (size < 0) break;
            bi.offset = 0;
            bi.size = size;
            bi.presentationTimeUs = ex.getSampleTime();
            bi.flags = (ex.getSampleFlags() & MediaExtractor.SAMPLE_FLAG_SYNC) != 0
                    ? MediaCodec.BUFFER_FLAG_KEY_FRAME : 0;
            try {
                muxer.writeSampleData(outTrack, buf, bi);
                wrote = true;
            } catch (Exception ignored) {
            }
            ex.advance();
        }
        ex.unselectTrack(track);
        return wrote;
    }

    /** 把 TS 重新封装为 mp4（读不了就返回 false，调用方会保留 .ts）。 */
    private static boolean remux(File in, File out) {
        MediaExtractor ex = new MediaExtractor();
        MediaMuxer muxer = null;
        try {
            ex.setDataSource(in.getAbsolutePath());
            int n = ex.getTrackCount();
            if (n <= 0) return false;
            muxer = new MediaMuxer(out.getAbsolutePath(), MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4);
            int[] outTracks = new int[n];
            int[] srcTracks = new int[n];
            int cnt = 0;
            for (int i = 0; i < n; i++) {
                MediaFormat fmt = ex.getTrackFormat(i);
                String mime = fmt.getString(MediaFormat.KEY_MIME);
                if (mime == null) continue;
                if (mime.startsWith("video/") || mime.startsWith("audio/")) {
                    outTracks[cnt] = muxer.addTrack(fmt);
                    srcTracks[cnt] = i;
                    cnt++;
                }
            }
            if (cnt == 0) {
                muxer.release();
                return false;
            }
            muxer.start();
            ByteBuffer buf = ByteBuffer.allocate(4 * 1024 * 1024);
            MediaCodec.BufferInfo bi = new MediaCodec.BufferInfo();
            boolean wrote = false;
            for (int k = 0; k < cnt; k++) {
                if (copySamples(ex, srcTracks[k], muxer, outTracks[k], buf, bi)) wrote = true;
            }
            muxer.stop();
            muxer.release();
            return wrote;
        } catch (Exception e) {
            if (muxer != null) {
                try {
                    muxer.release();
                } catch (Exception ignored) {
                }
            }
            return false;
        } finally {
            try {
                ex.release();
            } catch (Exception ignored) {
            }
        }
    }

    /** 把只有画面的 fMP4 与独立音频 fMP4 合成一个 mp4（失败返回 false，调用方保留无声视频）。 */
    private static boolean muxTwo(File video, File audio, File out) {
        MediaExtractor ve = new MediaExtractor();
        MediaExtractor ae = new MediaExtractor();
        MediaMuxer muxer = null;
        try {
            ve.setDataSource(video.getAbsolutePath());
            ae.setDataSource(audio.getAbsolutePath());
            int vt = -1, at = -1;
            for (int i = 0; i < ve.getTrackCount(); i++) {
                String m = ve.getTrackFormat(i).getString(MediaFormat.KEY_MIME);
                if (m != null && m.startsWith("video/")) {
                    vt = i;
                    break;
                }
            }
            for (int i = 0; i < ae.getTrackCount(); i++) {
                String m = ae.getTrackFormat(i).getString(MediaFormat.KEY_MIME);
                if (m != null && m.startsWith("audio/")) {
                    at = i;
                    break;
                }
            }
            if (vt < 0) return false;
            muxer = new MediaMuxer(out.getAbsolutePath(), MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4);
            int outV = muxer.addTrack(ve.getTrackFormat(vt));
            int outA = -1;
            if (at >= 0) outA = muxer.addTrack(ae.getTrackFormat(at));
            muxer.start();
            ByteBuffer buf = ByteBuffer.allocate(4 * 1024 * 1024);
            MediaCodec.BufferInfo bi = new MediaCodec.BufferInfo();
            boolean wrote = copySamples(ve, vt, muxer, outV, buf, bi);
            if (outA >= 0) copySamples(ae, at, muxer, outA, buf, bi);
            muxer.stop();
            muxer.release();
            return wrote;
        } catch (Exception e) {
            if (muxer != null) {
                try {
                    muxer.release();
                } catch (Exception ignored) {
                }
            }
            return false;
        } finally {
            try {
                ve.release();
            } catch (Exception ignored) {
            }
            try {
                ae.release();
            } catch (Exception ignored) {
            }
        }
    }

    // ------------------------------------------------------------------ 工具
    private static void copyFile(File src, File dst) throws IOException {
        InputStream in = new FileInputStream(src);
        OutputStream os = new FileOutputStream(dst);
        try {
            byte[] buf = new byte[64 * 1024];
            int n;
            while ((n = in.read(buf)) > 0) os.write(buf, 0, n);
            os.flush();
        } finally {
            closeQuietly(in);
            closeQuietly(os);
        }
    }

    private static void closeQuietly(Object obj) {
        try {
            if (obj instanceof InputStream) ((InputStream) obj).close();
            else if (obj instanceof OutputStream) ((OutputStream) obj).close();
        } catch (Exception ignored) {
        }
    }

    private static void deleteRecursive(File f) {
        try {
            if (f == null || !f.exists()) return;
            if (f.isDirectory()) {
                File[] children = f.listFiles();
                if (children != null) {
                    for (File c : children) deleteRecursive(c);
                }
            }
            f.delete();
        } catch (Exception ignored) {
        }
    }
}
