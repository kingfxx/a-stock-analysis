package io.github.kingfxx.investment

import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.content.pm.ActivityInfo
import org.json.JSONObject
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Message
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.webkit.CookieManager
import android.webkit.JsResult
import android.webkit.RenderProcessGoneDetail
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import java.io.ByteArrayInputStream
import java.net.InetAddress
import java.net.URI

class MainActivity : Activity() {
    private val site = SiteOrigin(BuildConfig.SITE_URL)
    private lateinit var root: FrameLayout
    private lateinit var surfaces: FrameLayout
    private lateinit var primary: WebView
    private lateinit var loginPanel: LoginPanel
    private lateinit var progress: ProgressBar
    private lateinit var failure: LinearLayout
    private lateinit var message: TextView
    private lateinit var lanButton: Button
    private var secondary: WebView? = null
    private var popupFromGesture = false
    private val visible: WebView get() = secondary ?: primary
    private val retryUrls = mutableMapOf<WebView, String>()
    private val failedViews = mutableSetOf<WebView>()
    private var lastPage: String? = null
    private var fileSelection: ValueCallback<Array<Uri>>? = null
    private lateinit var downloads: SiteDownloads
    private val orientationModes = mapOf(
        "system" to ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED,
        "portrait" to ActivityInfo.SCREEN_ORIENTATION_SENSOR_PORTRAIT,
        "landscape" to ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
    )
    private var direction = "system"

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        direction = getPreferences(MODE_PRIVATE).getString("direction", null)
            ?.takeIf { it in orientationModes } ?: "system"
        requestedOrientation = orientationModes.getValue(direction)
        if (Build.VERSION.SDK_INT >= 30) window.setDecorFitsSystemWindows(false)
        root = FrameLayout(this)
        surfaces = FrameLayout(this)
        progress = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
        }
        message = TextView(this).apply { gravity = Gravity.CENTER; textSize = 16f }
        lanButton = Button(this).apply {
            text = "允许访问局域网"
            visibility = View.GONE
            setOnClickListener { requestPermissions(arrayOf(LAN_PERMISSION), LAN_REQUEST) }
        }
        failure = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(dp(24), dp(16), dp(24), dp(16))
            addView(message)
            addView(Button(context).apply {
                text = "重新连接"
                setOnClickListener { retry() }
            })
            addView(lanButton)
            visibility = View.GONE
        }
        downloads = SiteDownloads(this, site)
        loginPanel = LoginPanel(this, site) {
            primary.takeIf { it === visible && it !in failedViews && !isDestroyed }
        }
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(loginPanel, LinearLayout.LayoutParams(-1, -2))
            addView(surfaces, LinearLayout.LayoutParams(-1, 0, 1f))
        }
        root.addView(content, FrameLayout.LayoutParams(-1, -1))
        root.addView(failure, FrameLayout.LayoutParams(-1, -1))
        root.addView(progress, FrameLayout.LayoutParams(-1, dp(3), Gravity.TOP))
        setContentView(root)
        if (Build.VERSION.SDK_INT >= 30) {
            root.setOnApplyWindowInsetsListener { _, insets ->
                val bars = insets.getInsets(
                    WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime()
                )
                root.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                WindowInsets.CONSUMED
            }
            root.requestApplyInsets()
        }
        if (Build.VERSION.SDK_INT >= 33) {
            onBackInvokedDispatcher.registerOnBackInvokedCallback(0, ::back)
        }
        primary = createWebView()
        surfaces.addView(primary)
        val start = savedInstanceState?.getString("lastPage")?.takeIf(site::contains) ?: site.home
        retryUrls[primary] = start
        primary.loadUrl(start)
    }

    private fun createWebView(): WebView = WebView(this).apply {
        isSaveEnabled = false
        importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            setSupportMultipleWindows(true)
            javaScriptCanOpenWindowsAutomatically = false
            setSupportZoom(true)
            builtInZoomControls = true
            displayZoomControls = false
            useWideViewPort = true
            userAgentString += " InvestmentResearchAndroid/1 RotationControl/1"
            if (Build.VERSION.SDK_INT >= 33) isAlgorithmicDarkeningAllowed = false
        }
        CookieManager.getInstance().setAcceptThirdPartyCookies(this, false)
        webViewClient = PageClient()
        webChromeClient = WindowClient()
        setDownloadListener { url, _, disposition, mime, _ ->
            downloads.choose(this, url, disposition, mime)
        }
    }

    private inner class PageClient : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val url = request.url.toString()
            if (url.startsWith("investment-orientation:")) {
                val mode = url.removePrefix("investment-orientation:")
                if (view === visible && request.isForMainFrame && request.hasGesture() &&
                    !request.isRedirect && site.contains(view.url) && mode in orientationModes) {
                    direction = mode
                    getPreferences(MODE_PRIVATE).edit().putString("direction", mode).apply()
                    requestedOrientation = orientationModes.getValue(mode)
                    view.evaluateJavascript("document.documentElement.dataset.direction='$mode'", null)
                }
                return true
            }
            val fromPopup = view === secondary && popupFromGesture && request.isForMainFrame
            if (fromPopup) popupFromGesture = false
            if (site.contains(url)) {
                if (request.isForMainFrame && request.method == "GET") retryUrls[view] = url
                return false
            }
            if (request.isForMainFrame && (request.hasGesture() || fromPopup) && !request.isRedirect) {
                site.httpsHost(url)?.let { confirmExternal(url, it) }
            }
            if (request.isForMainFrame && view === secondary && (fromPopup || view.url == "about:blank")) {
                view.post { if (view === secondary) closeSecondary() }
            }
            return true
        }

        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
            val url = request.url.toString()
            if (!request.isForMainFrame || site.contains(url) || url == "about:blank") return null
            return WebResourceResponse("text/plain", "utf-8", 403, "Forbidden", emptyMap(),
                ByteArrayInputStream(ByteArray(0)))
        }

        override fun onPageStarted(view: WebView, url: String, favicon: android.graphics.Bitmap?) {
            if (view === primary) loginPanel.reset()
            if (site.contains(url)) {
                failedViews.remove(view)
                if (view === visible) {
                    showPage()
                    progress.visibility = View.VISIBLE
                }
            } else if (url != "about:blank" || view !== secondary) {
                view.stopLoading()
                fail(view, "无法打开此页面")
            }
        }

        override fun onPageFinished(view: WebView, url: String) {
            if (view === primary && view.url == url && site.contains(url)) loginPanel.showForPage()
            if (!site.contains(url) || view.url != url || view in failedViews ||
                Uri.parse(url).path !in setOf("/", "/portfolio", "/indices")) return
            view.evaluateJavascript("""
                (() => {
                  document.documentElement.dataset.direction = '$direction';
                  return !document.querySelector('link[data-mobile-styles]') &&
                    ![...document.scripts].some(s => s.textContent.includes('/mobile.css')) &&
                    new URLSearchParams(location.search).get('mobile') !== '0' &&
                    !!document.querySelector('.stock-sidebar, .scenarios');
                })()
            """.trimIndent()) { legacy ->
                if (legacy != "true" || isDestroyed || view.url != url) return@evaluateJavascript
                val css = assets.open("mobile.css").bufferedReader().use { it.readText() }
                val script = assets.open("mobile.js").bufferedReader().use { it.readText() }
                view.evaluateJavascript("""
                    (() => {
                      if (location.origin !== new URL(${JSONObject.quote(site.home)}).origin ||
                          document.querySelector('[data-mobile-styles]')) return;
                      const style = document.createElement('style');
                      style.dataset.mobileStyles = '';
                      style.textContent = ${JSONObject.quote(css)};
                      document.head.append(style);
                      $script
                    })()
                """.trimIndent(), null)
            }
        }

        override fun onPageCommitVisible(view: WebView, url: String) {
            if (!site.contains(url) || view in failedViews) return
            if (view === primary && Uri.parse(url).path !in setOf("/nas/login", "/nas/logout")) {
                lastPage = url
            }
            CookieManager.getInstance().flush()
            if (view === visible) updateBars(view)
        }

        override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
            if (!request.isForMainFrame) return
            if (request.method == "GET" && site.contains(request.url.toString())) {
                retryUrls[view] = request.url.toString()
            }
            val detail = if (error.errorCode == ERROR_FAILED_SSL_HANDSHAKE) {
                "无法验证服务器证书"
            } else {
                "无法连接投资研究。请检查网络连接。"
            }
            fail(view, detail)
            if (error.errorCode != ERROR_FAILED_SSL_HANDSHAKE) checkLocalRoute(view)
        }

        override fun onReceivedSslError(view: WebView, handler: android.webkit.SslErrorHandler,
                                        error: android.net.http.SslError) {
            handler.cancel()
            if (site.contains(error.url) && error.url == retryUrls[view]) {
                fail(view, "无法验证服务器证书")
            }
        }

        override fun onReceivedHttpError(view: WebView, request: WebResourceRequest,
                                         response: WebResourceResponse) {
            if (view === primary && response.statusCode == 401 && site.contains(request.url.toString()) &&
                request.url.path?.startsWith("/api/") == true) loginPanel.sessionExpired()
            if (request.isForMainFrame && response.statusCode >= 500) {
                if (request.method == "GET" && site.contains(request.url.toString())) {
                    retryUrls[view] = request.url.toString()
                }
                fail(view, "服务器暂时不可用（${response.statusCode}）")
            }
        }

        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            if (view !== primary && view !== secondary) return true
            loginPanel.reset()
            if (view === secondary) {
                closeSecondary()
            } else {
                closeSecondary()
                surfaces.removeView(view)
                failedViews.remove(view)
                retryUrls.remove(view)
                view.destroy()
                primary = createWebView()
                surfaces.addView(primary)
                retryUrls[primary] = lastPage ?: site.home
                fail(primary, "网页已关闭，请重新连接")
            }
            return true
        }
    }

    private inner class WindowClient : WebChromeClient() {
        override fun onProgressChanged(view: WebView, value: Int) {
            if (view !== visible) return
            progress.progress = value
            progress.visibility = if (value < 100 && view !in failedViews) View.VISIBLE else View.GONE
        }

        override fun onCreateWindow(view: WebView, isDialog: Boolean, isUserGesture: Boolean,
                                    resultMsg: Message): Boolean {
            if (!isUserGesture || view !== primary || secondary != null || !site.contains(view.url)) return false
            val child = createWebView()
            loginPanel.reset()
            secondary = child
            popupFromGesture = true
            surfaces.addView(child)
            primary.visibility = View.INVISIBLE
            (resultMsg.obj as WebView.WebViewTransport).webView = child
            resultMsg.sendToTarget()
            return true
        }

        override fun onCloseWindow(window: WebView) {
            if (window === secondary) closeSecondary()
        }

        override fun onShowFileChooser(view: WebView, callback: ValueCallback<Array<Uri>>,
                                       parameters: FileChooserParams): Boolean {
            if (view !== visible || !site.contains(view.url)) return false
            fileSelection?.onReceiveValue(null)
            fileSelection = callback
            try {
                startActivityForResult(parameters.createIntent(), FILE_REQUEST)
            } catch (_: ActivityNotFoundException) {
                fileSelection = null
                callback.onReceiveValue(null)
                notifyUser("找不到可用的文件选择器")
            }
            return true
        }

        override fun onJsBeforeUnload(view: WebView, url: String, text: String, result: JsResult): Boolean {
            AlertDialog.Builder(this@MainActivity)
                .setMessage("此页面有尚未保存的更改。要离开吗？")
                .setNegativeButton("继续编辑") { _, _ -> result.cancel() }
                .setPositiveButton("离开页面") { _, _ -> result.confirm() }
                .setOnCancelListener { result.cancel() }
                .show()
            return true
        }
    }

    private fun confirmExternal(url: String, host: String) {
        AlertDialog.Builder(this).setMessage("在系统浏览器打开 $host？")
            .setNegativeButton("取消", null)
            .setPositiveButton("打开") { _, _ ->
                try {
                    startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE))
                } catch (_: ActivityNotFoundException) {
                    notifyUser("找不到可用的浏览器")
                }
            }.show()
    }

    private fun checkLocalRoute(view: WebView) {
        if (Build.VERSION.SDK_INT < 37 || checkSelfPermission(LAN_PERMISSION) == PackageManager.PERMISSION_GRANTED) return
        Thread {
            val local = runCatching {
                InetAddress.getAllByName(URI(site.home).host).any { address ->
                    address.isSiteLocalAddress || address.isLinkLocalAddress ||
                        (address.address.size == 16 && (address.address.first().toInt() and 0xfe) == 0xfc)
                }
            }.getOrDefault(false)
            runOnUiThread {
                if (!isDestroyed && local && view === visible && view in failedViews) {
                    lanButton.visibility = View.VISIBLE
                }
            }
        }.start()
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, results)
        if (requestCode == LAN_REQUEST && results.firstOrNull() == PackageManager.PERMISSION_GRANTED) retry()
    }

    private fun retry() {
        val view = visible
        view.loadUrl(retryUrls[view] ?: site.home)
    }

    private fun fail(view: WebView, text: String) {
        if (view === primary) loginPanel.reset()
        failedViews.add(view)
        if (view !== visible) return
        surfaces.visibility = View.INVISIBLE
        progress.visibility = View.GONE
        message.text = text
        failure.visibility = View.VISIBLE
        lanButton.visibility = View.GONE
    }

    private fun showPage() {
        surfaces.visibility = View.VISIBLE
        failure.visibility = View.GONE
    }

    private fun closeSecondary() {
        val child = secondary ?: return
        secondary = null
        popupFromGesture = false
        failedViews.remove(child)
        retryUrls.remove(child)
        surfaces.removeView(child)
        child.destroy()
        primary.visibility = View.VISIBLE
        loginPanel.showForPage()
        progress.visibility = View.GONE
        showPage()
        updateBars(primary)
    }

    private fun updateBars(view: WebView) {
        if (Build.VERSION.SDK_INT < 30 || !site.contains(view.url)) return
        view.evaluateJavascript(
            "document.documentElement.dataset.researchTheme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light')"
        ) { theme ->
            if (view !== visible || isDestroyed) return@evaluateJavascript
            val flags = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS or
                WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS
            window.insetsController?.setSystemBarsAppearance(if (theme == "\"dark\"") 0 else flags, flags)
            root.setBackgroundColor(if (theme == "\"dark\"") 0xff142333.toInt() else 0xfff4f6fa.toInt())
        }
    }

    @Deprecated("Used on Android versions without OnBackInvokedDispatcher")
    override fun onBackPressed() = back()

    private fun back() {
        val view = visible
        if (view in failedViews || !site.contains(view.url)) {
            backFromPage(view)
            return
        }
        view.evaluateJavascript("Boolean(window.closeInvestmentMobileOverlay?.())") { closed ->
            if (!isDestroyed && view === visible && closed != "true") backFromPage(view)
        }
    }

    private fun backFromPage(view: WebView) {
        when {
            view === secondary -> closeSecondary()
            view.canGoBack() -> view.goBack()
            else -> moveTaskToBack(true)
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putString("lastPage", lastPage)
        super.onSaveInstanceState(outState)
    }

    override fun onPause() {
        super.onPause()
        CookieManager.getInstance().flush()
    }

    override fun onStop() {
        loginPanel.background()
        super.onStop()
    }

    override fun onResume() {
        super.onResume()
        if (::primary.isInitialized) updateBars(visible)
    }

    @Deprecated("Uses the system document picker")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        when (requestCode) {
            FILE_REQUEST -> {
                val callback = fileSelection
                fileSelection = null
                callback?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(resultCode, data))
            }
            SiteDownloads.SAVE_REQUEST -> downloads.save(data?.data?.takeIf { resultCode == RESULT_OK })
        }
    }

    override fun onDestroy() {
        loginPanel.reset()
        fileSelection?.onReceiveValue(null)
        secondary?.let { surfaces.removeView(it); it.destroy() }
        surfaces.removeView(primary)
        primary.destroy()
        super.onDestroy()
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + 0.5f).toInt()

    private fun notifyUser(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()

    private companion object {
        const val FILE_REQUEST = 41
        const val LAN_REQUEST = 42
        const val LAN_PERMISSION = "android.permission.ACCESS_LOCAL_NETWORK"
    }
}
