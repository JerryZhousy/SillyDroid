package com.jm.sillydroid.core.ui.system

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings

/**
 * 厂商后台保活 / 耗电管理设置页跳转器。
 *
 * 按当前设备品牌优先尝试厂商专属后台管理页面，全部不可用或受权限限制时
 * 自动回退到系统「应用详情」页，最后再回退到通用电池优化列表。
 */
object OemBackgroundSettingsNavigator {
    data class LaunchTarget(
        val label: String,
        val intent: Intent
    )

    fun buildCandidateTargets(
        context: Context,
        manufacturer: String = Build.MANUFACTURER.orEmpty()
    ): List<LaunchTarget> {
        val packageName = context.packageName
        val appLabel = runCatching {
            context.applicationInfo.loadLabel(context.packageManager).toString()
        }.getOrDefault(packageName)
        val normalized = manufacturer.trim().lowercase()
        val candidates = mutableListOf<LaunchTarget>()

        when {
            normalized.contains("oneplus") ||
                normalized.contains("oppo") ||
                normalized.contains("realme") -> {
                candidates += componentTarget(
                    label = "oplus_power_usage",
                    packageName = "com.oplus.battery",
                    className = "com.oplus.powermanager.fuelgaue.PowerUsageModelActivity"
                )
                candidates += componentTarget(
                    label = "oplus_power_control",
                    packageName = "com.oplus.battery",
                    className = "com.oplus.powermanager.fuelgaue.PowerControlActivity"
                )
                candidates += componentTarget(
                    label = "oplus_power_consumption",
                    packageName = "com.oplus.battery",
                    className = "com.oplus.powermanager.fuelgaue.PowerConsumptionActivity"
                )
                candidates += componentTarget(
                    label = "coloros_power_usage",
                    packageName = "com.coloros.oppoguardelf",
                    className = "com.coloros.powermanager.fuelgaue.PowerUsageModelActivity"
                )
                candidates += componentTarget(
                    label = "coloros_startup",
                    packageName = "com.coloros.safecenter",
                    className = "com.coloros.safecenter.permission.startup.StartupAppListActivity"
                )
                candidates += componentTarget(
                    label = "oplus_startup",
                    packageName = "com.oplus.safecenter",
                    className = "com.oplus.safecenter.permission.startup.StartupAppListActivity"
                )
            }
            normalized.contains("xiaomi") ||
                normalized.contains("redmi") ||
                normalized.contains("poco") -> {
                candidates += LaunchTarget(
                    label = "miui_battery_policy",
                    intent = Intent().apply {
                        component = ComponentName(
                            "com.miui.powerkeeper",
                            "com.miui.powerkeeper.ui.HiddenAppsConfigActivity"
                        )
                        putExtra("package_name", packageName)
                        putExtra("package_label", appLabel)
                    }
                )
                candidates += componentTarget(
                    label = "miui_autostart",
                    packageName = "com.miui.securitycenter",
                    className = "com.miui.permcenter.autostart.AutoStartManagementActivity"
                )
            }
            normalized.contains("huawei") || normalized.contains("honor") -> {
                candidates += componentTarget(
                    label = "honor_startup",
                    packageName = "com.hihonor.systemmanager",
                    className = "com.hihonor.systemmanager.startupmgr.ui.StartupNormalAppListActivity"
                )
                candidates += componentTarget(
                    label = "huawei_startup",
                    packageName = "com.huawei.systemmanager",
                    className = "com.huawei.systemmanager.startupmgr.ui.StartupNormalAppListActivity"
                )
                candidates += componentTarget(
                    label = "huawei_app_control",
                    packageName = "com.huawei.systemmanager",
                    className = "com.huawei.systemmanager.appcontrol.activity.StartupAppControlActivity"
                )
                candidates += componentTarget(
                    label = "huawei_protect",
                    packageName = "com.huawei.systemmanager",
                    className = "com.huawei.systemmanager.optimize.process.ProtectActivity"
                )
            }
            normalized.contains("vivo") || normalized.contains("iqoo") -> {
                candidates += componentTarget(
                    label = "vivo_bg_startup",
                    packageName = "com.vivo.permissionmanager",
                    className = "com.vivo.permissionmanager.activity.BgStartUpManagerActivity"
                )
                candidates += componentTarget(
                    label = "iqoo_bg_startup",
                    packageName = "com.iqoo.secure",
                    className = "com.iqoo.secure.ui.phoneoptimize.BgStartUpManager"
                )
                candidates += componentTarget(
                    label = "iqoo_whitelist",
                    packageName = "com.iqoo.secure",
                    className = "com.iqoo.secure.ui.phoneoptimize.AddWhiteListActivity"
                )
            }
            normalized.contains("samsung") -> {
                candidates += componentTarget(
                    label = "samsung_battery",
                    packageName = "com.samsung.android.lool",
                    className = "com.samsung.android.sm.battery.ui.BatteryActivity"
                )
                candidates += componentTarget(
                    label = "samsung_sm_battery",
                    packageName = "com.samsung.android.sm",
                    className = "com.samsung.android.sm.battery.ui.BatteryActivity"
                )
            }
            normalized.contains("meizu") -> {
                candidates += LaunchTarget(
                    label = "meizu_appsec",
                    intent = Intent("com.meizu.safe.security.SHOW_APPSEC").apply {
                        addCategory(Intent.CATEGORY_DEFAULT)
                        putExtra("packageName", packageName)
                    }
                )
            }
        }

        candidates += LaunchTarget(
            label = "app_details",
            intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
                data = Uri.parse("package:$packageName")
            }
        )
        candidates += LaunchTarget(
            label = "battery_optimization_list",
            intent = Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)
        )
        return candidates
    }

    /**
     * 依次尝试打开厂商后台管理页，返回实际命中的目标标签；全部失败时返回 null。
     */
    fun open(context: Context): String? {
        for (target in buildCandidateTargets(context)) {
            val launched = runCatching {
                context.startActivity(target.intent)
            }.isSuccess
            if (launched) {
                return target.label
            }
        }
        return null
    }

    private fun componentTarget(
        label: String,
        packageName: String,
        className: String
    ): LaunchTarget {
        return LaunchTarget(
            label = label,
            intent = Intent().apply {
                component = ComponentName(packageName, className)
            }
        )
    }
}
