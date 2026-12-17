package app.notracktunes.data

import android.net.Uri
import android.util.Base64
import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocketFactory
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/** What a pairing QR code / notracktunes://pair link contains. */
data class Pairing(val url: String, val token: String, val pin: String?) {
    companion object {
        fun parse(text: String): Pairing? {
            val u = runCatching { Uri.parse(text.trim()) }.getOrNull() ?: return null
            if (u.scheme != "notracktunes" || u.host != "pair") return null
            val url = u.getQueryParameter("u") ?: return null
            val token = u.getQueryParameter("t") ?: return null
            if (!url.startsWith("https://") && !url.startsWith("http://")) return null
            val pin = u.getQueryParameter("fp")?.takeIf { it.length == 44 }
            return Pairing(url, token, pin)
        }
    }
}

/**
 * Certificate pinning for a server with its own (self-signed) certificate: a certificate is accepted
 * if the system trusts it, or if its public key matches the pin from pairing. Pinning, not custom crypto:
 * the TLS handshake itself stays the platform's.
 */
object Pinning {
    fun spki(cert: X509Certificate): String =
        Base64.encodeToString(MessageDigest.getInstance("SHA-256").digest(cert.publicKey.encoded), Base64.NO_WRAP)

    private val system: X509TrustManager by lazy {
        val f = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
        f.init(null as KeyStore?)
        f.trustManagers.filterIsInstance<X509TrustManager>().first()
    }

    class PinnedTrust(private val pin: () -> String?) : X509TrustManager {
        override fun checkClientTrusted(chain: Array<out X509Certificate>, authType: String) = system.checkClientTrusted(chain, authType)
        override fun getAcceptedIssuers(): Array<X509Certificate> = system.acceptedIssuers
        override fun checkServerTrusted(chain: Array<out X509Certificate>, authType: String) {
            try {
                system.checkServerTrusted(chain, authType)
            } catch (e: CertificateException) {
                val p = pin() ?: throw e
                val leaf = chain.firstOrNull() ?: throw e
                leaf.checkValidity()
                if (spki(leaf) != p) throw CertificateException("Server certificate doesn't match the paired one")
            }
        }
    }

    fun socketFactory(tm: X509TrustManager): SSLSocketFactory =
        SSLContext.getInstance("TLS").apply { init(null, arrayOf(tm), null) }.socketFactory

    /** Normal hostname checks, except the paired server's pinned key also counts for its address. */
    fun hostnameVerifier(default: HostnameVerifier, pinnedHost: () -> String?, pin: () -> String?) =
        HostnameVerifier { host, session ->
            if (default.verify(host, session)) return@HostnameVerifier true
            val p = pin() ?: return@HostnameVerifier false
            if (!host.equals(pinnedHost(), ignoreCase = true)) return@HostnameVerifier false
            val leaf = runCatching { session.peerCertificates.firstOrNull() as? X509Certificate }.getOrNull()
            leaf != null && spki(leaf) == p
        }
}
