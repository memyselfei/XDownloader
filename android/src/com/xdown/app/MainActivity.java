package com.xdown.app;

import android.Manifest;
import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** X / Twitter 推文下载器：粘贴推文链接 → 原图 + 最高画质视频/GIF。 */
public class MainActivity extends Activity {
    private static final int BG = 0xFF14161A;
    private static final int PANEL = 0xFF1D2026;
    private static final int FG = 0xFFE8EAED;
    private static final int MUTED = 0xFF9AA0A6;
    private static final int ACCENT = 0xFF4F8CFF;
    private static final int REQ_STORAGE = 1001;

    private EditText inputBox;
    private Button pasteBtn, clearBtn, startBtn;
    private ProgressBar progressBar;
    private TextView percentText, statusText, logText;

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService pool = Executors.newSingleThreadExecutor();
    private volatile boolean running = false;
    private String[] pendingIds = null;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        buildUi();
    }

    private int dp(float v) {
        return (int) (v * getResources().getDisplayMetrics().density + 0.5f);
    }

    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG);
        root.setPadding(dp(16), dp(14), dp(16), dp(12));
        setContentView(root);

        TextView title = new TextView(this);
        title.setText("𝕏  X / Twitter 推文下载器");
        title.setTextColor(FG);
        title.setTextSize(TypedValue.COMPLEX_UNIT_SP, 20);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        root.addView(title);

        TextView sub = new TextView(this);
        sub.setText("粘贴推文链接 → 原图 + 最高清晰度视频/GIF（免登录，不用填 Cookie）");
        sub.setTextColor(MUTED);
        sub.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        subLp.topMargin = dp(2);
        root.addView(sub, subLp);

        inputBox = new EditText(this);
        inputBox.setHint("https://x.com/用户名/status/1234567890\n一行一条，可一次贴多条");
        inputBox.setHintTextColor(0xFF6B7280);
        inputBox.setTextColor(FG);
        inputBox.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        inputBox.setBackgroundColor(PANEL);
        inputBox.setPadding(dp(10), dp(10), dp(10), dp(10));
        inputBox.setGravity(Gravity.TOP | Gravity.START);
        inputBox.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE);
        inputBox.setMinLines(4);
        inputBox.setMaxLines(6);
        inputBox.setVerticalScrollBarEnabled(true);
        LinearLayout.LayoutParams inLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        inLp.topMargin = dp(10);
        root.addView(inputBox, inLp);

        LinearLayout btnRow = new LinearLayout(this);
        btnRow.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams rowLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        rowLp.topMargin = dp(8);
        root.addView(btnRow, rowLp);

        pasteBtn = makeButton("粘贴链接", 0xFF2A2F38, FG);
        clearBtn = makeButton("清空", 0xFF2A2F38, FG);
        startBtn = makeButton("⬇ 开始下载", ACCENT, Color.WHITE);
        btnRow.addView(pasteBtn, weightLp(1f, 0));
        btnRow.addView(clearBtn, weightLp(1f, 6));
        btnRow.addView(startBtn, weightLp(1.4f, 6));

        TextView hint = new TextView(this);
        hint.setText("保存位置：图片 → 相册 Pictures/XDown；视频 → 相册 Movies/XDown；画质固定原图 + 最高码率");
        hint.setTextColor(MUTED);
        hint.setTextSize(TypedValue.COMPLEX_UNIT_SP, 11);
        LinearLayout.LayoutParams hintLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        hintLp.topMargin = dp(8);
        root.addView(hint, hintLp);

        LinearLayout progRow = new LinearLayout(this);
        progRow.setOrientation(LinearLayout.HORIZONTAL);
        progRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams prLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        prLp.topMargin = dp(12);
        root.addView(progRow, prLp);

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setProgress(0);
        progRow.addView(progressBar, new LinearLayout.LayoutParams(0, dp(10), 1f));

        percentText = new TextView(this);
        percentText.setText("0%");
        percentText.setTextColor(FG);
        percentText.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        percentText.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams ptLp = new LinearLayout.LayoutParams(dp(52),
                ViewGroup.LayoutParams.WRAP_CONTENT);
        ptLp.leftMargin = dp(8);
        progRow.addView(percentText, ptLp);

        statusText = new TextView(this);
        statusText.setText("就绪");
        statusText.setTextColor(MUTED);
        statusText.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        LinearLayout.LayoutParams stLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        stLp.topMargin = dp(4);
        root.addView(statusText, stLp);

        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(PANEL);
        scroll.setPadding(dp(10), dp(8), dp(10), dp(8));
        LinearLayout.LayoutParams scLp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f);
        scLp.topMargin = dp(10);
        root.addView(scroll, scLp);

        logText = new TextView(this);
        logText.setTextColor(0xFFB8BEC6);
        logText.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        logText.setTypeface(Typeface.MONOSPACE);
        logText.setTextIsSelectable(true);
        logText.setLineSpacing(0, 1.15f);
        scroll.addView(logText);

        pasteBtn.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                pasteFromClipboard();
            }
        });
        clearBtn.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                if (running) return;
                inputBox.setText("");
                logText.setText("");
                progressBar.setProgress(0);
                percentText.setText("0%");
                statusText.setText("就绪");
            }
        });
        startBtn.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                onStartClicked();
            }
        });
    }

    private Button makeButton(String text, int bg, int fg) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextColor(fg);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        b.setBackgroundColor(bg);
        b.setAllCaps(false);
        b.setPadding(dp(4), dp(10), dp(4), dp(10));
        b.setMinHeight(0);
        b.setMinimumHeight(0);
        b.setStateListAnimator(null);
        return b;
    }

    private LinearLayout.LayoutParams weightLp(float weight, int leftMarginDp) {
        LinearLayout.LayoutParams p = new LinearLayout.LayoutParams(0,
                ViewGroup.LayoutParams.WRAP_CONTENT, weight);
        p.leftMargin = dp(leftMarginDp);
        return p;
    }

    private void toast(String s) {
        Toast.makeText(this, s, Toast.LENGTH_SHORT).show();
    }

    private void pasteFromClipboard() {
        try {
            ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
            if (cm != null && cm.hasPrimaryClip()) {
                ClipData cd = cm.getPrimaryClip();
                if (cd != null && cd.getItemCount() > 0) {
                    CharSequence t = cd.getItemAt(0).coerceToText(this);
                    if (t != null && t.length() > 0) {
                        inputBox.setText(t.toString());
                        toast("已粘贴链接");
                        return;
                    }
                }
            }
            toast("剪贴板里没有内容");
        } catch (Exception e) {
            toast("读取剪贴板失败：" + e.getMessage());
        }
    }

    private void onStartClicked() {
        if (running) return;
        List<String> ids = TweetResolver.parseIds(inputBox.getText().toString());
        if (ids.isEmpty()) {
            toast("请先粘贴推文链接");
            return;
        }
        if (Build.VERSION.SDK_INT < 29
                && checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                != PackageManager.PERMISSION_GRANTED) {
            pendingIds = ids.toArray(new String[0]);
            requestPermissions(new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE}, REQ_STORAGE);
            return;
        }
        runDownload(ids);
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_STORAGE) {
            boolean granted = grantResults.length > 0
                    && grantResults[0] == PackageManager.PERMISSION_GRANTED;
            String[] ids = pendingIds;
            pendingIds = null;
            if (granted && ids != null) {
                List<String> list = new ArrayList<>();
                for (String s : ids) list.add(s);
                runDownload(list);
            } else {
                toast("没有存储权限，无法保存到相册");
            }
        }
    }

    private void appendLog(final String line) {
        ui.post(new Runnable() {
            public void run() {
                logText.append((logText.length() == 0 ? "" : "\n") + line);
            }
        });
    }

    private void postStatus(final String s) {
        ui.post(new Runnable() {
            public void run() {
                statusText.setText(s);
            }
        });
    }

    private void postProgress(final double pct) {
        ui.post(new Runnable() {
            public void run() {
                int p = (int) Math.max(0, Math.min(100, pct));
                progressBar.setProgress(p);
                percentText.setText(p + "%");
            }
        });
    }

    private void runDownload(final List<String> ids) {
        running = true;
        pasteBtn.setEnabled(false);
        clearBtn.setEnabled(false);
        startBtn.setEnabled(false);
        progressBar.setProgress(0);
        percentText.setText("0%");
        statusText.setText("准备下载…");
        appendLog("开始下载 " + ids.size() + " 条推文");

        final int total = ids.size();
        pool.execute(new Runnable() {
            public void run() {
                int okCount = 0;
                int failCount = 0;
                for (int i = 0; i < total; i++) {
                    final String id = ids.get(i);
                    final int li = i + 1;
                    postStatus("解析推文 " + li + "/" + total + "…");
                    postProgress((li - 1) * 100.0 / total);
                    TweetResolver.TweetInfo info = TweetResolver.resolve(id);
                    if (info.error != null) {
                        failCount++;
                        appendLog("❌ " + info.error + "（" + id + "）");
                        continue;
                    }
                    if (info.items.isEmpty()) {
                        appendLog("⚠️ " + (info.note.isEmpty() ? "这条推文没有图片或视频" : info.note)
                                + "（" + id + "）");
                        continue;
                    }
                    final int n = info.items.size();
                    appendLog("🐦 @" + info.author + " · " + n + " 个媒体");
                    final String folder = info.author + "_" + info.id;
                    for (int j = 0; j < n; j++) {
                        final TweetResolver.MediaItem item = info.items.get(j);
                        final int jj = j + 1;
                        final String base = n > 1 ? (info.id + "_" + jj) : info.id;
                        final String label = jobLabel(item);
                        postStatus("下载中 " + li + "/" + total + " · " + jj + "/" + n + "：" + label);
                        final long[] st = {0, System.currentTimeMillis()};
                        MediaDownloader.Result r = MediaDownloader.save(getApplicationContext(),
                                item, folder, base, new MediaDownloader.Progress() {
                                    public void onProgress(double frac, long bytes) {
                                        long now = System.currentTimeMillis();
                                        double f = Math.max(0.0, Math.min(1.0, frac));
                                        if (now - st[0] < 250 && f < 1.0) return;
                                        st[0] = now;
                                        double elapsed = Math.max(0.1, (now - st[1]) / 1000.0);
                                        double speed = bytes / elapsed;
                                        double overall = ((li - 1) + ((jj - 1) + f) / n) / total * 100.0;
                                        postProgress(overall);
                                        postStatus("下载中 " + li + "/" + total + " · " + jj + "/" + n
                                                + " " + ((int) (f * 100)) + "%"
                                                + (speed > 0 ? " · " + formatSpeed(speed) : ""));
                                    }
                                });
                        if (r.ok && r.skipped) {
                            okCount++;
                            appendLog("⏭ 已存在，跳过：" + r.displayPath);
                        } else if (r.ok) {
                            okCount++;
                            appendLog("✅ 已保存：" + r.displayPath);
                        } else {
                            failCount++;
                            appendLog("❌ " + label + " 失败：" + r.error);
                        }
                    }
                }
                final int ok = okCount;
                final int fail = failCount;
                ui.post(new Runnable() {
                    public void run() {
                        running = false;
                        pasteBtn.setEnabled(true);
                        clearBtn.setEnabled(true);
                        startBtn.setEnabled(true);
                        progressBar.setProgress(100);
                        percentText.setText("100%");
                        statusText.setText("完成：成功 " + ok + " 个媒体"
                                + (fail > 0 ? "，失败 " + fail + " 个" : ""));
                        appendLog("全部结束：成功 " + ok + " 个，失败 " + fail + " 个");
                    }
                });
            }
        });
    }

    private static String jobLabel(TweetResolver.MediaItem it) {
        String kind = "photo".equals(it.kind) ? "图片" : ("gif".equals(it.kind) ? "GIF" : "视频");
        return (it.quality == null || it.quality.isEmpty()) ? kind : (kind + " · " + it.quality);
    }

    private static String formatSize(long bytes) {
        if (bytes <= 0) return "";
        double v = bytes;
        String[] units = {"B", "KB", "MB", "GB"};
        int i = 0;
        while (v >= 1024 && i < units.length - 1) {
            v /= 1024;
            i++;
        }
        if (i == 0) return ((int) v) + " B";
        return String.format(Locale.US, "%.1f %s", v, units[i]);
    }

    private static String formatSpeed(double bytesPerSec) {
        if (bytesPerSec <= 0) return "";
        return formatSize((long) bytesPerSec) + "/s";
    }
}
