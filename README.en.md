# Polaris Desk

[Русский](README.md) · **English**

A Windows app for Polaris IQ Home kettles that support the local Syncleo protocol. Polaris Desk discovers the kettle over mDNS and communicates directly over UDP. You can use the Windows app without signing in to an IQ Home account on the PC.

[Download the latest release](https://github.com/dsm2201/PolarisDesk/releases/latest) · [Author on GitHub](https://github.com/dsm2201)

## Getting started

1. Install [Python 3.13 x64](https://www.python.org/downloads/windows/) with the Python Launcher if needed.
2. Extract the ZIP to the folder where you want to keep the app, for example `D:\Apps\PolarisDesk`, and run `install.cmd`. Use `launch.cmd` for subsequent launches.
3. Make sure the kettle is connected to your home Wi-Fi and available in IQ Home. The PC must be able to reach it on the same local network.
4. Open the kettle in IQ Home and copy its device-sharing link. In Polaris Desk, select **Устройство → Добавить по ссылке…** (Device → Add from link…). Add further kettles from the same tab, then use its selector to switch between them.

The sharing link grants access to the kettle. Its token is encrypted with Windows DPAPI and stored in the current user's Windows profile. The app keeps the token, selected temperature, and schedules separately for each kettle.

## Ethernet fallback

Polaris Desk saves the kettle's address and port after a successful connection. If mDNS discovery stops working, the app tries the saved address and authenticates again with the IQ Home token.

The first connection on a new PC may require a network where mDNS is available. If the kettle is not discovered over Ethernet, try connecting the PC to home Wi-Fi until the app shows the temperature. You can then switch back to Ethernet if the kettle is reachable at the same address. Rediscover the kettle if its address changes.

## Help and appearance

**Как подключить** (How to connect) covers Wi-Fi setup, getting a link from IQ Home, and checking the connection. The **Тема** (Theme) menu offers dark, light, and gray themes. Your choice is saved between launches. **О программе** (About) shows the app version, links to the author's profile, and protocol references.

## Compatibility

The catalog covers 62 device types, including revisions of PWK 1725CGLD, 1712CGLD, 1775CGLD, 1755CAD, 1823CGLD, and 1841CGLD. Syncleo advertisements identify the device type, so kettles with the same model name may have different capabilities. See [profiles.json](profiles.json) for device types, modes, ranges, and options.

- 60 profiles include control commands based on IQ Home model metadata. **PWK 1725CGLD, device type 86, firmware 2.30** has been tested on hardware. The other types still need hardware testing.
- Types 36 and 37, and unknown types, open in read-only mode if the kettle advertises a compatible Syncleo service and accepts the token.
- Available features depend on the profile and can include boiling, heating, keeping the water warm, IQ boiling, backlight, night light, sound, and child lock. Native kettle schedules and calibration have not been verified.
- Closing the window sends the app to the system tray. Local schedules run for the **selected kettle** while Polaris Desk is running, Windows is awake, and the kettle is reachable. Missed runs are skipped.

## Protocol references

- [Syncleo](https://github.com/samoswall/Syncleo)
- [polaris_pwk_1725cgld](https://github.com/gch1p/polaris_pwk_1725cgld)

The profile catalog contains model identifiers and numeric mode parameters. The IQ Home app and its assets are not included.
