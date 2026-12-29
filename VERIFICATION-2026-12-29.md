# DragonForge OS — contributor verification checkpoint

29 December 2026 (AEDT).

**Pinned published commit:** [a9bb83e8911f775799cef48c1d0cf1c04dc0c25c](https://github.com/HenricHuntsman/DragonForge-OS/tree/a9bb83e8911f775799cef48c1d0cf1c04dc0c25c).

This is a documentation-only checkpoint for the exact published contributor commit. It records a repeat of the offline fixtures on 29 December in an isolated Debian 13 workspace (Python 3.12.16 and OpenSSL 3.5.10); it is neither a new source release nor a physical-device result.

The verification kit independently checked each retrieved Git blob and the published SHA-256 entries; it checked the complete pinned file inventory, including the checksum file itself, both before and after executing disposable copies. The tested WIM/VM/driver or live workstation environment was not modified. The public contributor-tree inventory and checksum files refer to the pinned 26 December source revision, not this later documentation commit.

The same test argv and working directories as the published workflow were used. The local adaptation omitted remote checkout, used a five-minute per-suite deadline (rather than CI's five-minute job deadline), and added an existing Bash version probe. No dependency installation or GPU/VM stress test was run. The reporting harness also passed 25 independent mocked/negative-case tests across both projects; these are not contributor-suite test counts.

## Results

| Exact offline step | Ran | Passed | Exit |
|---|---:|---:|---:|
| `cd alpha004 && python3 -B -m unittest -v test_alpha004 test_fix06` | 38 | 38 | 0 |

Source integrity: 17/17 pinned files, including 16 entries in SHA256SUMS plus the checksum manifest itself. The 38 passes repeat the 26 December offline fixture count; they are not 38 newly added tests.

The suite exercises actual OpenSSL signatures using disposable test keys, Bash syntax checks and mocked QEMU/guestfish operations. It does not boot a VM or mount, resize or modify a real guest filesystem.

## Separate evidence

- [Hosted Actions run 51893576906](https://github.com/HenricHuntsman/DragonForge-OS/actions/runs/51893576906): completed with failure; connector still returns null step and job-log fields. Cause unconfirmed.
- Fedora desktop native fixture execution: not verified in this repeat.
- Steam Deck native fixture execution: not verified in this repeat.
- Live VM boot, two-boot persistence, real filesystem resize, update/rollback, and physical Steam Deck installation: not verified by these fixtures.

## Next gates

Reproduce the same command as a non-root user on each intended Linux host with existing Python, Bash and OpenSSL supporting Ed25519; record the observed count, exit code and source integrity. Treat a real disposable guest boot and rollback as a later, separate acceptance gate.

No source, license, workflow or historical release checksum has been changed in this documentation checkpoint.
