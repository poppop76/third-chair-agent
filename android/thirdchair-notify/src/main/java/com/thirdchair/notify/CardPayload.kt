package com.thirdchair.notify

/**
 * \u5f85\u786e\u8ba4\u5361\u7247\u7684\u5f62\u72b6\uff08\u4e0e\u5951\u7ea6 `tc-api-v1` \u7684 `Card` \u5bf9\u5e94\uff09\u3002
 *
 * \u4e3a\u4ec0\u4e48\u81ea\u5df1\u5b9a\u4e49\u4e00\u4efd\uff0c\u800c\u4e0d\u7528\u5951\u7ea6\u751f\u6210\uff1a
 *     Kotlin \u4fa7\u4e0d\u80fd\u4f9d\u8d56 JSON Schema \u751f\u6210\uff08\u8fd9\u4e2a\u4ed3\u5e93\u7684\u5951\u7ea6\u662f\u624b\u5199\u7684\uff09\uff0c
 *     \u800c\u4e14\u8fd9\u91cc\u53ea\u9700\u8981\u51e0\u4e2a\u5b57\u6bb5\uff0c\u5199\u6b7b\u53cd\u800c\u5bb9\u6613\u51fa\u9519\u3002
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
