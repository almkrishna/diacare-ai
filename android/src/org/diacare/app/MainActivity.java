package org.diacare.app;

import android.app.Activity;
import android.app.DownloadManager;
import android.content.ActivityNotFoundException;
import android.content.ContentValues;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.view.View;
import android.webkit.CookieManager;
import android.webkit.URLUtil;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import java.io.IOException;
import java.io.InputStream;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * Shows the DiaCare AI web app that runs on a computer on the same network.
 *
 * What this adds to a browser tab: it remembers the computer, takes report photos with the phone's
 * camera, saves downloads (the PDF summary) to Downloads, keeps links to other sites out of the app,
 * and says clearly what to do when the computer cannot be reached.
 */
public class MainActivity extends Activity {
    private static final int PICK_REPORT = 1;

    private WebView web;
    private ProgressBar progress;
    private View error;
    private String base;
    private boolean failed;
    private ValueCallback<Uri[]> upload;
    private Uri photo;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        base = Server.saved(this);
        if (base == null) {
            startActivity(new Intent(this, ConnectActivity.class));
            finish();
            return;
        }
        setContentView(R.layout.activity_main);
        web = findViewById(R.id.web);
        progress = findViewById(R.id.progress);
        error = findViewById(R.id.error);
        ((TextView) findViewById(R.id.error_text)).setText(getString(R.string.error_text, base));
        findViewById(R.id.retry).setOnClickListener(v -> reload());
        findViewById(R.id.change_server).setOnClickListener(v -> changeComputer());

        WebSettings settings = web.getSettings();
        settings.setJavaScriptEnabled(true);            // the web app's own scripts: menu, charts, theme
        settings.setDomStorageEnabled(true);            // remembers the light/dark choice
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setSupportMultipleWindows(false);      // "open in a new tab" links stay in this window
        settings.setBuiltInZoomControls(true);
        settings.setDisplayZoomControls(false);
        settings.setUserAgentString(settings.getUserAgentString() + " DiaCareApp/" + versionName());

        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(web, false);

        web.setWebViewClient(new Pages());
        web.setWebChromeClient(new Chrome());
        web.setDownloadListener((url, agent, disposition, mime, length) -> download(url, disposition, mime));

        if (state == null || web.restoreState(state) == null) {
            web.loadUrl(base + "/");
        }
    }

    private String versionName() {
        try {
            return getPackageManager().getPackageInfo(getPackageName(), 0).versionName;
        } catch (PackageManager.NameNotFoundException e) {
            return "1";
        }
    }

    // ---------------------------------------------------------------- navigation
    private static int portOf(Uri uri) {
        if (uri.getPort() != -1) {
            return uri.getPort();
        }
        return "https".equalsIgnoreCase(uri.getScheme()) ? 443 : 80;
    }

    private boolean onOurComputer(Uri uri) {
        Uri home = Uri.parse(base);
        return uri.getScheme() != null && uri.getScheme().equalsIgnoreCase(home.getScheme())
                && uri.getHost() != null && uri.getHost().equalsIgnoreCase(home.getHost())
                && portOf(uri) == portOf(home);
    }

    private final class Pages extends WebViewClient {
        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
            if (scheme.equals("diacare")) {             // the web app's "Change computer" link
                changeComputer();
                return true;
            }
            if (onOurComputer(uri)) {
                return false;
            }
            if (scheme.equals("http") || scheme.equals("https") || scheme.equals("mailto") || scheme.equals("tel")) {
                try {                                   // other sites open in the phone's browser, not here
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (ActivityNotFoundException e) {
                    Toast.makeText(MainActivity.this, R.string.no_browser, Toast.LENGTH_LONG).show();
                }
            }
            return true;
        }

        @Override
        public void onPageStarted(WebView view, String url, android.graphics.Bitmap favicon) {
            failed = false;
            progress.setVisibility(View.VISIBLE);
        }

        @Override
        public void onPageFinished(WebView view, String url) {
            progress.setVisibility(View.GONE);
            if (!failed) {
                error.setVisibility(View.GONE);
            }
            CookieManager.getInstance().flush();
        }

        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError problem) {
            if (request.isForMainFrame()) {
                failed = true;
                progress.setVisibility(View.GONE);
                error.setVisibility(View.VISIBLE);
            }
        }
    }

    private void reload() {
        failed = false;
        error.setVisibility(View.GONE);
        if (web.getUrl() == null || web.getUrl().startsWith("about:")) {
            web.loadUrl(base + "/");
        } else {
            web.reload();
        }
    }

    private void changeComputer() {
        startActivity(new Intent(this, ConnectActivity.class));
    }

    @Override
    public void onBackPressed() {
        if (web != null && error.getVisibility() != View.VISIBLE && web.canGoBack()) {
            web.goBack();
        } else {
            super.onBackPressed();
        }
    }

    // ---------------------------------------------------------------- uploading a report
    private final class Chrome extends WebChromeClient {
        @Override
        public void onProgressChanged(WebView view, int percent) {
            progress.setProgress(percent);
        }

        @Override
        public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback, FileChooserParams params) {
            if (upload != null) {
                upload.onReceiveValue(null);
            }
            upload = callback;

            Intent pick = new Intent(Intent.ACTION_GET_CONTENT);
            pick.addCategory(Intent.CATEGORY_OPENABLE);
            pick.setType("*/*");
            pick.putExtra(Intent.EXTRA_MIME_TYPES, new String[]{"application/pdf", "image/jpeg", "image/png"});
            Intent chooser = Intent.createChooser(pick, getString(R.string.choose_report));

            photo = newPhoto();
            if (photo != null) {                        // offer "take a photo" next to "choose a file"
                Intent camera = new Intent(MediaStore.ACTION_IMAGE_CAPTURE);
                camera.putExtra(MediaStore.EXTRA_OUTPUT, photo);
                camera.addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION | Intent.FLAG_GRANT_READ_URI_PERMISSION);
                chooser.putExtra(Intent.EXTRA_INITIAL_INTENTS, new Intent[]{camera});
            }
            try {
                startActivityForResult(chooser, PICK_REPORT);
            } catch (ActivityNotFoundException e) {
                discardPhoto();
                upload = null;
                Toast.makeText(MainActivity.this, R.string.no_picker, Toast.LENGTH_LONG).show();
                return false;
            }
            return true;
        }
    }

    /** A new, empty picture in the phone's gallery for the camera to fill. Android 10 and newer only. */
    private Uri newPhoto() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
            return null;                                // older versions would need a storage permission
        }
        try {
            ContentValues values = new ContentValues();
            String stamp = new SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(new Date());
            values.put(MediaStore.Images.Media.DISPLAY_NAME, "DiaCare_report_" + stamp + ".jpg");
            values.put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg");
            values.put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/DiaCare");
            return getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values);
        } catch (RuntimeException e) {
            return null;
        }
    }

    private void discardPhoto() {
        if (photo != null) {
            try {
                getContentResolver().delete(photo, null, null);
            } catch (RuntimeException e) {
                // nothing to clean up
            }
            photo = null;
        }
    }

    private boolean hasContent(Uri uri) {
        try (InputStream in = getContentResolver().openInputStream(uri)) {
            return in != null && in.read() != -1;
        } catch (IOException | RuntimeException e) {
            return false;
        }
    }

    @Override
    protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != PICK_REPORT || upload == null) {
            return;
        }
        Uri[] chosen = null;
        if (result == RESULT_OK) {
            Uri picked = data == null ? null : data.getData();
            if (picked != null) {
                chosen = new Uri[]{picked};
            } else if (photo != null && hasContent(photo)) {
                chosen = new Uri[]{photo};
                photo = null;                           // keep the picture that was just taken
            }
        }
        discardPhoto();                                 // the empty placeholder, when the camera was not used
        upload.onReceiveValue(chosen);
        upload = null;
    }

    // ---------------------------------------------------------------- downloads (the PDF summary, report files)
    private void download(String url, String disposition, String mime) {
        try {
            if (!onOurComputer(Uri.parse(url))) {
                return;
            }
            String name = URLUtil.guessFileName(url, disposition, mime);
            DownloadManager.Request request = new DownloadManager.Request(Uri.parse(url));
            String cookie = CookieManager.getInstance().getCookie(url);
            if (cookie != null) {
                request.addRequestHeader("Cookie", cookie);        // the download is made as the signed-in user
            }
            request.addRequestHeader("User-Agent", web.getSettings().getUserAgentString());
            request.setTitle(name);
            request.setMimeType(mime);
            request.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                request.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, name);
            } else {
                request.setDestinationInExternalFilesDir(this, Environment.DIRECTORY_DOWNLOADS, name);
            }
            ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(request);
            Toast.makeText(this, getString(R.string.downloading, name), Toast.LENGTH_LONG).show();
        } catch (RuntimeException e) {
            Toast.makeText(this, R.string.download_failed, Toast.LENGTH_LONG).show();
        }
    }

    // ---------------------------------------------------------------- life cycle
    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if (web != null) {
            web.saveState(out);
        }
    }

    @Override
    protected void onPause() {
        if (web != null) {
            web.onPause();
            CookieManager.getInstance().flush();
        }
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (web != null) {
            web.onResume();
        }
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.stopLoading();
            web.setWebChromeClient(null);
            web.destroy();
            web = null;
        }
        super.onDestroy();
    }
}
