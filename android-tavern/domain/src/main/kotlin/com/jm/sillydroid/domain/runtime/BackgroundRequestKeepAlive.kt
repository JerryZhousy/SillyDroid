package com.jm.sillydroid.domain.runtime

import kotlinx.coroutines.flow.StateFlow

/**
 * 后台请求保活的当前运行态快照，不含任何请求 URL、正文或用户数据。
 */
data class BackgroundKeepAliveSnapshot(
    val enabled: Boolean = true,
    val activeTaskCount: Int = 0,
    val lockHeld: Boolean = false,
    val ignoringBatteryOptimizations: Boolean = false,
    val lastLabel: String = ""
)

/**
 * 后台请求保活租约追踪器（纯 JVM，无 Android 依赖）。
 *
 * 每个活跃生成/流式请求通过 taskId 登记独立租约；超时未续期或主动结束后自动回收，
 * 避免页面崩溃、刷新或异常中止导致 WakeLock/WifiLock 永久泄漏。
 */
class BackgroundRequestKeepAliveLeaseTracker(
    private val leaseTtlMs: Long = DEFAULT_LEASE_TTL_MS,
    private val maxActiveTasks: Int = DEFAULT_MAX_ACTIVE_TASKS
) {
    private data class Lease(
        val label: String,
        val expiresAtMs: Long
    )

    private val leases = LinkedHashMap<String, Lease>()
    private var lastLabel: String = ""

    @Synchronized
    fun begin(taskId: String, label: String, nowMs: Long): Boolean {
        pruneExpiredLocked(nowMs)
        val normalizedId = taskId.trim()
        if (normalizedId.isEmpty()) {
            return false
        }
        val normalizedLabel = normalizeLabel(label)
        if (!leases.containsKey(normalizedId) && leases.size >= maxActiveTasks) {
            val oldestKey = leases.entries.firstOrNull()?.key
            if (oldestKey != null) {
                leases.remove(oldestKey)
            }
        }
        leases[normalizedId] = Lease(
            label = normalizedLabel,
            expiresAtMs = nowMs + leaseTtlMs
        )
        lastLabel = normalizedLabel
        return true
    }

    @Synchronized
    fun heartbeat(taskId: String, nowMs: Long): Boolean {
        pruneExpiredLocked(nowMs)
        if (leases.isEmpty()) {
            return false
        }
        val normalizedId = taskId.trim()
        val nextExpiry = nowMs + leaseTtlMs
        if (normalizedId.isEmpty()) {
            val keys = leases.keys.toList()
            for (key in keys) {
                val existing = leases[key] ?: continue
                leases[key] = existing.copy(expiresAtMs = nextExpiry)
            }
            return true
        }
        val existing = leases[normalizedId] ?: return false
        leases[normalizedId] = existing.copy(expiresAtMs = nextExpiry)
        return true
    }

    @Synchronized
    fun end(taskId: String, nowMs: Long): Boolean {
        pruneExpiredLocked(nowMs)
        val normalizedId = taskId.trim()
        if (normalizedId.isEmpty()) {
            return false
        }
        val removed = leases.remove(normalizedId) != null
        if (leases.isEmpty()) {
            lastLabel = ""
        }
        return removed
    }

    @Synchronized
    fun clear() {
        leases.clear()
        lastLabel = ""
    }

    /**
     * 清理过期租约，并返回被清理的租约数量。
     */
    @Synchronized
    fun pruneExpired(nowMs: Long): Int {
        return pruneExpiredLocked(nowMs)
    }

    @Synchronized
    fun activeCount(nowMs: Long): Int {
        pruneExpiredLocked(nowMs)
        return leases.size
    }

    @Synchronized
    fun earliestExpiryMs(nowMs: Long): Long? {
        pruneExpiredLocked(nowMs)
        return leases.values.minOfOrNull { it.expiresAtMs }
    }

    @Synchronized
    fun currentLabel(nowMs: Long): String {
        pruneExpiredLocked(nowMs)
        return if (leases.isEmpty()) "" else lastLabel
    }

    private fun pruneExpiredLocked(nowMs: Long): Int {
        var removedCount = 0
        val iterator = leases.entries.iterator()
        while (iterator.hasNext()) {
            val entry = iterator.next()
            if (entry.value.expiresAtMs <= nowMs) {
                iterator.remove()
                removedCount += 1
            }
        }
        if (leases.isEmpty()) {
            lastLabel = ""
        }
        return removedCount
    }

    private fun normalizeLabel(raw: String): String {
        val compact = raw
            .replace("\r", " ")
            .replace("\n", " ")
            .trim()
            .take(MAX_LABEL_LENGTH)
        return compact.ifBlank { DEFAULT_TASK_LABEL }
    }

    companion object {
        const val DEFAULT_LEASE_TTL_MS = 180_000L
        const val DEFAULT_MAX_ACTIVE_TASKS = 32
        const val MAX_LABEL_LENGTH = 64
        const val DEFAULT_TASK_LABEL = "LLM request"
    }
}

/**
 * 进程级后台请求保活控制器契约。
 *
 * 允许：登记/续期/结束请求租约、按需持有电源与 Wi-Fi 锁、输出无内容状态快照。
 * 不允许：持有 Activity 引用或记录任何请求正文/提示词/API 密钥。
 */
interface BackgroundRequestKeepAliveController {
    val state: StateFlow<BackgroundKeepAliveSnapshot>

    fun isEnabled(): Boolean
    fun setEnabled(enabled: Boolean)
    fun hasActiveTasks(): Boolean
    fun beginTask(taskId: String, label: String = ""): Boolean
    fun heartbeat(taskId: String = ""): Boolean
    fun endTask(taskId: String): Boolean
    fun releaseAll()
    fun refreshBatteryOptimizationState(): Boolean
    fun isIgnoringBatteryOptimizations(): Boolean
    fun statusJson(): String
}
