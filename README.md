# WorkBuddy 每日积分助手（BuddyPoints）

Windows 桌面小工具：每天在设定时间自动打开 WorkBuddy 的「Buddy 加油站」领取每日积分；当天如果已经领过，会自动跳过，不会重复点击。

全流程本地运行：截图 → 离线 OCR（RapidOCR / ONNX）→ 模拟鼠标点击，**不联网、不上传任何数据**。

> 本项目仅用于个人学习与 Windows 桌面自动化技术交流，与 WorkBuddy 官方无关。详见文末[免责声明](#免责声明)。

> **关于改名**：v1.3.2 起项目由 `WxPoints` 更名为 `BuddyPoints`，旧仓库地址会自动跳转。旧版本留在 `%APPDATA%\WxPoints\settings.json` 的设置会在首次启动新版时自动复制到 `%APPDATA%\BuddyPoints`。

## 功能

- **每天定时领取**：设置每天的时间（如 `09:00`），到点自动执行；每天只执行一次，已领取自动跳过
- **立即领取一次**：手动触发，马上试一试
- **干跑测试（不点击）**：只截图 + OCR，把窗口位置、头像坐标和识别到的文字写入运行记录，不移动鼠标，用来验证识别准不准
- **检测窗口**：一秒确认程序能否认出 WorkBuddy 窗口
- **运行记录**：界面实时日志 + 磁盘日志（`%APPDATA%\BuddyPoints\app.log`），支持一键清空
- **系统托盘 / 开机自启**：关窗口只是收到托盘，后台继续运行
- **时钟校准**：通过 SNTP 对齐标准时间，保证到点执行
- **窗口可自由缩放、最大化**（DPI 感知，布局自适应）

## 工作原理

1. 找到并激活 WorkBuddy 窗口（最小化、最大化都能处理）
2. 点击左下角头像，弹出账号菜单
3. 用离线 OCR 在菜单里找到「Buddy 加油站」并点击
4. 左下角出现小卡片后读取按钮文字：
   - 显示「今日已领取」→ 今天已领，直接结束，不做任何点击
   - 显示「领取 / 立即领取 / +100」→ 点击领取
5. 再截图确认按钮变成「今日已领取」，把结果写入运行记录

每一步都做 OCR 核对，找不到目标就停下并报错，不会乱点。

## 系统要求

- Windows 10 / 11（x64）
- 需要保持登录的桌面会话：**不要锁屏**（可以关显示器），WorkBuddy 保持运行（可以最小化）
- 领取的那几秒程序会接管鼠标键盘，请不要操作电脑
- 从源码运行：Python 3.10+（打包使用 3.12）

## 下载使用

到 [Releases](https://github.com/cola-miss/BuddyPoints/releases) 下载打包好的压缩包，解压后双击 `BuddyPoints.exe` 即可。

详细的操作说明见 [使用说明.txt](使用说明.txt)。

## 从源码运行

```powershell
pip install -r requirements.txt
python main.py
```

## 打包

```powershell
pip install pyinstaller
pyinstaller BuddyPoints.spec
# 生成物在 dist\BuddyPoints\
```

## 项目结构

```
BuddyPoints/
├── main.py              入口
├── buddypoints/
│   ├── app.py           主界面（tkinter）+ 托盘 + 开机自启
│   ├── buddy.py         窗口定位、OCR、点击流程
│   ├── engine.py        每日定时调度
│   ├── clock.py         SNTP 时钟校准
│   ├── runner.py        领取任务执行
│   ├── store.py         设置与日志存储
│   └── icon.py          托盘图标
├── BuddyPoints.spec        PyInstaller 打包配置
├── requirements.txt     依赖
├── icon.ico / icon.png  图标
└── 使用说明.txt         使用说明
```

## 常见问题

**Q：提示找不到 WorkBuddy 窗口？**
确认 WorkBuddy 已经打开并登录，窗口标题为 `WorkBuddy`。

**Q：锁屏后不工作？**
锁屏时系统不允许截图和模拟点击，请保持桌面会话未锁定（可以关闭显示器）。

**Q：换了分辨率 / 缩放后定位不准？**
先用「干跑测试」查看识别出的坐标，再到 `%APPDATA%\BuddyPoints\settings.json` 里微调这两个值（物理像素）：

- `avatar_dx`：头像中心距窗口左边缘
- `avatar_dy_from_bottom`：头像中心距窗口底边缘

**Q：杀毒软件报毒？**
程序由 PyInstaller 打包，部分杀软可能误报。可以从源码运行，或自行放行。

## 致谢

本项目改编自 [superfur/wx-timer](https://github.com/superfur/wx-timer)（微信定时发送 WxTimer，MIT 协议），沿用了它的界面框架、定时调度与本地存储等代码结构，并在其上实现了 WorkBuddy「Buddy 加油站」的截图、离线 OCR 与自动领取逻辑。原项目采用 MIT 协议，其版权声明与许可文本一并保留在 [LICENSE](LICENSE) 中。

## 免责声明

- 本项目为个人学习与自动化技术交流用途，与 WorkBuddy 官方没有任何关联；
- 使用自动化脚本可能违反相关软件的服务条款，请自行评估风险并遵守相关规定；
- 因使用本工具产生的一切后果由使用者自行承担。

## License

[MIT](LICENSE)
