package org.diacare.app;

import android.content.Context;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InterfaceAddress;
import java.net.MalformedURLException;
import java.net.NetworkInterface;
import java.net.SocketException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;

/** Where the DiaCare AI computer is: remembering its address, tidying what was typed, checking it answers. */
final class Server {
    static final int DEFAULT_PORT = 8000;
    /** DiaCare moves to the next port when its usual one is taken, so a few ports are tried: 8000 to 8004. */
    static final int PORT_COUNT = 5;
    private static final String PREFS = "diacare";
    private static final String KEY_URL = "server_url";

    private Server() {
    }

    static String saved(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).getString(KEY_URL, null);
    }

    static void save(Context context, String base) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit().putString(KEY_URL, base).apply();
    }

    /**
     * Turns what a person types into a base address: "192.168.1.20" and "192.168.1.20:8000/" both become
     * "http://192.168.1.20:8000". Returns null if it cannot be an address.
     */
    static String normalise(String typed) {
        String text = typed == null ? "" : typed.trim();
        if (text.isEmpty() || text.contains(" ")) {
            return null;
        }
        if (!text.toLowerCase(Locale.ROOT).startsWith("http://") && !text.toLowerCase(Locale.ROOT).startsWith("https://")) {
            text = "http://" + text;
        }
        try {
            URL url = new URL(text);
            String scheme = url.getProtocol().toLowerCase(Locale.ROOT);
            String host = url.getHost();
            if (host == null || host.isEmpty()) {
                return null;
            }
            int port = url.getPort();
            if (port == -1 && scheme.equals("http")) {
                port = DEFAULT_PORT;
            }
            if (port != -1 && (port < 1 || port > 65535)) {
                return null;
            }
            return scheme + "://" + host + (port == -1 ? "" : ":" + port);
        } catch (MalformedURLException e) {
            return null;
        }
    }

    /**
     * The addresses worth trying for what was typed. With a port, or with https, that is the one address.
     * Without a port it is the usual port first and then the next few, because DiaCare moves up a port
     * when another program (or another DiaCare window) already has the usual one.
     */
    static List<String> candidates(String typed) {
        List<String> out = new ArrayList<>();
        String base = normalise(typed);
        if (base == null) {
            return out;
        }
        out.add(base);
        String text = typed.trim();
        int schemeEnd = text.indexOf("://");
        String rest = schemeEnd < 0 ? text : text.substring(schemeEnd + 3);
        int slash = rest.indexOf('/');
        String hostPart = slash < 0 ? rest : rest.substring(0, slash);
        boolean portTyped = hostPart.matches(".*:\\d+");
        if (!portTyped && base.startsWith("http://")) {
            String withoutPort = base.substring(0, base.lastIndexOf(':'));
            for (int port = DEFAULT_PORT + 1; port < DEFAULT_PORT + PORT_COUNT; port++) {
                out.add(withoutPort + ":" + port);
            }
        }
        return out;
    }

    /** True if a DiaCare AI server answers at this address. Never call this on the main thread. */
    static boolean answers(String base, int timeoutMs) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(base + "/api/ping").openConnection();
            connection.setConnectTimeout(timeoutMs);
            connection.setReadTimeout(timeoutMs);
            connection.setInstanceFollowRedirects(false);
            connection.setUseCaches(false);
            connection.setRequestProperty("Accept", "application/json");
            if (connection.getResponseCode() != 200) {
                return false;
            }
            byte[] buffer = new byte[512];
            int length = 0;
            try (InputStream in = connection.getInputStream()) {
                int read;
                while (length < buffer.length && (read = in.read(buffer, length, buffer.length - length)) > 0) {
                    length += read;
                }
            }
            return new String(buffer, 0, length, StandardCharsets.UTF_8).contains("\"DiaCare AI\"");
        } catch (IOException | RuntimeException e) {
            return false;
        } finally {
            if (connection != null) {
                connection.disconnect();
            }
        }
    }

    /** Every other address on this phone's local network (at most about a thousand). */
    static List<String> neighbours() {
        List<String> out = new ArrayList<>();
        try {
            for (NetworkInterface network : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!network.isUp() || network.isLoopback()) {
                    continue;
                }
                for (InterfaceAddress entry : network.getInterfaceAddresses()) {
                    InetAddress own = entry.getAddress();
                    if (!(own instanceof Inet4Address) || !own.isSiteLocalAddress()) {
                        continue;
                    }
                    int prefix = entry.getNetworkPrefixLength();
                    if (prefix < 22 || prefix > 30) {
                        prefix = 24;
                    }
                    byte[] b = own.getAddress();
                    int ip = ((b[0] & 0xff) << 24) | ((b[1] & 0xff) << 16) | ((b[2] & 0xff) << 8) | (b[3] & 0xff);
                    int mask = -1 << (32 - prefix);
                    int first = ip & mask;
                    int size = ~mask;
                    for (int host = 1; host < size; host++) {
                        int candidate = first | host;
                        if (candidate != ip) {
                            out.add(((candidate >>> 24) & 0xff) + "." + ((candidate >>> 16) & 0xff) + "."
                                    + ((candidate >>> 8) & 0xff) + "." + (candidate & 0xff));
                        }
                    }
                }
            }
        } catch (SocketException | RuntimeException e) {
            // no usable network information: the caller reports "not on Wi-Fi"
        }
        return out;
    }
}
