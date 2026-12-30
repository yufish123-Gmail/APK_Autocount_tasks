package com.yufish.autocount

internal data class WindowKey(val pkg: String, val id: Int)

internal class WindowTracker {
    @Volatile private var last: Pair<WindowKey, String>? = null

    fun update(pkg: String?, id: Int, name: String?) {
        last = if (pkg != null && id >= 0 && name != null &&
            (name.endsWith("Activity") || name.endsWith("PageUI") ||
                name == "com.windmill.sdk.widget.InterstitialView_4012001" ||
                name == "com.windmill.sdk.widget.InterstitialView_4012003")
        ) WindowKey(pkg, id) to (if (name.startsWith(".")) pkg + name else name) else null
    }

    fun component(key: WindowKey?) = last?.takeIf { it.first == key }?.second
}
