package com.jm.sillydroid

import com.jm.sillydroid.domain.runtime.BackgroundRequestKeepAliveLeaseTracker
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class BackgroundRequestKeepAliveLeaseTrackerTest {

    @Test
    fun `begin and end track concurrent tasks cleanly`() {
        val tracker = BackgroundRequestKeepAliveLeaseTracker(leaseTtlMs = 10_000L)

        assertTrue(tracker.begin("req-1", "/api/backends/chat-completions/generate", nowMs = 1_000L))
        assertTrue(tracker.begin("req-2", "/api/generate", nowMs = 2_000L))
        assertEquals(2, tracker.activeCount(nowMs = 2_500L))
        assertEquals("/api/generate", tracker.currentLabel(nowMs = 2_500L))

        assertTrue(tracker.end("req-1", nowMs = 3_000L))
        assertEquals(1, tracker.activeCount(nowMs = 3_000L))
        assertFalse(tracker.end("req-1", nowMs = 3_100L))

        assertTrue(tracker.end("req-2", nowMs = 4_000L))
        assertEquals(0, tracker.activeCount(nowMs = 4_000L))
        assertEquals("", tracker.currentLabel(nowMs = 4_000L))
    }

    @Test
    fun `heartbeat renews active leases and prevents expiry`() {
        val tracker = BackgroundRequestKeepAliveLeaseTracker(leaseTtlMs = 10_000L)

        tracker.begin("req-1", "stream", nowMs = 0L)
        assertTrue(tracker.heartbeat("", nowMs = 8_000L))
        assertEquals(1, tracker.activeCount(nowMs = 15_000L))
        assertEquals(0, tracker.activeCount(nowMs = 18_000L))
    }

    @Test
    fun `expired leases are pruned automatically`() {
        val tracker = BackgroundRequestKeepAliveLeaseTracker(leaseTtlMs = 5_000L)

        tracker.begin("req-1", "first", nowMs = 0L)
        tracker.begin("req-2", "second", nowMs = 3_000L)

        assertEquals(1, tracker.pruneExpired(nowMs = 5_000L))
        assertEquals(1, tracker.activeCount(nowMs = 5_000L))
        assertEquals(8_000L, tracker.earliestExpiryMs(nowMs = 5_000L))
        assertEquals(1, tracker.pruneExpired(nowMs = 8_500L))
        assertEquals(0, tracker.activeCount(nowMs = 8_500L))
    }

    @Test
    fun `blank task id is rejected`() {
        val tracker = BackgroundRequestKeepAliveLeaseTracker(leaseTtlMs = 5_000L)

        assertFalse(tracker.begin("   ", "invalid", nowMs = 0L))
        assertEquals(0, tracker.activeCount(nowMs = 0L))
    }

    @Test
    fun `clear removes all active leases immediately`() {
        val tracker = BackgroundRequestKeepAliveLeaseTracker(leaseTtlMs = 10_000L)

        tracker.begin("req-1", "one", nowMs = 0L)
        tracker.begin("req-2", "two", nowMs = 100L)
        tracker.clear()

        assertEquals(0, tracker.activeCount(nowMs = 200L))
        assertEquals("", tracker.currentLabel(nowMs = 200L))
    }
}
