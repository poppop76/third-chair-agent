package com.thirdchair.notify

/**
 * 待确认卡片的形状（与契约 `tc-api-v1` 的 `Card` 对应）。
 *
 * 为什么自己定义一份，而不用契约生成：
 *     Kotlin 侧不能依赖 JSON Schema 生成（这个仓库的契约是手写的），
 *     而且这里只需要几个字段，写死反而容易出错。
 */
data class CardPayload(
    val id: String,
    val type: String,
    val title: String,
    val summary: String,
    val actions: List<CardActionPayload> = emptyList(),
)

data class CardActionPayload(
    val id: String,
    val label: String,
    val primary: Boolean = false,
    val executes: Boolean = false,
)
