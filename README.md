[English](README.en.md) · [下载 Android APK](https://github.com/shifeihua-top/MakeMisfitAlive/releases/latest) · [反馈机型](https://github.com/shifeihua-top/MakeMisfitAlive/issues/new)

![Make Misfit Alive 手环概念图](screenshots/cover.png)

# Make Misfit Alive · 让旧手环继续记步

轻敲两下，那一圈灯还会亮。可换了手机，原来的 App 登不进去，手环里的步数也读不出来了。

我做这个项目，是想让还留着 Misfit 的人能把它重新戴出门。这个免费的 Android 改版可以跳过旧账号登录，直接在手机上通过蓝牙配对、同步活动和睡眠记录、设置闹钟和佩戴位置。基础功能可离线使用，无需激活码。

**先看型号。** 项目已有的真机记录为 Misfit Shine 2、华为 VOG-AL00、Android 10。Shine 一代、Ray、Flash、Phase 等待大家验证。当前仅提供 Android 安装包，无法恢复旧云端历史。

## 开源范围

[Python 服务端、管理页面和测试](server/) 可独立运行。[Android 扩展](android/) 包含本地数据处理、闹钟、社区界面和中英文资源。见[构建与测试说明](BUILD.md)。

**源码版和历史安装包有区别。** 源码版默认关闭社区连接，未包含原厂宿主、设备归属检查改写和签名材料，不能直接构建下方 APK。历史 APK 带有社区服务配置，联网前请阅读隐私说明。

## 第一次同步

1. 在 [Releases](https://github.com/shifeihua-top/MakeMisfitAlive/releases/latest) 的 Assets 里下载 **MakeMisfitAlive-public.apk**。版本 2.20.1（215），约 86 MiB，声明最低 Android 4.4。可用 [SHA-256](SHA256SUMS) 核对文件。
2. 先备份旧数据。改版与原版包名相同，签名不同可能无法覆盖安装。卸载会清除本地数据，请谨慎操作。
3. 打开蓝牙，按系统提示允许扫描所需权限。打开应用，选择对应型号，轻触手环唤醒，靠近手机完成配对。
4. 在「设备」页点「同步」，完成后回到「主页」核对步数。搜不到时先检查电池、扫描权限和旧手机的蓝牙连接。

<img src="screenshots/sync-complete.png" width="250" alt="设备页显示电量、同步按钮和佩戴位置">

## 联网与隐私

应用包含设备注册、数据同步和社区接口。联网时可能发送设备标识、设置和运动数据。排行榜和动态依赖网络，发布的内容可能公开。只想本地使用，可在首次启动前限制应用联网，保留蓝牙权限。

## 一起补全兼容列表

即使只能搜到、配不上，也请[留一条记录](https://github.com/shifeihua-top/MakeMisfitAlive/issues/new)。写明手环型号、手机型号、Android 版本，以及扫描、配对、同步分别到了哪一步。截图请遮住设备地址、序列号和健康数据。

这是基于原 Misfit Android 应用修改并重新签名的非官方爱好者项目，与 Misfit、Fossil 无隶属关系。[MIT](LICENSE) 仅适用于贡献者有权授权的原创内容，原应用、商标及第三方资源归各自权利人所有。

## 友情链接

[LINUX DO](https://linux.do/) · 感谢社区里乐于分享经验、一起折腾老设备的佬友们。
