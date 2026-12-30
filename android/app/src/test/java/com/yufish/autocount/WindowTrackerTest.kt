package com.yufish.autocount

import org.junit.Assert.*
import org.junit.Test

class WindowTrackerTest {
    @Test fun ignoresStaleAndAmbiguousWindows() {
        val tracker = WindowTracker()
        tracker.update("app", 1, ".PlayerActivity")
        assertEquals("app.PlayerActivity", tracker.component(WindowKey("app", 1)))
        assertNull(tracker.component(WindowKey("app", 2)))
        assertNull(tracker.component(WindowKey("other", 1)))
        tracker.update("app", 1, "android.widget.FrameLayout")
        assertNull(tracker.component(WindowKey("app", 1)))
    }

    @Test fun preservesBothInterstitialTypes() {
        for (suffix in listOf("4012001", "4012003")) {
            val tracker = WindowTracker()
            val name = "com.windmill.sdk.widget.InterstitialView_" + suffix
            tracker.update("app", 5, name)
            assertEquals(name, tracker.component(WindowKey("app", 5)))
        }
    }
}
