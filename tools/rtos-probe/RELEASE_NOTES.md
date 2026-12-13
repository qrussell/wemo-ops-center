**Temporary troubleshooting build, not a Wemo Ops Center release.** It will be removed when [issue 43](https://github.com/qrussell/wemo-ops-center/issues/43) is settled. The app's update check ignores it.

This is a probe for Wemo plugs on RTOS firmware (4.00.x, for example the WSP080 Mini). It looks for a local way to read or change the schedules stored on the plug, and logs every request and reply on the network so we can see exactly how the plug answers.

- **Windows:** download `rtos_probe-windows.zip`, unzip it, and run `rtos_probe\rtos_probe.exe`.
- **macOS:** `rtos_probe-macos-apple-silicon.zip` or `rtos_probe-macos-intel.zip` (unsigned; see `README.md`).
- **Linux x86-64:** `rtos_probe-linux-x86_64.tar.gz`.
- **Python 3.8+ (any system):** download `rtos_probe.py` and run `python rtos_probe.py`.

By default it only reads and changes nothing on the plug. `--write-tests` tries schedule uploads, which can change or clear the plug's stored schedules, so use it only on a factory-reset plug. See `README.md` for details and for what to send back.

Results are saved to a folder and a `.zip` next to the program. Serial number, MAC address, HomeKit code, HomeKit setup payload (`X-HM://`) and tokens are masked. Please attach the `.zip` to issue 43.

**Changes in probe 3:** masks the HomeKit setup payload (`X-HM://…`), which probe 2 left in its results. `--write-tests` no longer sends empty uploads (they hung the plug's web server), waits for the plug to answer before each upload, and only tries the formats probe 2 never got to the plug. Please don't share results from probe 2 publicly.

Each build is tested against a simulated WSP080 (built from a recorded description of a real one), not against real hardware. Made with AI assistance (Claude Code).
