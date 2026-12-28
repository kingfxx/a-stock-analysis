package io.github.kingfxx.investment

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.util.Base64
import android.webkit.CookieManager
import android.webkit.URLUtil
import android.webkit.WebView
import android.widget.Toast
import org.json.JSONTokener
import org.json.JSONObject
import java.net.URL
import javax.net.ssl.HttpsURLConnection

internal class SiteDownloads(private val activity: Activity, private val site: SiteOrigin) {
    private var pending: ((Uri) -> Unit)? = null

    fun choose(view: WebView, url: String, disposition: String?, mime: String?) {
        if (!site.contains(view.url) || pending != null) return
        val filename = URLUtil.guessFileName(url, disposition, mime)
        when {
            site.contains(url) -> offer(filename, mime) { destination ->
                copyFromSite(url, view.settings.userAgentString, destination)
            }
            url.startsWith("blob:") && site.contains(url.removePrefix("blob:")) ->
                readBlob(view, url, filename, mime)
            else -> feedback("当前链接无法在应用内保存")
        }
    }

    private fun readBlob(view: WebView, url: String, filename: String, mime: String?) {
        // The exports already belong to the current document. Read only this object URL.
        view.evaluateJavascript("""
            (() => {
              const slot = window.__investmentDownload = { result: null };
              fetch(${JSONObject.quote(url)}).then(response => response.blob()).then(blob => {
                if (blob.size > 4194304) throw Error();
                const reader = new FileReader();
                reader.onload = () => { slot.result = reader.result.split(',')[1]; };
                reader.onerror = () => { slot.result = false; };
                reader.readAsDataURL(blob);
              }).catch(() => { slot.result = false; });
            })()
        """.trimIndent(), null)
        readBlobResult(view, filename, mime, 40)
    }

    private fun readBlobResult(view: WebView, filename: String, mime: String?, attempts: Int) {
        if (activity.isDestroyed || !site.contains(view.url)) return
        view.evaluateJavascript("""
            (() => {
              const result = window.__investmentDownload?.result ?? null;
              if (result !== null) delete window.__investmentDownload;
              return result;
            })()
        """.trimIndent()) { result ->
            if (activity.isDestroyed) return@evaluateJavascript
            when {
                result == "null" && attempts > 0 ->
                    view.postDelayed({ readBlobResult(view, filename, mime, attempts - 1) }, 100)
                result.startsWith('"') -> {
                    val bytes = Base64.decode(JSONTokener(result).nextValue() as String, Base64.DEFAULT)
                    offer(filename, mime) { destination ->
                        checkNotNull(activity.contentResolver.openOutputStream(destination, "w")).use {
                            it.write(bytes)
                        }
                    }
                }
                else -> feedback("无法读取此导出文件")
            }
        }
    }

    private fun offer(filename: String, mime: String?, write: (Uri) -> Unit) {
        if (pending != null) return
        pending = write
        val intent = Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            type = mime?.substringBefore(';')?.takeIf { '/' in it } ?: "application/octet-stream"
            putExtra(Intent.EXTRA_TITLE, filename)
        }
        try {
            activity.startActivityForResult(intent, SAVE_REQUEST)
        } catch (_: ActivityNotFoundException) {
            pending = null
            feedback("找不到可用的保存位置")
        }
    }

    fun save(destination: Uri?) {
        val write = pending
        pending = null
        if (destination?.scheme != "content" || write == null) return
        Thread {
            val saved = runCatching { write(destination) }.isSuccess
            activity.runOnUiThread { feedback(if (saved) "文件已保存" else "保存失败，请重新下载") }
        }.start()
    }

    private fun copyFromSite(address: String, agent: String, destination: Uri) {
        val request = URL(address).openConnection() as HttpsURLConnection
        try {
            request.instanceFollowRedirects = false
            request.connectTimeout = 15_000
            request.readTimeout = 30_000
            request.setRequestProperty("User-Agent", agent)
            CookieManager.getInstance().getCookie(address)?.let { request.setRequestProperty("Cookie", it) }
            check(request.responseCode in 200..299)
            request.inputStream.use { input ->
                checkNotNull(activity.contentResolver.openOutputStream(destination, "w")).use { output ->
                    input.copyTo(output)
                }
            }
        } finally {
            request.disconnect()
        }
    }

    private fun feedback(message: String) {
        if (!activity.isDestroyed) Toast.makeText(activity, message, Toast.LENGTH_LONG).show()
    }

    companion object { const val SAVE_REQUEST = 43 }
}
