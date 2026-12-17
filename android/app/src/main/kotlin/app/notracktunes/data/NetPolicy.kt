package app.notracktunes.data

import okhttp3.HttpUrl
import java.net.Inet4Address
import java.net.Inet6Address
import java.net.InetAddress

/**
 * Plain http is allowed only to this phone and to private/VPN IP addresses, where the network
 * itself (your Wi-Fi, a WireGuard/Tailscale tunnel) protects the traffic. Only IP *literals* count:
 * a hostname could resolve to a public address, so hostnames need https.
 */
object NetPolicy {
    fun isPrivateHost(host: String): Boolean {
        if (host == "localhost") return true
        val literal = host.trim('[', ']')
        val looksLikeIp = literal.isNotEmpty() && (literal.all { it.isDigit() || it == '.' } || ':' in literal)
        if (!looksLikeIp) return false
        val addr = runCatching { InetAddress.getByName(literal) }.getOrNull() ?: return false  // literal: no DNS lookup
        if (addr.isLoopbackAddress || addr.isSiteLocalAddress || addr.isLinkLocalAddress) return true // 127/8, 10/8, 172.16/12, 192.168/16, 169.254/16
        val b = addr.address
        return when (addr) {
            is Inet4Address -> (b[0].toInt() and 0xff) == 100 && (b[1].toInt() and 0xc0) == 64        // 100.64/10 (Tailscale, CGNAT)
            is Inet6Address -> (b[0].toInt() and 0xfe) == 0xfc                                          // fc00::/7 (ULA, WireGuard setups)
            else -> false
        }
    }

    fun cleartextAllowed(url: HttpUrl): Boolean = url.isHttps || isPrivateHost(url.host)

    fun isPlainHttp(url: HttpUrl): Boolean = !url.isHttps
}
