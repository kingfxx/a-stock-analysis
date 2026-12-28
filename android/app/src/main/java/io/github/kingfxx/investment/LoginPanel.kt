package io.github.kingfxx.investment

import android.app.Activity
import android.app.AlertDialog
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.net.Uri
import android.os.Build
import android.os.CancellationSignal
import android.text.InputFilter
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.webkit.WebMessage
import android.webkit.WebMessagePort
import android.webkit.WebView
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Toast
import org.json.JSONObject
import java.util.UUID

/** Native controls only. No JavaScript interface and no automatic form submission. */
internal class LoginPanel(
    private val host: Activity,
    private val site: SiteOrigin,
    private val current: () -> WebView?
) : LinearLayout(host) {
    private val login = site.home + "nas/login"
    private val account = site.home + "nas/account"
    private val vault = LoginVault(host, login)
    private val script by lazy { host.assets.open("login-fill.js").bufferedReader().use { it.readText() } }
    private var dialog: AlertDialog? = null
    private var pending: CancellationSignal? = null
    private var channel: WebMessagePort? = null
    private var buffer: ByteArray? = null
    private var generation = 0
    private var expired = false

    init {
        gravity = Gravity.CENTER
        visibility = GONE
        filterTouchesWhenObscured = true
    }

    private fun action(label: String, run: () -> Unit) {
        addView(Button(host).apply {
            text = label
            isAllCaps = false
            setOnClickListener { run() }
        })
    }

    private fun notice(text: String) = Toast.makeText(host, text, Toast.LENGTH_LONG).show()

    fun cancel() {
        generation++
        buffer?.fill(0)
        buffer = null
        pending?.cancel()
        pending = null
        runCatching { channel?.close() }
        channel = null
        dialog?.dismiss()
        dialog = null
    }

    fun reset() {
        cancel()
        expired = false
        visibility = GONE
        removeAllViews()
    }

    fun background() {
        cancel()
        val view = current() ?: return
        if (view.url == login) {
            view.evaluateJavascript(
                "if(location.href === ${JSONObject.quote(login)}) document.querySelector('input#password[type=password]')?.dispatchEvent(new Event('investment-clear-fill'))",
                null
            )
        }
    }

    fun sessionExpired() {
        val view = current() ?: return
        if (expired || !site.contains(view.url) || view.url == login) return
        reset()
        expired = true
        action("会话已失效 · 重新登录") {
            dialog = AlertDialog.Builder(host).setTitle("重新登录")
                .setMessage("离开当前页面前，请先保留未保存的内容。")
                .setNegativeButton("返回页面", null)
                .setPositiveButton("去登录") { _, _ ->
                    if (current() === view && expired) view.loadUrl(login)
                }.show()
        }
        visibility = VISIBLE
    }

    fun showForPage() {
        val view = current() ?: return
        if (view.url != login && view.url != account) return
        if (visibility == VISIBLE && !expired) return
        reset()
        if (view.url == login) {
            action(if (vault.saved) "指纹填充" else "启用指纹填充") {
                if (current() !== view || view.url != login || pending != null || channel != null) return@action
                if (vault.saved) authenticate(view, null) else enroll(view)
            }
        }
        if (vault.saved) action("清除本机密码") {
            if (pending != null || channel != null) return@action
            dialog = AlertDialog.Builder(host).setTitle("清除本机密码？")
                .setMessage("仅删除此应用保存的密码和密钥，NAS 密码及当前会话保持不变。")
                .setNegativeButton("取消", null)
                .setPositiveButton("清除") { _, _ ->
                    runCatching { vault.forget() }.onSuccess {
                        reset()
                        if (view.url == login) view.loadUrl(login) else showForPage()
                        notice("已清除本机密码")
                    }.onFailure { notice("清除失败，请稍后重试") }
                }.show()
        }
        if (childCount > 0) visibility = VISIBLE
    }

    private fun enroll(view: WebView) {
        val field = EditText(host).apply {
            hint = "NAS 管理员密码"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            filters = arrayOf(InputFilter.LengthFilter(512))
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
            isSaveEnabled = false
        }
        val prompt = AlertDialog.Builder(host).setTitle("启用指纹填充")
            .setMessage("密码仅加密保存在本机。设备上已录入的强生物识别均可能解锁。验证后填入登录页，请自行点击登录。")
            .setView(field).setNegativeButton("取消", null)
            .setPositiveButton("验证并保存", null).create()
        dialog = prompt
        prompt.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        prompt.setOnDismissListener { field.text.clear() }
        prompt.show()
        prompt.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
            if (field.text.isEmpty()) field.error = "请输入密码"
            else if (pending == null && current() === view && view.url == login) authenticate(view, field)
        }
    }

    private fun authenticate(view: WebView, field: EditText?) {
        val epoch = generation
        val signal = CancellationSignal()
        pending = signal
        val callback = object : BiometricPrompt.AuthenticationCallback() {
            override fun onAuthenticationError(code: Int, message: CharSequence) {
                if (pending !== signal) return
                cancel()
                if (code != BiometricPrompt.BIOMETRIC_ERROR_CANCELED &&
                    code != BiometricPrompt.BIOMETRIC_ERROR_USER_CANCELED) notice("无法验证，可手动登录")
            }

            override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                if (pending !== signal || epoch != generation) return
                pending = null
                if (current() !== view || view.url != login || host.isFinishing) return cancel()
                try {
                    val cipher = requireNotNull(result.cryptoObject?.cipher)
                    val bytes = field?.text?.toString()?.toByteArray() ?: vault.open(cipher)
                    try {
                        require(bytes.isNotEmpty())
                        val record = if (field != null) vault.seal(cipher, bytes) else null
                        dialog?.dismiss()
                        fill(view, bytes.copyOf(), record)
                    } finally {
                        bytes.fill(0)
                    }
                } catch (_: Exception) {
                    unavailable()
                }
            }
        }
        try {
            val builder = BiometricPrompt.Builder(host)
                .setTitle(if (field == null) "验证后填入 NAS 密码" else "验证并加密保存密码")
                .setNegativeButton("取消", host.mainExecutor) { _, _ -> if (pending === signal) cancel() }
            if (Build.VERSION.SDK_INT >= 30) {
                builder.setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
            }
            val operation = BiometricPrompt.CryptoObject(vault.prepare(field != null))
            builder.build().authenticate(operation, signal, host.mainExecutor, callback)
        } catch (_: Exception) {
            unavailable()
        }
    }

    private fun unavailable() {
        cancel()
        notice(if (vault.saved) "无法解锁，请手动登录或清除本机密码后重新启用"
               else "请确认已录入可用指纹，仍可手动登录")
    }

    private fun fill(view: WebView, bytes: ByteArray, record: String?) {
        buffer = bytes
        val epoch = generation
        val ticket = UUID.randomUUID().toString()
        fun active() = generation == epoch && current() === view && view.url == login && !host.isFinishing
        fun failed() {
            if (generation != epoch) return
            cancel()
            notice("无法确认登录表单，请手动登录")
        }
        postDelayed({ failed() }, 5000)
        // No password in script source, global window messages or a URL.
        view.evaluateJavascript("$script(${JSONObject.quote(login)}, '$ticket')") { ready ->
            if (!active() || ready != "true") return@evaluateJavascript failed()
            try {
                val ports = view.createWebMessageChannel()
                channel = ports[0]
                ports[0].setWebMessageCallback(object : WebMessagePort.WebMessageCallback() {
                    override fun onMessage(port: WebMessagePort, message: WebMessage) {
                        if (!active() || channel == null) return failed()
                        try {
                            when {
                                message.data == "ready" && buffer != null -> {
                                    port.postMessage(WebMessage(String(bytes, Charsets.UTF_8)))
                                    bytes.fill(0)
                                    buffer = null
                                }
                                message.data == "filled" && buffer == null -> {
                                    if (record != null) vault.store(record)
                                    reset()
                                    showForPage()
                                    notice("已填入密码，请点击登录")
                                }
                                else -> failed()
                            }
                        } catch (_: Exception) { failed() }
                    }
                })
                view.postWebMessage(WebMessage(ticket, arrayOf(ports[1])), Uri.parse(site.home.trimEnd('/')))
            } catch (_: Exception) { failed() }
        }
    }
}
