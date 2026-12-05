# 三家定位 SDK 的混淆规则。
#
# 它们的类名会被反射按名字找（见 LocationProviderFactory），
# 所以实现类不能被混淆掉。
-keep class com.thirdchair.location.providers.** { *; }
