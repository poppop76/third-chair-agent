# 保留反射调用的类
# 三家 SDK 都有反射入口（隐私合规初始化、包名校验），
# 混淆掉会导致运行期 ClassNotFoundException，而崩溃现场很难定位。
-keep class com.amap.** { *; }
-keep class com.baidu.lbs.** { *; }
-keep class com.tencent.lbs.** { *; }
-keep class com.thirdchair.location.** { *; }
