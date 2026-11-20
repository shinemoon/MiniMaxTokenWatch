# MiniMax Token Watch

MiniMax Token Plan 用量桌面监控工具。两条**纯进度条**常驻桌面，
实时显示 **5 小时窗口** 与 **每周窗口** 的额度消耗。

![预览](preview/real_data.png)

## 界面形态

界面上**只有两条进度条本身**——没有底板、没有文字、没有面板：

```
▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░░░░░░░░░░░░░░░   ← 5 小时窗口
▓▓▓▓▓▓▓▓░░░░░░░░░░░░░░░░░░░░░░░░   ← 每周窗口
```

- 条的颜色即状态：绿（正常）/ 黄（剩余 ≤ 20%）/ 红（剩余 ≤ 5%）
- **鼠标悬停**时弹出提示，显示窗口名称、已用百分比、剩余百分比与重置倒计时
- 两条条在**同一个窗口**内，因此拖动时**一起移动**
- 轨道采用"深色外描边 + 浅色内描边"双描边，浅色/深色壁纸上都清晰可见
- **透明热区**：进度条周围有一圈完全透明的可命中范围（默认 16px），
  鼠标在条形附近即可悬停与拖动，不必精准对准细条本身。
  命中面积约为条形的 4 倍，但视觉上看不到任何面板。

## 功能

| 能力 | 说明 |
|------|------|
| 双窗口监控 | 5 小时滚动窗口 + 每周窗口，各占一条进度条 |
| 极简界面 | 无底板无文字，仅进度条；信息在悬停时呈现 |
| 整体移动 | 两条条同窗，拖动一起移动，位置自动持久化 |
| 透明置顶 | 无边框、始终置顶，任意壁纸可见 |
| 开机自启 | Windows 注册表 Run 启动项，无需管理员权限 |
| 阈值告警 | 剩余 20% 变黄、5% 变红，阈值可配 |
| 系统托盘 | 托盘常驻，右键菜单可手动刷新、开关进度条、退出 |
| 完整配置 | API Key、区域、刷新间隔、条形尺寸、阈值、行为均可配 |

## 快速开始

```
dist\MiniMaxTokenWatch.exe
```

首次启动后：

1. 托盘图标右键 → **设置…**
2. 在「接口」页填入 **API Key**
3. 选择区域（中国大陆区 / 国际版）
4. 点 **Apply** → 程序立即刷新并显示用量

### 获取 API Key

MiniMax 开放平台 → 用户中心 → **Token 方案 / 订阅管理** 页面获取订阅密钥。

> 该 Key 需对应 Token 方案订阅。标准按量付费 API Key 无法查询用量。

## 命令行

| 命令 | 作用 |
|------|------|
| `MiniMaxTokenWatch.exe` | 启动应用（托盘常驻） |
| `MiniMaxTokenWatch.exe --register-autostart` | 注册开机自启 |
| `MiniMaxTokenWatch.exe --unregister-autostart` | 取消开机自启 |
| `MiniMaxTokenWatch.exe --version` | 显示版本号 |
| `MiniMaxTokenWatch.exe --help` | 显示帮助 |

## 界面操作

- **拖动进度条** —— 按住左键拖动（在条形或周围的透明区域内均可），两条一起移动
- **悬停进度条** —— 显示窗口名、已用%、剩余%、重置倒计时
- **右键进度条** —— 弹出菜单：立即刷新 / 设置 / 重置位置 / 退出
- **点击托盘图标** —— 打开设置对话框
- **托盘右键** —— 立即刷新、显示/隐藏各进度条、始终置顶、开机自启、退出

## 配置说明

配置文件位置：`%APPDATA%\MiniMaxTokenWatch\config.json`

| 配置项 | 默认值 | 说明 |
|--------|--------|------|
| `api_key` | 空 | Token 方案订阅密钥 |
| `region` | `cn` | `cn` 中国大陆区 / `global` 国际版 |
| `refresh_interval` | 60 | 刷新间隔（秒） |
| `warn_percent` | 20 | 剩余低于此值变黄 |
| `crit_percent` | 5 | 剩余低于此值变红 |
| `scale` | 1.0 | 整体缩放 0.6–2.0 |
| `bar_width` / `bar_height` | 220 / 10 | 进度条尺寸（px） |
| `hit_pad` | 16 | 鼠标热区边距（px），0 = 按条高自动 |
| `always_on_top` | true | 始终置顶 |
| `click_through` | false | 鼠标穿透（开启后无法拖动与悬停） |
| `start_minimized` | false | 启动时最小化到托盘 |
| `close_to_tray` | true | 关闭窗口时最小化到托盘 |

> 修改尺寸类设置后点 **Apply** 立即生效，无需重启。
> 若进度条原本贴在屏幕右边缘，变宽后窗口会自动左移以保持完整可见。

## 开机自启原理

Windows 下写入当前用户注册表（**不需要管理员权限**）：

```
HKCU\Software\Microsoft\Windows\CurrentVersion\Run
  MiniMaxTokenWatch = "D:\path\to\MiniMaxTokenWatch.exe"
```

macOS 使用 `~/Library/LaunchAgents/com.minimaxtokenwatch.plist`，
Linux 使用 `~/.config/autostart/minimaxtokenwatch.desktop`。

## 开发

### 目录结构

```
src/mmwatch/
  config.py           配置读写（原子写入）
  api.py              用量查询客户端（多端点回退 + 字段语义归一化）
  autostart.py        开机自启（Windows 注册表 / macOS / Linux）
  controller.py       主控制器（线程池调度、托盘、设置联动）
  ui/banner.py        透明置顶进度条窗口
  ui/settings_dialog.py  设置对话框
main.py               程序入口
build.py              PyInstaller 打包脚本
tools/                测试与工具脚本
```

### 运行源码

```bash
git clone <repo-url>
cd miniMax
pip install -r requirements.txt
python main.py
```

### 打包

```bash
pip install -r requirements-dev.txt
python build.py --clean
# 产物：dist/MiniMaxTokenWatch.exe
```

> 目标 exe 正在运行时无法覆盖打包，可加 `--outdir dist_new` 输出到其他目录。

### 测试

```bash
python tools/run_all_tests.py       # 全量测试（10 套件 / 86 断言）
python tools/live_dialog_test.py    # 真实窗口环境验证设置对话框可重复打开
python tools/live_test.py           # 真实网络连通性探测
python tools/e2e_verify.py          # 打包产物端到端验证
python tools/preview.py             # 生成四态对照预览图
python tools/preview_real.py        # 生成 README 主视觉预览图
```

## 实现要点

### 字段语义归一化

MiniMax 返回的用量字段存在跨区域语义差异，直接使用会导致百分比算反：

- `current_interval_remaining_percent` 表示**剩余**百分比，已用 = 100 − 剩余
- `current_interval_usage_count` 的语义**随区域而变**（国际版记为剩余，中国区记为已用），
  社区实测结论互相冲突，因此**不写死**——改用运行时自适应推断：
  1. **交叉校验**：与百分比字段比对，确定哪种解释与百分比一致
  2. **单调性判定**：用量随时间单调变化（已用递增 / 剩余递减），与上次采样比较

  两条证据都不可用时，缺省按「已用」解释——宁可高报消耗，也不谎报余量充足。

- `current_*_status == 3` 表示该窗口**无限额**，显示「无限额」而非 0%

### 端点回退

不同区域可用端点不同，且历史上存在多个路径，按序回退直到成功：

- 中国区：`api.minimaxi.com` → `www.minimaxi.com` → `api.minimax.com`（第三方兼容）
- 国际版：`api.minimax.io` → `www.minimax.io` → `api.minimax.io`（coding_plan 路径）

认证类错误会继续尝试其他端点（不同端点接受的密钥类型可能不同），
但全部失败时优先上报认证错误而非网络错误，因为前者更有指导意义。

### 线程模型

网络请求通过 `QThreadPool` 在后台执行，不阻塞 UI。
配合请求序号机制丢弃过期响应——配置变更后先前的请求即使后到也不会覆盖新结果。

### 设置对话框的生命周期

设置对话框是**单例复用**的（关闭不销毁，下次打开更快）。这里有两个容易踩的 Qt 陷阱：

1. **`raise_()` 对隐藏窗口无效**
   Qt 的 `raise_()` 只调整*已显示*窗口的层叠顺序，不会把隐藏窗口显示出来。
   因此重新打开时必须先判断 `isVisible()`：隐藏则 `show()`，可见才 `raise_()`。
   否则会出现「打开一次之后就再也打不开」。

2. **不要靠 `parent()` 回传回调**
   对话框刻意设置 `parent=None`（否则无法作为独立窗口出现在任务栏），
   靠 `self.parent()` 查找控制器必然拿到 `None`，导致 Apply 静默失效。
   改用 `Signal` 连接：`applied` 与 `resetPositionsRequested`。

另外，`ConfigStore.update()` 会替换 `store.cfg` 对象，
所以复用对话框前必须 `load_from_config()` 重新载入，否则显示的是过期值。

### 尺寸变更后的位置钳制

进度条变宽时，窗口右缘会跑出屏幕边界 —— 用户只看到没变化的一小截，
很容易误判为「宽度没生效」。

因此 `_apply_appearance()` 在改变窗口尺寸后会重新钳制位置，
语义是「窗口**完整可见**」。注意 `QRect.right()` 是**开区间上界**
（等于 `left + width`），不能直接拿它减边距做钳制，
否则仍会允许右缘出界。

位置被调整后会发 `moved` 信号持久化，否则下次启动会恢复到旧位置。

## 常见问题

**进度条不显示或全是灰色？**
确认已配置 API Key；未配置时悬停提示会显示「未配置 API Key」。
若开启了「鼠标穿透」，将无法拖动与悬停，请在设置中关闭。

**显示「API Key 无效或不是 Token 方案订阅密钥」？**
确认用的是 Token 方案订阅密钥（`sk-cp-` 开头），而非标准按量付费 Key。

**显示「无有效 Token 方案订阅」？**
账户当前没有生效的 Token 方案订阅，错误码 2062。

**显示「用量未知」？**
服务端返回了窗口信息但未提供可用的用量百分比，通常是响应结构发生变化。

**看不到文字信息？**
这是设计如此——常驻界面只有进度条。把鼠标悬停在进度条上（周围一圈区域都可，
不必精准对准），即可看到窗口名称、已用百分比、剩余百分比与重置倒计时。

**进度条太细/不好点？**
在「设置 → 显示」中调整「进度条高度」与「鼠标热区边距」。
热区完全透明，只扩大可点击范围，不会影响观感。

**改了宽度/高度，看起来没马上变？**
尺寸类设置需要点 **Apply** 才会生效（不用重启）。
如果进度条原本贴着屏幕右边缘，变宽后会自动左移以保持完整可见 ——
这是正常行为，不是卡住。

## 隐私说明

- API Key 明文保存在本地 `%APPDATA%` 配置文件中（与 MiniMax CLI 等官方工具一致做法）
- 仅调用**只读**的用量查询接口，不产生任何计费调用
- 不向任何第三方服务发送数据

## 致谢与说明

- 用量数据来自 MiniMax 开放平台的 **Token 方案订阅**接口
- 本工具为第三方开源项目，与 MiniMax 官方无隶属关系

## 许可证

[MIT](LICENSE) © 2026 Claud Xiao
