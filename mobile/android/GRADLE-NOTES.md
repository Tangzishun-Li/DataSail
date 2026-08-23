# DataSail Android Gradle 配置备忘（A1）

## 环境变量铁律（构建前必须 export，防 C 盘写入）

```bash
export ANDROID_HOME=/d/Android/Sdk
export GRADLE_USER_HOME=/d/gradle-home
export JAVA_HOME="/c/Users/11596/scoop/apps/temurin17-jdk/current"
export PATH="$ANDROID_HOME/platform-tools:$JAVA_HOME/bin:$PATH"
npm config set cache "D:\\npm-cache" --global   # 一次性，已执行
```

- C 盘仅剩 <500MB：任何缓存/SDK/临时文件落 C = 事故。
- 构建入口：`cd mobile/android && ./gradlew.bat assembleDebug`

## 阿里云 maven 镜像加速（settings.gradle 注入说明）

本机网络直连 google()/mavenCentral() 慢或不稳时，在 `android/settings.gradle`
的 `pluginManagement` 与根 `build.gradle` 的 `repositories` 前插入：

```groovy
maven { url 'https://maven.aliyun.com/repository/google' }
maven { url 'https://maven.aliyun.com/repository/central' }
maven { url 'https://maven.aliyun.com/repository/gradle-plugin' }
```

> 当前模板依赖解析走 GRADLE_USER_HOME 缓存优先 + npm registry 已指
> npmmirror；首次 assembleDebug 若卡在下载 gradle-9.4.1 发行包或 maven
> 组件，按上例注入镜像后重跑。腾讯镜像 mirror.cloud.tencent.com 同理可替换。

## 版本锁定事实

| 项 | 值 |
|---|---|
| react-native | 0.87.0 |
| react | 19.2.3 |
| typescript | ^6.0.3 |
| @react-native-community/cli | 20.2.0 |
| AGP / Kotlin / NDK | 模板托管（AGP 9 系 / Kotlin 2.2.0 / NDK 27.1） |
| Gradle wrapper | 9.4.1 |
| compileSdk / targetSdk | 37 / 36（模板默认 ≥34 达标） |
| minSdkVersion | **26**（冻结） |
| applicationId | com.datasail.app |
