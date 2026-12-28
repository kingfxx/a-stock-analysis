import java.net.URI
import java.util.Properties

plugins {
    id("com.android.application") version "9.2.0"
}

val privateConfig = Properties().apply {
    val config = rootProject.file("private.properties")
    if (config.isFile) config.reader(Charsets.UTF_8).use { load(it) }
}
val siteValue = privateConfig.getProperty("siteUrl", "https://investment.invalid/")
val site = runCatching { URI(siteValue) }.getOrNull()
require(site?.scheme == "https" && site.host != null && site.userInfo == null &&
    (site.port == -1 || site.port in 1..65535) &&
    site.rawPath == "/" && site.rawQuery == null && site.rawFragment == null) {
    "siteUrl must be an HTTPS origin ending in /"
}

val signingPath = privateConfig.getProperty("storeFile")
val signingPassword = privateConfig.getProperty("storePassword")
val signingAlias = privateConfig.getProperty("keyAlias", "investment")
val signingReady = signingPath != null && signingPassword != null && rootProject.file(signingPath).isFile

android {
    namespace = "io.github.kingfxx.investment"
    compileSdk = 37
    buildToolsVersion = "36.0.0"

    defaultConfig {
        applicationId = "io.github.kingfxx.investment"
        minSdk = 29
        targetSdk = 37
        versionCode = 5
        versionName = "1.0.4"
        buildConfigField("String", "SITE_URL", "\"$siteValue\"")
    }
    buildFeatures { buildConfig = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    signingConfigs {
        if (signingReady) create("privateRelease") {
            storeFile = rootProject.file(signingPath!!)
            storeType = "PKCS12"
            storePassword = signingPassword
            keyAlias = signingAlias
            keyPassword = signingPassword
        }
    }
    buildTypes {
        debug { applicationIdSuffix = ".debug" }
        release { signingConfig = signingConfigs.findByName("privateRelease") }
    }
}

val verifyReleaseConfiguration by tasks.registering {
    doLast {
        check(privateConfig.containsKey("siteUrl") && site?.host != "investment.invalid" && signingReady) {
            "Release requires a real siteUrl and an existing private signing key in private.properties"
        }
    }
}
val mobileAssets by tasks.registering(Sync::class) {
    from(rootProject.file("../web/shared")) { include("mobile.js", "mobile.css") }
    into(layout.buildDirectory.dir("generated/mobileAssets"))
}
android.sourceSets["main"].assets.directories.add(layout.buildDirectory.dir("generated/mobileAssets").get().asFile.absolutePath)
tasks.named("preBuild") { dependsOn(mobileAssets) }
tasks.matching { it.name == "preReleaseBuild" }.configureEach {
    dependsOn(verifyReleaseConfiguration)
}
