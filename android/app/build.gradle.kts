import java.util.Properties

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
    alias(libs.plugins.kotlin.serialization)
}

android {
    namespace = "app.notracktunes"
    compileSdk { version = release(37) { minorApiLevel = 2 } }

    defaultConfig {
        applicationId = "app.notracktunes"
        minSdk = 26
        targetSdk = 37
        versionCode = 14
        versionName = "0.2.12"
    }

    // Release signing: env vars (CI) or android/keystore.properties (local, gitignored). Never commit keys.
    val keyProps = Properties().apply {
        rootProject.file("keystore.properties").takeIf { it.isFile }?.inputStream()?.use { load(it) }
    }
    fun secret(env: String, prop: String): String? = System.getenv(env) ?: keyProps.getProperty(prop)
    val storePath = secret("NTT_KEYSTORE", "storeFile")
    signingConfigs {
        if (storePath != null) create("release") {
            storeFile = rootProject.file(storePath)
            storePassword = secret("NTT_KEYSTORE_PASSWORD", "storePassword")
            keyAlias = secret("NTT_KEY_ALIAS", "keyAlias")
            keyPassword = secret("NTT_KEY_PASSWORD", "keyPassword")
        }
    }

    // F-Droid / reproducibility: no Google-encrypted dependency blob in the APK.
    dependenciesInfo {
        includeInApk = false
        includeInBundle = false
    }

    buildTypes {
        release {
            signingConfigs.findByName("release")?.let { signingConfig = it }
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
        }
    }
    compileOptions {
        isCoreLibraryDesugaringEnabled = true   // NewPipeExtractor uses newer Java APIs than Android 8 has
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures { compose = true }
    packaging { resources { excludes += "/META-INF/{AL2.0,LGPL2.1}" } }
}

dependencies {
    implementation(platform(libs.compose.bom))
    implementation(libs.compose.ui)
    implementation(libs.compose.material3)
    implementation(libs.compose.icons)
    implementation(libs.compose.tooling.preview)
    implementation(libs.activity.compose)
    implementation(libs.lifecycle.viewmodel.compose)
    implementation(libs.lifecycle.runtime.compose)
    implementation(libs.navigation.compose)
    implementation(libs.media3.exoplayer)
    implementation(libs.media3.session)
    implementation(libs.media3.okhttp)
    implementation(libs.okhttp)
    implementation(libs.serialization.json)
    implementation(libs.coroutines.android)
    implementation(libs.datastore)
    implementation(libs.work)
    implementation(libs.zxing)  // QR pairing (Apache-2.0, no Google services)
    implementation(libs.newpipe.extractor)  // downloads without a server (GPL-3.0, no Google services)
    coreLibraryDesugaring(libs.desugar)
    testImplementation(libs.junit)
}
