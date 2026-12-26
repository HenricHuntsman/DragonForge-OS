# DragonForge OS

Independent source-only research for a persistent QEMU/KDE development VM and signed local metadata update channel. It does not include SteamOS/Valve images, firmware, vendor binaries, or a physical Steam Deck installer.

## Run offline tests (Linux, Python 3.10+ and OpenSSL with Ed25519)
```sh
cd alpha004
python3 -B -m unittest -v test_alpha004 test_fix06
```

The cryptographic signatures execute against temporary test keys; other QEMU/guestfish operations are mocked. No QEMU boot or disk mutation is required for the test suite.

## Development status
- Alpha003 Fix06: historical guest KDE and IPv4 route/DNS/HTTPS observations, not proof of a new distribution or custom update channel.
- Alpha004: candidate independent QCOW2 generations, local signed data-only release metadata, strict sequence and hash checks, staged updates and rollback. Full VM boot, two-boot persistence, actual filesystem resize, vendor update quarantine and rollback remain unverified.
- Read the source before execution. The experimental launcher expects a particular previously validated build and local disk layout. No boot image or base-image builder is included in this contributor edition; do not bypass the source-hash gate or run it on a physical device. No live installation is supported by this preview.

## Help wanted
Repeatable mocked QEMU/guestfish tests, guest filesystem safety, robust signed manifest handling and portable read-only VM diagnostics. Keep vendor update paths distinct and use disposable legally obtained guest copies. See CONTRIBUTING.md and SECURITY.md.
