# Wemo RTOS schedule probe

A troubleshooting tool for [issue 43](https://github.com/qrussell/wemo-ops-center/issues/43). Wemo plugs with RTOS firmware (4.00.x, for example the WSP080 Mini) keep and run schedules that the old Wemo app stored on them. But nobody has found a local way to read those schedules or change them. This tool asks the plug every question we can think of and records exactly what goes over the network, so we can see whether a local route exists.

It is **not part of Wemo Ops Center** and is not needed to use it.

## Run it

**Windows:** unzip `rtos_probe-windows.zip`, open the `rtos_probe` folder and double-click `rtos_probe.exe`. It looks for Wemo devices on your network, probes each one read-only, then waits for Enter before it closes. To probe specific plugs, open a Command Prompt in that folder and run:

```
rtos_probe.exe 192.168.1.50 192.168.1.51
```

**macOS:** unzip `rtos_probe-macos-apple-silicon.zip` (M1 or newer) or `rtos_probe-macos-intel.zip`. The program isn't signed, so macOS blocks it at first: in Terminal, run `xattr -dr com.apple.quarantine rtos_probe`, then `./rtos_probe/rtos_probe`. The Python script below avoids this.

**Linux (x86-64):** `tar xzf rtos_probe-linux-x86_64.tar.gz`, then `./rtos_probe/rtos_probe`.

**Any system with Python 3.8 or newer:** `python rtos_probe.py`, or `python rtos_probe.py 192.168.1.50`. It needs nothing beyond Python itself.

Add `--verbose` to print every request and reply in full on screen.

## What it does

**Read-only (the default) changes nothing on the plug.** It:

1. saves the plug's description (`setup.xml`) and the list of actions each of its services offers;
2. calls the read actions the plug advertises: `GetRulesDBPath`, `GetSimulatedRuleData`, firmware, meta and registration status;
3. asks for read actions the plug does *not* advertise, such as `FetchRules` and `GetWeeklyCalendar`. The answer "401 Invalid Action" means the action isn't there. Any other answer is a lead;
4. asks for a rules file at the web addresses where one could be.

**`--write-tests` (optional) can change or clear the schedules stored on the plug.** It tries several schedule upload formats, one at a time, and waits for the plug to answer again before each one (an upload can leave the plug's web server busy for over a minute). It records each reply and ends with a summary. Use it only on a plug that has been factory reset and has no schedules you want to keep. It asks you to type `YES` first.

## What to send back

The tool creates a folder `rtos-probe-<date>-<time>` next to itself, and a `.zip` of that folder:

- `report.txt` is a summary of every question and the plug's answer;
- `network.log` holds every request sent to the plug and every reply, in full, with timings.

The plug's serial number, MAC address, HomeKit code and setup payload (`X-HM://`), device ID and cloud tokens are masked in both files. Please look through them anyway, then attach the `.zip` to issue 43. Say which plug was which: firmware version, and whether it was factory reset or set up with the Wemo app.
