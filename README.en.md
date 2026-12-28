[简体中文](README.md) · [Download for Android](https://github.com/shifeihua-top/MakeMisfitAlive/releases/latest) · [Report a device](https://github.com/shifeihua-top/MakeMisfitAlive/issues/new)

![Make Misfit Alive concept illustration](screenshots/cover.png)

# Make Misfit Alive

Double-tap your old Shine. If the lights still come on but you can't sign in on a new phone, this project is for you.

This free, unofficial Android modification lets you pair over Bluetooth without a Misfit account or activation code. Sync activity and sleep, set alarms and choose where you wear your tracker offline. It cannot recover old cloud history.

**Tested setup on record** — Shine 2 with a Huawei VOG-AL00 running Android 10. Reports for the original Shine, Ray, Flash and Phase are welcome. Android only.

## Source code

The [Python server, admin UI and tests](server/) run independently. The [Android extension](android/) includes local data handling, alarms, community UI and bilingual resources. See [build instructions](BUILD.md).

Community networking is disabled by default in this source edition. It excludes the original host app, ownership override and signing material. It cannot reproduce the historical APK below, which includes community service configuration.

## Your first sync

1. Under [Release assets](https://github.com/shifeihua-top/MakeMisfitAlive/releases/latest), download **MakeMisfitAlive-public.apk** (2.20.1, build 215, 86 MiB). The manifest specifies Android 4.4 or later. Check the [SHA-256 digest](SHA256SUMS).
2. Back up first. This build uses the original package name and a different signature. Android may block an in-place update. Uninstalling erases local data.
3. Enable Bluetooth, grant scanning permissions and select your model. Tap the tracker to wake it and hold it near your phone while pairing.
4. Tap **Sync** on the device tab, then check your steps on the home screen. If scanning fails, check the battery, permissions and whether an old phone is still connected.

<img src="screenshots/sync-complete.png" width="250" alt="Device screen showing battery, sync and wearing position">

## Privacy and feedback

When online, the app may send device identifiers, settings and activity data through registration, sync and community services. Leaderboards and the feed require internet access. Posts may be public. For offline use, block internet access before first launch while keeping Bluetooth enabled.

[Report your results](https://github.com/shifeihua-top/MakeMisfitAlive/issues/new) with your tracker, phone, Android version and how far you got through discovery, pairing and sync. Remove device addresses, serial numbers and health data from screenshots.

This is a modified, re-signed version of the original Android app, independent of Misfit and Fossil. [MIT](LICENSE) covers only original contributions the contributors may license. The original app, trademarks and third-party assets belong to their respective owners.

## Community links

[LINUX DO](https://linux.do/) · Thanks to everyone in the community who shares tips on keeping older devices running.
