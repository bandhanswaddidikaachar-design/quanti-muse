# Quanti Muse License Surface (Wave 6A-LIC)

## Baseline

This repository is a hard fork of `nano-muse/nanoMuse`. Phase 1 remains **GPL-3.0-or-later**. The root `LICENSE` and upstream notices are not relicensed or removed. Any Phase-1 binary distribution must provide corresponding source, preserve applicable notices, and identify the exact source tag. No permissive claim applies to GPL-derived code.

Evidence: `LICENSE:1-18,199-203,217-227,248-264`; `pyproject.toml:5-18`; `LICENSE_REPLACEMENT_ROADMAP.md:3-12,24-28`.

## Counts from this audit

Counts are license classes observed in repository declarations/headers, not a full SPDX dependency graph.

| Subsystem | GPL-3.0/GPL-2.0 | LGPL | AGPL/SSPL/BSL | Permissive / other | Assessment |
| --- | ---: | ---: | ---: | ---: | --- |
| Root + Python (`nanomuse/`) | 2 explicit GPL-3.0-or-later declarations (root license and project metadata) | 0 | 0 | Python dependency licenses not embedded in source metadata | GPL-derived; corresponding source required |
| Web (`web/`) | 0 package dependency declarations; repository inheritance remains GPL-3.0-or-later | 0 | 0 | Lockfile contains MIT, BSD-2-Clause, BSD-3-Clause, ISC, CC0 declarations | Dependency surface appears permissive; app source remains Phase-1 GPL |
| Cloud (`cloud/`) | 0 additional explicit declarations found | 0 | 0 | No complete packaged SPDX manifest found | Treat as GPL-derived by repository inheritance |
| Android native deps | proot/ffmpeg source license text not independently verified in this pass | 2 LGPL headers/files verified (LAME `LICENSE`; talloc `talloc.c:11-26`) | 0 found | rclone license not verified; patch has no standalone license | High-risk mixed/native surface |
| Harness (`harness/`) | 0 additional declarations found | 0 | 0 | Electron/plugin package licenses not fully inventoried | Treat as GPL-derived by inheritance |

**AGPL/SSPL/BSL/NOASSERTION traps found: 0 in searched source/manifests.** This is not a substitute for a lockfile-aware SBOM scan. `web/package-lock.json` exists and records package-level licenses; the requested `web/package.json` has no license field in the inspected result. No `android/deps/*` bundled `LICENSE*` file was found for proot, ish, ffmpeg-patch, rclone-mobile, or talloc; LAME has `LICENSE` and `COPYING`.

## Per-subsystem inventory and replacement targets

| Paths / component | Current license evidence | Target | Status | Exit gate |
| --- | --- | --- | --- | --- |
| `LICENSE`, `NOTICE`, `THIRD_PARTY_NOTICES.md` | GPL-3.0-or-later and preserved upstream notices | Keep during Phase 1 | DONE (preservation only) | Exact-tag source bundle and notices verified for every binary |
| `nanomuse/`, `pyproject.toml` | GPL-3.0-or-later (`pyproject.toml:10,17`) | Clean-room `quant_runtime` in `quant-ai`, same HTTP/SSE/MCP contract | TODO | No copied implementation; contract, pytest, Sentinel and live integration suites pass |
| `web/` | Repository GPL inheritance; lockfile packages are mostly MIT/BSD/ISC/CC0 | MIT console against OpenAPI/SSE | TODO | Zero upstream UI source; Playwright responsive/a11y/CSP gates pass |
| `cloud/` | Repository GPL inheritance; no complete manifest | Apache-2.0 Quant Relay rewrite | TODO | Clean-room storage/router rewrite, contract suite, TLS staging, device relay smoke test |
| `android/src/android/`, `android/src/ios/` | OpenMinis-derived GPLv3 mobile code | Apache-2.0 greenfield shell reusing `quant-ai` mobile companion and `QuantHandsAccessibilityService.kt` | PARTIAL | Source provenance review proves no GPL-derived files; signed Android/iOS device builds pass |
| `android/deps/proot` | Bundled license file absent; license not verified | Android AVF/crosvm; otherwise user-installed separate package | TODO | No bundled copyleft binary; isolation and install/source notices verified |
| `android/deps/ish` | Bundled license file absent; license not verified | Remove; use native Android APIs | TODO | No iSH-derived code/assets in release and functional parity tests pass |
| `android/deps/ffmpeg-patch` | Patch has no standalone license | Platform codec APIs or separately audited codec package | TODO | Codec license/SBOM review and redistribution gate pass |
| `android/deps/lame-3.100` | LGPL text in `LICENSE:3,13`; `COPYING` present | Platform media encoder or separately isolated user-installed tool | TODO | No statically bundled LGPL component, or legal isolation/corresponding-source package gate passes |
| `android/deps/rclone-mobile` | No bundled license file found; Go module provenance not verified | QuantOS storage adapter using Apache-2.0/verified-permissive client | TODO | Go dependency SBOM has no disallowed license and storage integration passes |
| `android/deps/talloc` | LGPL-3-or-later header in `talloc.c:11-26`; no bundled license file | Kotlin/NDK memory primitives or permissive replacement | TODO | Native binary scan and source/license package gate pass |
| `harness/` | Repository GPL inheritance; plugin package inventory incomplete | MIT/Apache-2.0 Quant Desktop wrapper | TODO | Clean-room plugin/shell, signed OS smoke tests, binary notices audited |

## Permissive replacement components already present in QuantOS

- `C:\antigravity\quant-os\quant-ai\src\muse\`: clean-room MIT/Apache Quanti Muse runtime/mobile companion candidate; use only independently authored files.
- `QuantHandsAccessibilityService.kt`: Apache-2.0 mobile accessibility implementation candidate; provenance and headers must be verified before reuse.
- `quant-platform` Bifrost: Apache-2.0, digest-pinned gateway candidate.
- `quant-platform` OpenSandbox: Apache-2.0 sandbox candidate.
- Android `proot` function: prefer Android AVF/crosvm; if unavailable, keep a user-installed, separately distributed package rather than bundling it.
- iSH: remove and replace with native APIs; do not port or copy iSH implementation.
- OpenMinis-derived Android UI: greenfield Apache shell, reusing only verified clean-room QuantAI mobile companion code.

## Anti-patterns: must never ship

1. Do not change `LICENSE`, remove GPL headers, or describe GPL-derived Phase-1 code as MIT/Apache.
2. Do not copy, refactor, rename, or mechanically translate `nanomuse/`, OpenMinis, iSH, proot, or other copyleft implementation into a permissive directory.
3. Do not combine a GPL-derived module with a permissive replacement and claim the aggregate is permissive without a legal boundary review.
4. Do not bundle unverified native binaries or dependency archives without SPDX evidence, notices, and corresponding source.
5. Do not treat an API-compatible rewrite as clean-room unless provenance, independent implementation records, and contract tests are retained.
6. Do not remove tag/source correspondence requirements for Phase-1 releases.
7. Do not infer permissive licensing from a missing `LICENSE` file or from a package's transitive dependency name.
