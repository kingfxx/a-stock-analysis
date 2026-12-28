# 投资研究 Android 客户端

应用使用 Android 系统 WebView。首次打开或 NAS 会话过期时，使用 NAS 原有登录页。网站功能和手机布局由服务器网页提供。更新 APK 只涉及原生壳、预置地址和 Android 平台适配。

## Windows 构建

安装到 `D:\Program Files\Android`。项目通过构建脚本设置当前 PowerShell 进程的工具路径。

| 工具 | 版本或路径 |
|---|---|
| JDK | Microsoft OpenJDK 17，目录 `jdk-17` |
| SDK | `sdk`，安装 `platforms;android-37.0`、`build-tools;36.0.0`、`platform-tools` |
| Android Gradle Plugin | 9.2.0，使用内置 Kotlin |
| Gradle | Wrapper 固定 9.4.1 并校验分发包 SHA-256，缓存目录 `gradle-cache` |

从 Google 下载命令行工具并放入 `sdk\cmdline-tools\latest`。取得 SDK 许可后运行以下命令。现有电脑已配置工具链。

```powershell
$env:JAVA_HOME = 'D:\Program Files\Android\jdk-17'
$env:ANDROID_HOME = 'D:\Program Files\Android\sdk'
$env:ANDROID_USER_HOME = 'D:\Program Files\Android\sdk-user'
& "$env:ANDROID_HOME\cmdline-tools\latest\bin\sdkmanager.bat" --licenses
& "$env:ANDROID_HOME\cmdline-tools\latest\bin\sdkmanager.bat" 'platforms;android-37.0' 'build-tools;36.0.0' 'platform-tools'
```

[Android SDK 下载](https://developer.android.com/studio#command-tools) · [AGP 9.2 兼容性](https://developer.android.com/build/releases/agp-9-2-0-release-notes)

将 `private.properties.example` 复制为 `private.properties`。填写以 `/` 结尾的 NAS HTTPS 根地址，以及签名密钥库路径、别名和密码。路径可使用正斜杠。首次发行的本机材料在 `android/private.properties` 和 `data/android-private/investment-signing.p12`。安全备份这两份文件。安装包内的服务器地址可被读取，安装包仅作私下分发。

从项目根目录构建并验证签名，脚本将成品保存到 `data\android-private\releases`，并输出 SHA-256。

```powershell
& .\android\Build-Release.ps1
```

## 安装与升级

在手机打开 APK 并按系统提示确认安装。也可连接已经授权 USB 调试的手机，先检查 ADB 是否识别设备，再安装。

```powershell
$investmentAdb = 'D:\Program Files\Android\sdk\platform-tools\adb.exe'
& $investmentAdb devices -l
& $investmentAdb install -r '.\data\android-private\releases\investment-research-1.0.5-6.apk'
```

覆盖升级时保持包名 `io.github.kingfxx.investment` 和原签名密钥，在 `app/build.gradle.kts` 中递增 `versionCode`，同步调整 `versionName`，再构建与安装。保留上一版 APK 和证书指纹用于比对。更换签名会导致 Android 拒绝覆盖安装。

默认收起底栏，点右下角「导航」展开，在「方向」中选择跟随系统、竖屏或横屏，默认跟随系统并记住选择。顶部仅保留当前页筛选入口，横屏点「筛选」展开。研究视图和笔记快捷动作位于「导航 → 更多」。图表锁定坐标轴，点按查看提示，财务分析可点按科目柱形打开历史趋势。报表仍可横滑。点图表旁的区间或说明按钮展开更多选项。1.0.3 将个股叠加股价和显示笔记放入「估值口径、区间与叠加」，股东与融资数据说明放在各自表下的「说明」中。

1.0.4 在个股页点「搜股 / 切换」，直接浏览分组或点输入框按代码、名称、拼音首字母筛选。点「查其他股票」可用原来的名称或代码查询，已输入内容会带入。横屏分组在左、列表在右，竖屏分组可横滑。缓存时间及手动刷新位于「数据与刷新」，手机隐藏全量刷新。

构建时从项目 web/shared 打包 mobile.js 和 mobile.css，供尚无手机入口的旧版同源研究页使用。服务器有手机入口时优先由网页提供适配。手机浏览器需要 NAS 发布网页资源后才能使用。网页某次访问需要临时使用原布局时，可加入 `mobile=0` 查询参数。

## 指纹填充（1.0.5）

NAS 会话默认闲置 30 分钟或登录满 12 小时失效，服务重启也会清空内存会话。已打开的页面收到同源 API 的 401 后，先保留未保存的内容，再点顶栏「会话已失效 · 重新登录」。应用不主动保活，不自动重试业务请求。

1. 在主窗口登录页点「启用指纹填充」，在原生弹窗输入当前 NAS 管理员密码，点「验证并保存」并完成系统生物识别。首次保存以成功填入为准，此时服务器还未验证密码。
2. 以后在登录页点「指纹填充」，每次都需通过系统强生物识别。密码自动填入后点网页「登录」。设备支持的其他强生物识别也可能获准。只在信任所有已录入生物特征的个人设备上启用。
3. 密码输入有误、NAS 改密或更换指纹后，点登录页或「导航 → 更多 → NAS 会话」中的「清除本机密码」，再重新启用。清除本机密码与注销会话相互独立。仍可直接手动登录。

仅在应用私有存储保存 AES-GCM 密文与随机 IV，密钥由 Android Keystore 管理，绑定构建时的登录地址。填充使用主 WebView 的一次性消息端口，严格匹配登录页和原表单。应用退到后台或离开文档时清空未经用户修改的自动填充值。卸载或清除应用数据后需重新设置。

## 真机验收

在小米设备验证首次启用、取消验证、指纹成功后点登录、再次启动、切后台清空、会话过期提示、手动登录与清除。不要为测试而更改日常设备的锁屏或指纹设置。可用 `python tests/android_mobile_browser.py --login-fill` 单独验证隔离页面的消息交接及拒绝路径，此项不涉及系统指纹传感器。

检查安装及覆盖升级、首次登录、会话恢复与注销、Wi-Fi 和 5G、断网与恢复、横竖屏、系统返回手势、挖孔、状态栏、手势区、软键盘、浅深色、研报新窗口、文件选择和导出。保留原 NAS 权限，写入类操作应在隔离环境验证。
