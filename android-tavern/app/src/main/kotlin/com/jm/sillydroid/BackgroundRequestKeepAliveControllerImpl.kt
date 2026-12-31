package com.jm.sillydroid

import android.content.Context
import android.net.wifi.WifiManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import com.jm.sillydroid.domain.runtime.BackgroundKeepAliveSnapshot
import com.jm.sillydroid.domain.runtime.BackgroundRequestKeepAliveController
import com.jm.sillydroid.domain.runtime.BackgroundRequestKeepAliveLeaseTracker
import com.jm.sillydroid.domain.settings.HostPreferencesRepository
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONObject

/**
 * 进程级后台请求保活控制器实现。
 *
 * 仅在开关开启且存在活跃请求租约时持有 PARTIAL_WAKE_LOCK 与 WifiLock；
 * 空闲、开关关闭、租约过期或服务销毁时立即释放，避免无意义的后台耗电。
 */
class BackgroundRequestKeepAliveControllerImpl(
    context: Context,
    private val hostPreferences: HostPreferencesRepository,
    private val diagnosticSink: (String) -> Unit = {}
) : BackgroundRequestKeepAliveController {
    private val appContext = context.applicationContext
    private val powerManager by lazy { appContext.getSystemService(PowerManager::class.java) }
    private val wifiManager by lazy { appContext.getSystemService(WifiManager::class.java) }
    private val mainHandler = Handler(Looper.getMainLooper())
    private val leaseTracker = BackgroundRequestKeepAliveLeaseTracker()
    private val lock = Any()

    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null
    private var lockHeld = false
    private var lastLockAcquireElapsedMs = 0L

    private val _state = MutableStateFlow(
        BackgroundKeepAliveSnapshot(
            enabled = hostPreferences.backgroundRequestKeepAliveEnabled,
            activeTaskCount = 0,
            lockHeld = false,
            ignoringBatteryOptimizations = readIgnoringBatteryOptimizations(),
            lastLabel = ""
        )
    )
    override val state: StateFlow<BackgroundKeepAliveSnapshot> = _state.asStateFlow()

    private val expiryCheckRunnable = Runnable {
        synchronized(lock) {
            val nowMs = SystemClock.elapsedRealtime()
            val removed = leaseTracker.pruneExpired(nowMs)
            if (removed > 0) {
                recordDiagnostic("event=lease_expired removed=$removed remaining=${leaseTracker.activeCount(nowMs)}")
            }
            reconcileLocked(nowMs = nowMs, renewIfNeeded = false)
        }
    }

    override fun isEnabled(): Boolean = hostPreferences.backgroundRequestKeepAliveEnabled

    override fun setEnabled(enabled: Boolean) {
        synchronized(lock) {
            hostPreferences.backgroundRequestKeepAliveEnabled = enabled
            val nowMs = SystemClock.elapsedRealtime()
            if (!enabled) {
                leaseTracker.clear()
                recordDiagnostic("event=disabled action=release_all")
            } else {
                recordDiagnostic("event=enabled")
            }
            reconcileLocked(nowMs = nowMs, renewIfNeeded = false)
        }
    }

    override fun hasActiveTasks(): Boolean {
        synchronized(lock) {
            return leaseTracker.activeCount(SystemClock.elapsedRealtime()) > 0
        }
    }

    override fun beginTask(taskId: String, label: String): Boolean {
        synchronized(lock) {
            val nowMs = SystemClock.elapsedRealtime()
            if (!hostPreferences.backgroundRequestKeepAliveEnabled) {
                reconcileLocked(nowMs = nowMs, renewIfNeeded = false)
                return false
            }
            val accepted = leaseTracker.begin(taskId = taskId, label = label, nowMs = nowMs)
            if (accepted) {
                reconcileLocked(nowMs = nowMs, renewIfNeeded = true)
            }
            return accepted
        }
    }

    override fun heartbeat(taskId: String): Boolean {
        synchronized(lock) {
            val nowMs = SystemClock.elapsedRealtime()
            if (!hostPreferences.backgroundRequestKeepAliveEnabled) {
                reconcileLocked(nowMs = nowMs, renewIfNeeded = false)
                return false
            }
            val renewed = leaseTracker.heartbeat(taskId = taskId, nowMs = nowMs)
            reconcileLocked(nowMs = nowMs, renewIfNeeded = renewed)
            return renewed
        }
    }

    override fun endTask(taskId: String): Boolean {
        synchronized(lock) {
            val nowMs = SystemClock.elapsedRealtime()
            val removed = leaseTracker.end(taskId = taskId, nowMs = nowMs)
            reconcileLocked(nowMs = nowMs, renewIfNeeded = false)
            return removed
        }
    }

    override fun releaseAll() {
        synchronized(lock) {
            val nowMs = SystemClock.elapsedRealtime()
            leaseTracker.clear()
            reconcileLocked(nowMs = nowMs, renewIfNeeded = false)
        }
    }

    override fun refreshBatteryOptimizationState(): Boolean {
        synchronized(lock) {
            val ignoring = readIgnoringBatteryOptimizations()
            val nowMs = SystemClock.elapsedRealtime()
            val activeCount = leaseTracker.activeCount(nowMs)
            _state.value = BackgroundKeepAliveSnapshot(
                enabled = hostPreferences.backgroundRequestKeepAliveEnabled,
                activeTaskCount = activeCount,
                lockHeld = lockHeld,
                ignoringBatteryOptimizations = ignoring,
                lastLabel = leaseTracker.currentLabel(nowMs)
            )
            return ignoring
        }
    }

    override fun isIgnoringBatteryOptimizations(): Boolean {
        return readIgnoringBatteryOptimizations()
    }

    override fun statusJson(): String {
        val ignoring = readIgnoringBatteryOptimizations()
        val snapshot = synchronized(lock) {
            val nowMs = SystemClock.elapsedRealtime()
            val activeCount = leaseTracker.activeCount(nowMs)
            BackgroundKeepAliveSnapshot(
                enabled = hostPreferences.backgroundRequestKeepAliveEnabled,
                activeTaskCount = activeCount,
                lockHeld = lockHeld,
                ignoringBatteryOptimizations = ignoring,
                lastLabel = leaseTracker.currentLabel(nowMs)
            ).also { _state.value = it }
        }
        return JSONObject()
            .put("enabled", snapshot.enabled)
            .put("activeTaskCount", snapshot.activeTaskCount)
            .put("lockHeld", snapshot.lockHeld)
            .put("ignoringBatteryOptimizations", snapshot.ignoringBatteryOptimizations)
            .put("lastLabel", snapshot.lastLabel)
            .toString()
    }

    private fun reconcileLocked(nowMs: Long, renewIfNeeded: Boolean) {
        val enabled = hostPreferences.backgroundRequestKeepAliveEnabled
        val activeCount = if (enabled) leaseTracker.activeCount(nowMs) else 0
        if (enabled && activeCount > 0) {
            val needsAcquire = !lockHeld ||
                (renewIfNeeded && nowMs - lastLockAcquireElapsedMs >= LOCK_RENEW_INTERVAL_MS)
            if (needsAcquire) {
                acquireLocksLocked(nowMs = nowMs, activeCount = activeCount)
            }
            scheduleNextExpiryCheckLocked(nowMs)
        } else {
            mainHandler.removeCallbacks(expiryCheckRunnable)
            if (lockHeld) {
                releaseLocksLocked()
            }
        }
        _state.value = BackgroundKeepAliveSnapshot(
            enabled = enabled,
            activeTaskCount = activeCount,
            lockHeld = lockHeld,
            ignoringBatteryOptimizations = readIgnoringBatteryOptimizations(),
            lastLabel = if (enabled) leaseTracker.currentLabel(nowMs) else ""
        )
    }

    private fun acquireLocksLocked(nowMs: Long, activeCount: Int) {
        val pm = powerManager
        val acquiredWakeLock = if (pm != null) {
            runCatching {
                val wl = wakeLock ?: pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, WAKE_LOCK_TAG).apply {
                    setReferenceCounted(false)
                }.also { wakeLock = it }
                wl.acquire(LOCK_TIMEOUT_MS)
                true
            }.onFailure { error ->
                recordDiagnostic("event=wakelock_acquire_failed error=${error.javaClass.simpleName}")
            }.getOrDefault(false)
        } else {
            false
        }

        val wm = wifiManager
        val acquiredWifiLock = if (wm != null) {
            runCatching {
                val mode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    WifiManager.WIFI_MODE_FULL_LOW_LATENCY
                } else {
                    @Suppress("DEPRECATION")
                    WifiManager.WIFI_MODE_FULL_HIGH_PERF
                }
                val lockInstance = wifiLock ?: wm.createWifiLock(mode, WIFI_LOCK_TAG).apply {
                    setReferenceCounted(false)
                }.also { wifiLock = it }
                if (!lockInstance.isHeld) {
                    lockInstance.acquire()
                }
                true
            }.onFailure { error ->
                recordDiagnostic("event=wifilock_acquire_failed error=${error.javaClass.simpleName}")
            }.getOrDefault(false)
        } else {
            false
        }

        val wasHeld = lockHeld
        lockHeld = acquiredWakeLock || acquiredWifiLock
        if (lockHeld) {
            lastLockAcquireElapsedMs = nowMs
        }
        if (!wasHeld && lockHeld) {
            recordDiagnostic(
                "event=lock_acquired activeCount=$activeCount wakeLock=$acquiredWakeLock wifiLock=$acquiredWifiLock timeoutMs=$LOCK_TIMEOUT_MS"
            )
        }
    }

    private fun releaseLocksLocked() {
        runCatching {
            wakeLock?.let { wl ->
                if (wl.isHeld) {
                    wl.release()
                }
            }
        }.onFailure { error ->
            recordDiagnostic("event=wakelock_release_failed error=${error.javaClass.simpleName}")
        }
        runCatching {
            wifiLock?.let { wl ->
                if (wl.isHeld) {
                    wl.release()
                }
            }
        }.onFailure { error ->
            recordDiagnostic("event=wifilock_release_failed error=${error.javaClass.simpleName}")
        }
        lockHeld = false
        lastLockAcquireElapsedMs = 0L
        recordDiagnostic("event=lock_released")
    }

    private fun scheduleNextExpiryCheckLocked(nowMs: Long) {
        mainHandler.removeCallbacks(expiryCheckRunnable)
        val earliestExpiryMs = leaseTracker.earliestExpiryMs(nowMs) ?: return
        val delayMs = (earliestExpiryMs - nowMs).coerceAtLeast(1_000L)
        mainHandler.postDelayed(expiryCheckRunnable, delayMs)
    }

    private fun readIgnoringBatteryOptimizations(): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M) {
            return true
        }
        val pm = powerManager ?: return false
        return runCatching { pm.isIgnoringBatteryOptimizations(appContext.packageName) }.getOrDefault(false)
    }

    private fun recordDiagnostic(body: String) {
        runCatching { diagnosticSink(body) }
    }

    companion object {
        private const val WAKE_LOCK_TAG = "SillyDroid:BackgroundRequestKeepAlive"
        private const val WIFI_LOCK_TAG = "SillyDroid:BackgroundRequestWifiLock"
        private const val LOCK_TIMEOUT_MS = 600_000L
        private const val LOCK_RENEW_INTERVAL_MS = 120_000L
    }
}
