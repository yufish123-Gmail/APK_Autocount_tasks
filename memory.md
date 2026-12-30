# 加次数助手 · 会话记忆与 Agent 交接

更新于 2026-12-30，交接版本 0.2.0，包名 com.yufish.autocount。接手时先核对 git status -sb 和 git log -1，再读 [Agent.md](Agent.md)、[README.md](README.md) 和 [当前架构与验收](docs/架构与验收-0.2.0.md)。遇到与旧方案冲突的描述，以最近用户要求和实际代码为准。

## 用户要求和范围

- 目标是让手机独立完成美团「加次数」任务。用户希望 Agent 直接实现、构建、自测、记录问题和改进效率，使用中文说明结果。无需安装其他 IDE。
- 只在 APK_Autocount_tasks 仓库内开发、生成文件和提交。上游 [Mgame-auto-count-tasks](https://github.com/yufish123-Gmail/Mgame-auto-count-tasks) 允许读取及复制，严禁修改、提交或推送。不要把工作目录切回上游。
- 现阶段仅本地测试，未获后续真机安排前不要操作手机。早期桌面版的设备授权、耗时和到账记录不属于 APK 验收。
- 八个日常阶段按 page → goods → promo → games → browse10 → play20 → listen30 → watch60 执行。appjump 由用户独立启动，不并入日常。小象超市和游戏中心另有入口。

## 为什么这样设计

- 0.1.0 基于 d352788，提交 51ecdb3。为延用已有规则，选择 Kotlin 无障碍控制、Chaquopy Python、OpenCV 和离线 ML Kit 中文 OCR。APK 日常运行无需电脑、Root 或 ADB。旧版 [设计复核](docs/设计可行性复核.md) 记录了风险。
- 0.2.0 对齐「组件研究1」的 [47cebcd](https://github.com/yufish123-Gmail/Mgame-auto-count-tasks/commit/47cebcdde1a4fbea839df80cb5a4ae8a1adac522)。模板从 78 增至 101 张，加入延迟到账复查、动态跳转总数、OCR 复用、运行摘要和窗口保护。恢复入口已取消未知页面连续返回。两种游戏插屏类名已纳入 WindowTracker，仍需验证实际事件。
- 早期桌面测试中，跳转等待从 5 秒增至连续前台 10 秒。UC、书旗、百度地图仍曾不结算，不能断言故障原因。返回后重新读任务进度和领取状态。不能把已停留、动作成功或 processed 当成到账。
- 普通 APK 无法执行桌面端强制停止。页面恢复无法替代冷重启。检测到系统授权、验证或画中画时由用户处理。停止后重新核对实际进度和计时。

## 复现与维护

1. Windows 仓库根目录执行 scripts/test.ps1。构建用 scripts/build.ps1 -Instrumentation。现有命令行环境可复用，新环境先按 README 配置 JDK 和 scripts/setup.ps1。构建脚本临时映射盘符以适应中文路径。
2. 通过 scripts/verify_apk.py 核对包内资源。模拟器自检用 scripts/emulator-test.ps1，仅限本地模拟器。此前使用 API 30、x86_64、emulator-5580 和独立 ADB 端口 15537，测试后已关闭。脚本不会自行启动模拟器。
3. 查看 android/app/src/main 下的 AutomationService.kt、WindowTracker.kt、SessionGate.kt 和 python/android_runtime.py。导入脚本 scripts/import_upstream.py 会重写 mgame_core.py、上游测试与清单，更新前先核对差异，同步调整接口、模板数与测试。
4. 本地安装包位于 dist/APK_Autocount_tasks-0.2.0.apk。签名目录 signing/ 必须保留以便覆盖升级，换电脑克隆不含原签名。禁止提交签名、凭据、运行截图、个人日志或工具缓存。应用导出的 ZIP 含 events.jsonl、summary.json 和可能含隐私的诊断图像。

## 证据和下一步

0.2.0 已通过 132 项 Python 测试、4 项 Kotlin 测试、Lint、Release v2 签名及模板校验。模拟器运行 Debug 包验证了截图、合成中文 OCR、模板加载和摘要写入。当前适配 Android 11 起、4 KB 内存页、1080×2400 竖屏，支持 arm64-v8a 和 x86_64。真机平台结算和持续运行稳定性尚未验证。

下一步优先在模拟器补任务页回放，覆盖同窗口弹窗、切页、过期按钮、计时中断、延迟到账及重复领取。获得真机安排后先只读识别，再测单项到账、中断恢复、八阶段和独立跳转。记录初始及最终进度、到账增量、耗时、重试和人工干预。每轮更新此文件，区分已验证结果与待办。
