# Interop Test Cases (revised)

## Scope

- **Operating systems:** Android, iOS (if present in Device Manager), Windows, Linux, Mac
- **Security:** WPA2-secured SSID
- **Tools:** LANforge Interop application, LANforge GUI, WebGUI
- **Excluded:** device with resource id **125**, and **all iOS devices** (no operations to be performed on iOS; TC-04a is skipped)

## Test Data

| Item | Value |
|------|-------|
| SSID | NETGEAR_wpa2 |
| Encryption | WPA2 |
| Passphrase | 1234567890 |
| LANforge manager | 192.168.10.6 (WebGUI port 5454) |

## Global Rules

- **Pass criteria:** a device passes when it connects to the SSID, gets a valid IPv4 address (not 0.0.0.0 / 169.254.x.x) and shows as Active in Device Manager within **120 s** of the action. Reboot (TC-12): within **5 min**.
- **Result granularity:** record a result per device and per OS. A case passes only if all non-excluded devices pass; list failures.
- **Excluded devices:** resource id 125 is skipped everywhere. Devices already offline / "phantom" before the suite starts are recorded as **pre-existing, not counted**.
- **Data captured on every connect:** RSSI, link rate, band, channel, association time, DHCP time (from LANforge data and device logs).
- **Report check:** after the suite, compare devices, IPs and statuses in the generated report with Device Manager, LANforge GUI and WebGUI (see TC-13).

## Execution Order

TC-01 to TC-05, TC-06, TC-07/08, TC-09/10, TC-12, TC-14 to TC-17 (negative), TC-11, then TC-01 again (recovery), then TC-13.

---

## 1. Network Configuration

| ID | Test Case | Expected Result |
|----|-----------|-----------------|
| TC-01 | Apply the configuration to **all Android devices** to connect to the WPA2 SSID | Every Android device meets the pass criteria |
| TC-02 | Apply the configuration to **all Windows devices** | Every Windows device meets the pass criteria |
| TC-03 | Apply the configuration to **all Linux devices** | Every Linux device meets the pass criteria |
| TC-04 | Apply the configuration to **all Mac devices** | Every Mac device meets the pass criteria |
| TC-04a | Apply the configuration to **all iOS devices** (if in scope) | Every iOS device meets the pass criteria |
| TC-05 | Apply the configuration **simultaneously** to all supported OS devices | All devices meet the pass criteria. Compare per-OS connect time against TC-01 to TC-04 and flag any large increase |

## 2. Screen Mirroring

| ID | Test Case | Access Method | Expected Result |
|----|-----------|---------------|-----------------|
| TC-06 | Screen mirroring on devices of all supported OS | **Android:** WebGUI; **Windows, Linux, Mac:** LANforge GUI | Mirrored screen is live (updates), not distorted, correct orientation/resolution; stopping mirroring works |

## 3. Interop Application Control (Android)

| ID | Test Case | Expected Result |
|----|-----------|-----------------|
| TC-07 | Stop the Interop application on Android devices (also repeat when already stopped) | App stops on every device; repeat gives no error |
| TC-08 | Start the Interop application on Android devices (also repeat when already started) | App starts on every device; repeat gives no error |

## 4. Wi-Fi Control (All Operating Systems)

| ID | Test Case | Expected Result |
|----|-----------|-----------------|
| TC-09 | Disable Wi-Fi **simultaneously** on all supported OS devices | Wi-Fi disabled on every device; status shown correctly in UI |
| TC-10 | Enable Wi-Fi **simultaneously** on all supported OS devices | Wi-Fi enabled and every device **reconnects to the SSID with an IP** within 120 s |

## 5. Device Reboot

| ID | Test Case | Expected Result |
|----|-----------|-----------------|
| TC-12 | Reboot all supported OS devices **simultaneously** | All devices come back automatically, **rejoin the SSID, get an IP and show Active** within 5 min. No manual intervention |

## 6. Negative / Edge Cases

| ID | Test Case | Expected Result |
|----|-----------|-----------------|
| TC-14 | Apply config with a **wrong WPA2 passphrase** | Devices fail to connect; GUI/report show a clear failure, no hang |
| TC-15 | Apply config to a mix of online and offline devices | Online devices succeed; offline ones reported clearly, no impact on others |
| TC-16 | Apply config while Wi-Fi is off on the device | Wi-Fi is turned on and device connects, or a clear error is shown |
| TC-17 | Confirm excluded device (resource 125) is untouched by every action | No config, reboot or Wi-Fi change is applied to it |

## 7. Network Management (Android)

| ID | Test Case | Expected Result |
|----|-----------|-----------------|
| TC-11 | Forget all saved networks on Android devices (run late; follow with TC-01 recovery) | No saved networks remain on any Android device; TC-01 afterwards reconnects them |

## 8. Reporting

| ID | Test Case | Expected Result |
|----|-----------|-----------------|
| TC-13 | Compare generated report with Device Manager, LANforge GUI and WebGUI | Devices, IPs, statuses and counts match exactly; mismatches logged as issues |

---

## Summary

| Category | Test Cases |
|----------|-----------|
| Network Configuration | TC-01 to TC-05 (+ TC-04a) |
| Screen Mirroring | TC-06 |
| Interop Application Control | TC-07, TC-08 |
| Wi-Fi Control | TC-09, TC-10 |
| Device Reboot | TC-12 |
| Negative / Edge | TC-14 to TC-17 |
| Network Management | TC-11 |
| Reporting | TC-13 |
| **Total** | **18** |
