---
name: adb-screen-capture
description: 通过 adb 直连真机，对 Android App（尤其微信小程序容器 WMPF 类）做界面截图与点击操作取证。当需要「给某 App 的界面截图」「真机 UI 取证」「点进某个功能页截图」时使用。核心是应对 uiautomator dump 失败、坐标估算不可靠两大坑，用「截图→看图定位→点击→再截图验证」的闭环方法。
metadata:
  version: "1"
---

# ADB 真机界面截图取证

## 什么时候用这个 skill

- 要截取手机某个 App 的界面（截图 / 取 UI 证据）
- 要「点进某个功能页面」并记录界面流转
- 目标 App 是微信小程序容器（WMPF）/ 混合 App / 自定义 View 界面

## 前置确认（动手前 30 秒，省后面返工）

1. **设备在不在**：`adb devices`，多设备必须 `-s <serial>`。本机曾出现两个设备（vivo + Lenovo 云手机），不指定会报错。
2. **App 包名 + 启动 Activity**：小程序壳类 App 的启动 Activity 是 `com.tencent.luggage.wxa.standalone_open_runtime.container.WxaContainerActivity0`，不是普通的 `.MainActivity`。
3. **Git Bash 路径坑**：`adb shell` 里带 `/system/...`、`/sdcard/...` 的参数会被 MSYS 路径转换改写，**所有 adb 命令加 `MSYS_NO_PATHCONV=1`**。

## 核心方法：截图 → 定位 → 点击 → 验证 闭环

### 第一步：启动 App 到前台

```bash
S=设备序列号
MSYS_NO_PATHCONV=1 adb -s $S shell "am start -n 包名/启动Activity"
sleep 3
MSYS_NO_PATHCONV=1 adb -s $S shell "dumpsys window | grep -m1 mCurrentFocus"
```

### 第二步：截图（标准命令）

```bash
MSYS_NO_PATHCONV=1 adb -s $S shell "screencap -p /sdcard/tmp.png"
MSYS_NO_PATHCONV=1 adb -s $S pull /sdcard/tmp.png ./本地路径.png
```

然后用 ViewImage 看这张图，**描述界面 + 定位目标按钮**。

### 第三步：坐标点击（最容易翻车的地方，见下）

```bash
MSYS_NO_PATHCONV=1 adb -s $S shell "input tap X Y"
sleep 2   # 小程序容器响应慢，给足时间
```

**立即再截图，用 ViewImage 确认「到底点对了没有」——不要连点，不要假设点对了。**

## 坑 1：uiautomator dump 在小程序容器里必失败

**现象**：`uiautomator dump /sdcard/ui.xml` 返回 `No such file or directory`，或 dump 出空文件。

**原因**：小程序容器（WMPF）的界面是自定义 `View` 动态渲染，没有 `resource-id`，uiautomator 抓不到标准控件树。

**对策**：
- **放弃 uiautomator**，改用「截图 + ViewImage 视觉定位 + 坐标点击」
- 想拿屏幕分辨率：用 `screencap` 出的 PNG 头部读（字节 16-23 是大端 uint32 宽高），或 `adb shell wm size`

```javascript
// 读 PNG 分辨率（不需要额外工具）
const b = fs.readFileSync(png); 
const w = b.readUInt32BE(16), h = b.readUInt32BE(20);
```

## 坑 2：坐标估算不可靠（本次最大的坑）

**现象**：让视觉模型「估算按钮坐标」然后直接点，经常点偏——尤其是：
- 视觉模型会把「小图坐标」和「1080×2400 实际坐标」搞混（报出一个 ×2.22 的换算，自己都标注「估算」）
- 底部按钮的 y 坐标特别容易估错（把下拉框的 y 当成按钮的 y）

**对策（必须遵守）**：
1. **先问「这个元素在画面的相对位置（左/右、上/下、第几个）」，不要直接问坐标数字**
2. **点击后立刻截图验证**，用 ViewImage 问「点到了吗？现在是什么界面？」
3. **点错是常态，不是失误**——点错弹出的弹窗往往本身也是有价值的界面，**先截图留档**再关
4. 底部按钮的可靠定位法：底部安卓导航栏约在 y>2260（1080×2400 屏），按钮区在导航栏上方 y≈2150-2250；**先截整屏看按钮的横向排布，再定 x**

## 坑 3：返回键会退出整个小程序容器

**现象**：在小程序功能页按返回键（`input keyevent 4`），不是回「上一页」，而是直接退回到 App 首页（tabBar 第一项）。

**原因**：小程序容器是单 Activity，返回键 = 退出容器到宿主首页，不走小程序内部路由。

**对策**：
- 小程序内回退：点界面上的「上一步」按钮 / 左上角返回箭头，**不要用系统返回键**
- 关闭弹窗：点弹窗里的「确定」/「关闭 ×」，不要按返回键（返回键可能连带退出整个功能）

## 坑 4：滚动截长页面

```bash
# 每次滚一段，滚完截一张；不要一次滚太多（会跳过内容）
MSYS_NO_PATHCONV=1 adb -s $S shell "input swipe 540 1900 540 600 300"
sleep 1
```

长结果页（如 AI 生成菜单）要滚 3-4 次、每次截一张，才能覆盖完整内容（含底部免责声明）。

## 坑 5：loading 页要等

AI 生成类功能（出菜单、识别）有分步 loading 动画，点击后：
1. 先 `sleep 4` 截 loading 动画页（这页本身有取证价值，展示处理步骤）
2. 再 `sleep 6` 截最终结果页
3. **别只截结果不截 loading**——loading 步骤列表往往揭示了功能的内部处理流程

## 完整自检清单（每次操作前过一遍）

- [ ] `adb devices` 确认设备，多设备加 `-s`
- [ ] 命令加 `MSYS_NO_PATHCONV=1`
- [ ] 启动 Activity 用正确的（小程序壳是 WxaContainerActivity0）
- [ ] 不用 uiautomator（小程序容器必失败），用截图+坐标
- [ ] 点完立刻截图验证，不连点、不假设
- [ ] 点错先截图留档，再关闭
- [ ] 返回用界面按钮，不用系统返回键
- [ ] loading 页和结果页都截
- [ ] 长页面滚动多次、每次截图

## 参考：本项目的实测记录

- 目标 App：膳识家 `com.dayong.shanshijia`，小程序容器（AppID wxf124c256706d1e25）
- 设备：vivo 10AFAP2FYS005YZ（曾同时存在 Lenovo 云手机，务必 -s）
- 烹饪助手入口：首页功能图标「烹饪助手」，坐标约 (540, 1010)，但需截图重新确认（界面会变）
- 成功产出：chef_screens/ 下 8 张图，覆盖烹饪助手主流程（主页→难度弹窗→loading→结果页→免责声明）
