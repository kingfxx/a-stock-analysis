package io.github.kingfxx.investment

import java.net.URI

internal class SiteOrigin(val home: String) {
    private val origin = URI(home)

    fun contains(url: String?): Boolean {
        val candidate = parse(url) ?: return false
        return candidate.host.equals(origin.host, ignoreCase = true) &&
            effectivePort(candidate) == effectivePort(origin)
    }

    fun httpsHost(url: String?): String? = parse(url)?.host

    private fun parse(url: String?): URI? = url?.let {
        runCatching { URI(it) }.getOrNull()?.takeIf { uri ->
            uri.scheme.equals("https", ignoreCase = true) && uri.host != null &&
                uri.userInfo == null && (uri.port == -1 || uri.port in 1..65535)
        }
    }

    private fun effectivePort(uri: URI) = if (uri.port == -1) 443 else uri.port
}
