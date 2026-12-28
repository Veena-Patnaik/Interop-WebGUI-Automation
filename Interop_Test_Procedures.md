# Interop WebGUI: what is available, and the procedure for the 20 test cases

Written 2026-11-19 from a look through the WebGUI at http://192.168.10.6:5454 (read-only: I opened pages and dialogs but did not run any action). Items marked **(not verified)** are things I could not confirm without running the action. Observed behaviour marked **(18 Nov)** comes from the sanity run in `run_log.md`.

## 1. What the WebGUI offers

**Start:** open http://192.168.10.6:5454, type `192.168.10.6` in "Enter LANforge IP" at the top and press **Connect**. Until you do, the Device Manager is empty. Login shown: "Active User: Tester". Left icon bar (hover titles): Wi-Fi Logs, Screen Mirroring, Show/Hide Device Manager, Robot Configuration, Testing Page, Testhouse Automation, Dashboard. Menu: Manual Testing (`/interop_ui_1/`), Automation Testing, Testhouse Automation.

### Device Manager (the main page for test cases 1 to 16)
- **Cards:** one per device: name, serial/IP, OS version, Wi-Fi icon with IP and SSID, app state (for example "App Running(18)" or "App Stopped"), gear icon, and a **Select** button. A green top edge means online, red means offline (Select is greyed out). A **Realtime Throughput** and **Packet drop** view is available per device.
- **Header:** **OS TYPES** filter, **FILTERS**, a **Selected** counter by OS (`(n)::A:( ) I:( ) W:( ) L:( ) M:( )`), **+ / -**, **Select All**, **Deselect All**.
- **Action buttons:** Install App, unInstall App, **Enable Wi-Fi**, **Disable Wi-Fi**, **Forget All N/W**, **Reboot Devices**, **Start App**, **Stop App**, **Configure Wi-Fi**, Create Group, Create SSID Profile, Toggle (IoT). They act on the selected devices. With nothing selected the page shows the alert "Please Select atleast One Device to Configure WiFi".
- **Configure Wi-Fi dialog fields:** Upstream (default `eth2-192.168.215.192`), SSID, Encryption (Open, OWE, OWE-ADVANCED, wpa-personal, **wpa2-personal**, wpa2-wpa3-personal, wpa3-personal, wpa/wpa2/wpa3-enterprise), Password, EAP Method, EAP Identity, Pairwise, ieee802.11w, Private Key, ca_cert, client_cert, pk_password, pac_file, Key_management, and tick boxes Enable 802.11u, Enable PKC, roam_ft-ds, BSS Transition, Power Save, Disable_ofdma, then **Configure**. For WPA2 personal only SSID, Encryption and Password are needed; leave the rest at DEFAULT.
- **Groups and profiles:** Create Group / Modify Group (save a set of devices), Create SSID Profile / Edit SSID Profile (save SSID and security settings so they can be reused).
- **Wi-Fi Logs panel:** log type per OS. Android: Wifi Messages, ADB. Linux: Wifi Messages, Supplicant logs, Probe Messages. Windows and Mac: Wifi Messages, Probe Messages. LANforge: journalctl, lflogs. Choose a device and press Submit.
- **Screen Mirroring panel:** "Select Mobile" drop-down and a mirror screen (ws-scrcpy; width options 20/40/80/160/320). The drop-down only showed its placeholder when I looked, so the device list is **(not verified)**.

### Testing Page (test cases 17 to 20)
Top tabs hold earlier tests (currently 8, limit 10 per the earlier session). **+** adds a test. Test types: Throughput, Interoperability, Real Browser, Video Streaming, QoS, FTP, HTTP, Multicast, Ping, Mixed Traffic, RVR, YouTube Streaming, Zoom Call, Port Reset, Microsoft Teams Call. Each test has a device selector (Devices / Groups / Group, filter All / Android / Linux / Windows / Mac / Ios / IoT), its own form, a **Run Test** button, a **Stop Test** button, a live log, and a **View Report** button that stays disabled until the report is built. Results go to `/home/lanforge/local/interop-webGUI/results/<instance>/` on the server.

Forms I will use:
| Test | Fields (id prefix) |
|------|--------------------|
| Throughput (`wc_`) | instance name, duration (min), incremental steps (e.g. `1,2,5`), upstream port, station increment, traffic type (UDP/TCP), direction (Upload/Download/BiDirectional), **load type (Per Client Load / Intended Load)**, upload and download rate (Mbps), packet size (default AUTO), SSID, security, password, Wi-Fi analysis, background ping (target, interval) |
| Video Streaming (`vs_`) | instance, upstream port, **media source** (Dash, Smooth, HLS, Progressive, RTSP), **quality** (4K, 8K, 1080p, 720p, 360p), URL ("Enter Online or Offline URL"), duration (min), count, timeout (ms), URL rate, incremental, proxy, SSID/security |
| Mixed Traffic (`mt_`) | instance, Series or Parallel, duration (min), tick Ping / QoS / FTP / HTTP / Multicast. Ping: target, interval (s), duration. QoS: TOS VO/VI/BE/BK, TCP/UDP, direction, upload and download rate, duration. FTP and HTTP: file size (MB), duration. Multicast: TOS, rate, duration |
| YouTube (`yt_`) | instance, ports/devices, **resolution** (144p to 2160p), URL, duration (min) |

## 2. Before every run
1. Connect the page to `192.168.10.6`. Check that the cards are green for the devices you need. Red cards cannot be selected.
2. **Check your exclusions.** Earlier you excluded resource 1.125 and all iOS devices. Test cases 2, 10 and 12 are about iOS, so confirm that iOS is now in scope. The iOS cards (iPad9thgen, iPhone12, iPhone14) were red/"App Stopped" when I looked. On 18 Nov a Configure request was sent to iOS by mistake and the effect was never confirmed.
3. SSID `NETGEAR_wpa2`, encryption `wpa2-personal`, password `1234567890`, upstream `eth2-192.168.215.192`.
4. **Pass rule (from the earlier suite):** device is connected to the SSID, has a valid IPv4 address (not 0.0.0.0 or 169.254.x.x) and shows Active within **120 s**; reboot within **5 min**. Record a result per device.
5. Cross-check each result in three places: the card, the LANforge GUI port list, and the Wi-Fi Logs panel.

## 3. Procedures

### TC 1 to 5: apply the configuration per OS (Android, iOS, Windows, Linux, Mac)
1. Device Manager > **OS TYPES** > pick one OS (or use the Testing Page filter for that OS).
2. Press **Deselect All**, then **Select All** (it selects only the filtered OS). Confirm the **Selected** counter shows the expected count for that OS only.
3. **Configure Wi-Fi**: Upstream `eth2-192.168.215.192`, SSID `NETGEAR_wpa2`, Encryption `wpa2-personal`, Password `1234567890`. Press **Configure**.
4. Watch the cards for 120 s. Expected: each card shows `NETGEAR_wpa2`, a 192.168.215.x address and (Android) "App Running(n)".
5. Record per device: pass/fail, time to IP, RSSI, band and channel (card, Wi-Fi Logs).
- **18 Nov results:** Android 8/9 (Samsungs26 never updated), Windows 13/14, Linux 5/6, Mac 1/1; devices that start with their station down fail. Applying the configuration also restarted the Android Interop app. The password is shown in plain text.

### TC 6: configuration on all OS at once
Same as above, but **Select All** with no OS filter, then one **Configure** press. Compare the per-OS connect time with TC 1 to 5. **18 Nov:** 26/30 passed, and the connected count swung 26, 7, 21 in the first 90 s.

### TC 7: screen mirroring on all OS
1. Open the **Screen Mirroring** panel (icon bar). Choose a device in **Select Mobile**. For Android, mirroring is through the WebGUI. For Windows, Linux and Mac the earlier brief says to use the LANforge GUI (Resource Manager > the device's VNC/remote button); iOS method **(not verified)**.
2. Check that the picture is live (move something on the device), has the right orientation and resolution, and that stopping the mirror works.
- **18 Nov:** Android mirroring was blank on 9/9 devices with `WS closed: socket hang up` from port 8000; the Windows/Linux/Mac part was blocked. Check the ws-scrcpy service on the manager first.

### TC 8, 9, 11, 10, 12: stop and start the Interop app
(Test case 8 and 9 in your list are the same.)
1. Select the **Android** devices (or the **iOS** devices) > **Stop App**. Expected: the card says "App Stopped" within 10 s. Press **Stop App** again on the same devices: no error expected.
2. Select the same devices > **Start App**. Expected: "App Running(n)" within about 40 s. Repeat once.
- **18 Nov (Android):** stop 9/9; start 8/9 (Samsungs26 stayed stopped). iOS **(not verified)**.

### TC 13: reboot all devices at once
1. **Select All** (all OS), press **Reboot Devices**. There is no confirmation dialog, so double-check the selection first.
2. Poll the cards every 30 s for 5 min. Expected: all devices rejoin `NETGEAR_wpa2`, get an IP and show Active within 5 min. Android also needs "App Running", because the app does not restart by itself after a reboot.
- **18 Nov:** 20/30 passed at 5 min; connected count dipped to 5 at 76 s.

### TC 14 and 15: Wi-Fi off, then on, on all OS at once
1. **Select All** > **Disable Wi-Fi**. Expected within about 20 s: every card shows Not Connected / no IP.
2. **Select All** > **Enable Wi-Fi**. Expected within 120 s: every device is back on the SSID with an IP.
- **18 Nov:** Windows, Linux and Mac went off in about 20 s; Android (8/8) still showed connected after 90 s (disable failed or the card was stale). On enable, 24/30 came back.

### TC 16: forget all networks on Android
1. Select all Android devices > **Forget All N/W**.
2. Check in the Wi-Fi Logs (ADB) or on a device that no saved network remains, and that the cards lose the SSID.
3. Run TC 1 afterwards to put the devices back on `NETGEAR_wpa2`. **(not verified:** nothing was run for this on 18 Nov; run it late in the order.)

### TC 17: TCP download at 10 Mbps per client
1. Testing Page > **+** > **THROUGHPUT TEST**. Name it, for example `tput_10mbps_<date>`.
2. Devices: **Select All** for all OS (or the OS filter if you run per OS).
3. Fields: Traffic type **TCP**, Direction **Download**, Load type **Per Client Load**, Download rate **10**, Upload rate **0**, Packet size AUTO, Upstream `eth2`, SSID/security as above, duration 5 min (your list gives none; I suggest 5).
4. **Run Test**. Watch the live log. After the report is built, press **View Report**.
5. Pass (my suggestion, you did not give one): each client reaches at least 9 Mbps for most of the test with low drop. Record per-OS averages.
- **Capacity warning:** with about 30 clients at 10 Mbps the load is about 300 Mbps, and the AP carried only about 290 Mbps in the 5 min mixed run. Expect the last clients to miss 10 Mbps. If you want a clean per-client result, run per OS or in steps with the incremental field (`1,2,5`).
- Earlier tests with this type exist in the tabs (`tput_13hr_10mbps_nov15`, `tput_5min_default_nov18`), good for comparing.

### TC 18: video streaming with online media sources
1. Testing Page > **+** > **VIDEO STREAMING**. Name it.
2. Devices: all OS that the form allows. Media source (for example **HLS** or **Dash**), quality **1080p** (or the one you want), URL of an online stream, duration 5 min, upstream `eth2`.
3. **Run Test**, then **View Report**. Check buffering, frame rate and per-device result.
- **Before you start:** confirm the devices reach the internet through the upstream port. In the 5 min mixed run, ping to www.google.com lost 50 to 60 % on Windows, which would ruin an online-source test. Which OS the form supports is **(not verified)**.

### TC 19: mixed traffic, 5 minutes
1. Testing Page > **+** > **MIXED TRAFFIC TEST**. Name it.
2. Select all devices, **Parallel**, duration **5**. Tick **Ping, QoS, FTP, HTTP and Multicast**.
3. Set every value, do not use the defaults: Ping target `192.168.215.192`, interval 5; QoS TCP, Download, **rate 1** for VO, VI, BE and BK (the default of 10 per class means about 960 Mbps in total, more than the AP can carry); FTP and HTTP 5 MB; Multicast TOS and rate (**the multicast fields were not used on 18 Nov, so this part is untested**).
4. **Run Test**. The real run time is longer than set (the 5 min test took 7m45s because ping started 2 minutes earlier and QoS set-up took about 2 minutes).
5. Report: check each of the five sections against the WebGUI tables. Known results from the 5 min run: FTP/HTTP missing on 1.114, 1.163, 1.203, 1.209 (and the Android 1.18/1.15), and the ping interval ignored on Windows.

### TC 20: YouTube streaming
1. Testing Page > **+** > **YOUTUBE STREAMING TEST**. Name it.
2. Choose the devices, resolution (for example **1080p**), URL of the YouTube video, duration in minutes.
3. **Run Test**, then **View Report**. Check start-up time, buffering and resolution reached per device.
- Which OS can run this test, and whether the devices can reach YouTube through the lab, are **(not verified)**. Same internet check as TC 18.

## 4. Order I suggest
TC 1 to 5, TC 6, TC 8/9/11/10/12 (app control), TC 14 and 15, TC 13 (reboot), then the traffic tests TC 17, 18, 20, 19 (one at a time; the 10-test limit and the shared 290 Mbps capacity mean they should not run together), and TC 16 (forget networks) last, followed by TC 1 to reconnect. Run TC 7 (mirroring) early, because a failure there is independent of the rest.
