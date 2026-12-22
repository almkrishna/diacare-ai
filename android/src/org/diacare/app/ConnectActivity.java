package org.diacare.app;

import android.app.Activity;
import android.content.Intent;
import android.os.Bundle;
import android.view.View;
import android.view.inputmethod.EditorInfo;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ProgressBar;
import android.widget.TextView;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/** Asks which computer runs DiaCare AI: type its address, or let the app look for it on the Wi-Fi. */
public class ConnectActivity extends Activity {
    private static final int SEARCH_THREADS = 96;
    private static final int KNOCK_TIMEOUT_MS = 400;

    private EditText address;
    private Button connect;
    private Button find;
    private ProgressBar busy;
    private TextView status;
    private volatile ExecutorService search;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        setContentView(R.layout.activity_connect);
        address = findViewById(R.id.address);
        connect = findViewById(R.id.connect);
        find = findViewById(R.id.find);
        busy = findViewById(R.id.busy);
        status = findViewById(R.id.status);

        String saved = Server.saved(this);
        if (saved != null) {
            address.setText(saved.startsWith("http://") ? saved.substring(7) : saved);
        }
        connect.setOnClickListener(v -> tryAddress(address.getText().toString()));
        find.setOnClickListener(v -> {
            if (search == null) {
                startSearch();
            } else {
                stopSearch();
                working(false, "");
            }
        });
        address.setOnEditorActionListener((view, action, event) -> {
            if (action == EditorInfo.IME_ACTION_GO || action == EditorInfo.IME_ACTION_DONE) {
                tryAddress(address.getText().toString());
                return true;
            }
            return false;
        });
    }

    @Override
    protected void onDestroy() {
        stopSearch();
        super.onDestroy();
    }

    private void working(boolean on, String message) {
        busy.setVisibility(on ? View.VISIBLE : View.GONE);
        connect.setEnabled(!on);
        address.setEnabled(!on);
        find.setEnabled(!on || search != null);
        find.setText(search != null ? R.string.cancel_search : R.string.find);
        status.setText(message);
    }

    // ---------------------------------------------------------------- a typed address
    private void tryAddress(String typed) {
        final List<String> bases = Server.candidates(typed);
        if (bases.isEmpty()) {
            working(false, getString(R.string.bad_address));
            return;
        }
        working(true, getString(R.string.connecting, bases.get(0)));
        new Thread(() -> {
            // The address as typed first; with no port typed, the next few ports as well.
            String answering = null;
            for (int i = 0; i < bases.size() && answering == null; i++) {
                if (Server.answers(bases.get(i), i == 0 ? 5000 : 1500)) {
                    answering = bases.get(i);
                }
            }
            final String good = answering;
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) {
                    return;
                }
                if (good != null) {
                    address.setText(good.startsWith("http://") ? good.substring(7) : good);
                    open(good);
                } else {
                    working(false, getString(R.string.no_answer, bases.get(0)));
                }
            });
        }).start();
    }

    private void open(String base) {
        Server.save(this, base);
        startActivity(new Intent(this, MainActivity.class)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK));
        finish();
    }

    // ---------------------------------------------------------------- looking on the Wi-Fi
    private void startSearch() {
        final List<String> hosts = Server.neighbours();
        if (hosts.isEmpty()) {
            working(false, getString(R.string.no_wifi));
            return;
        }
        final ExecutorService pool = Executors.newFixedThreadPool(SEARCH_THREADS);
        search = pool;
        working(true, getString(R.string.searching, hosts.size()));
        final AtomicReference<String> found = new AtomicReference<>();
        // The usual port on every address first, then the next few ports: DiaCare moves up a port when
        // the usual one is taken on the computer.
        for (int offset = 0; offset < Server.PORT_COUNT; offset++) {
            final int port = Server.DEFAULT_PORT + offset;
            for (final String host : hosts) {
                pool.execute(() -> {
                    if (found.get() != null || Thread.currentThread().isInterrupted()) {
                        return;
                    }
                    // A quick knock on the port first: most addresses have nothing there.
                    try (Socket socket = new Socket()) {
                        socket.connect(new InetSocketAddress(host, port), KNOCK_TIMEOUT_MS);
                    } catch (IOException | RuntimeException e) {
                        return;
                    }
                    String base = "http://" + host + ":" + port;
                    if (Server.answers(base, 2500)) {
                        found.compareAndSet(null, base);
                    }
                });
            }
        }
        pool.shutdown();
        new Thread(() -> {
            try {
                while (!pool.awaitTermination(200, TimeUnit.MILLISECONDS)) {
                    if (found.get() != null) {
                        pool.shutdownNow();
                    }
                }
            } catch (InterruptedException e) {
                pool.shutdownNow();
            }
            final String base = found.get();
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed() || search != pool) {
                    return;             // stopped by the user, or the screen is gone
                }
                search = null;
                if (base != null) {
                    address.setText(base.substring(7));
                    working(false, getString(R.string.found, base));
                    open(base);
                } else {
                    working(false, getString(R.string.not_found));
                }
            });
        }).start();
    }

    private void stopSearch() {
        ExecutorService pool = search;
        search = null;
        if (pool != null) {
            pool.shutdownNow();
        }
    }
}
