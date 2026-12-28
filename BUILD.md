# 从源码运行 / Building the published modules

本仓库包含可独立运行的社区服务、管理页面，以及依赖原应用的 Android 扩展。两部分可分别测试。历史 APK 需要原厂宿主和额外集成代码，不能从本仓库直接生成。

## 服务端 / Server

Python 3.10+，仅需标准库。以下命令从仓库根目录执行。测试使用临时 SQLite 数据库和本地随机端口。

```sh
python3 server/test_api.py
python3 server/test_public.py
python3 server/server.py --public --db server/data/community.db
```

浏览器访问 http://127.0.0.1:8088/ 检查状态。社区模式提供设备注册、同步、排行榜、动态、评论和分享页，不创建管理员。已注册的设备不能仅凭设备标识重新领取令牌，重装前请注意保留自己的凭据。

管理模式使用独立的数据库。首次启动前，在本地设置 MISFIT_ADMIN_PASSWORD（至少 16 个字符）。默认用户名为 admin，可通过 MISFIT_ADMIN_USER 修改。不要将真实配置、导出文件或数据库提交到 Git。以下命令适用于 Bash。

```bash
read -rs -p 'Admin password: ' MISFIT_ADMIN_PASSWORD
export MISFIT_ADMIN_PASSWORD
python3 server/server.py --port 8089 --db server/data/admin.db
unset MISFIT_ADMIN_PASSWORD
```

管理页仅供本地使用，地址为 http://127.0.0.1:8089/admin 。服务会存储设备标识、活动记录、IP 和用户发布的内容。测试使用模拟数据。请勿直接向公网暴露开发服务或管理页。

## Android 扩展 / Android extension

使用 JDK 21、Android SDK Platform 36 和 Build Tools 35.0.0。设置 ANDROID_HOME 并确保 java、javac 和 jar 位于 PATH。

```sh
./android/build.sh
```

输出 android/build/classes.dex 和 android/build/resources.zip。可通过 ANDROID_API 和 BUILD_TOOLS 切换已安装的 SDK 版本。资源只包含贡献者编写的中英文条目。客户端扩展需要原应用的运行时类、资源和入口，不能单独安装。社区连接默认关闭，源码没有部署地址。自行配置时只使用自己管理的 HTTPS 服务，避免在公开分支写入私有地址。

## Scope

Run the Python commands above for isolated tests and a loopback-only community server. The separate admin mode requires a local password of at least 16 characters on first use. Never expose the development server directly to the internet. Device IDs, activity records, IP addresses and posts can be stored in SQLite.

With JDK 21 and ANDROID_HOME configured, the Android script builds extension DEX and compiled resources only. The proprietary host, ownership override, private infrastructure and signing material are excluded. Community networking in this source edition is disabled by default. The existing APK is a separate historical binary and may contact a configured service.
