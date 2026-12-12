# Measurements

These checks ran on Windows x64 with CPython 3.11.15 and uv 0.11.32 on December 12, 2026. MiB and GiB are binary units. Free-space samples are machine- and workload-dependent.

## Would moving the cache actually help?

A disposable fixture wheel contains a 12 MiB data file. The compressed wheel is 1,061,629 bytes and its entries expand to 12,583,443 bytes. Three real uv installs used fresh target environments. We inspected the cache and installed file identities and also sampled available disk space during each install.

| Cache and environment | Additional copies of the 12 MiB file | Sampled peak drop in available space |
| --- | ---: | --- |
| Empty cache, same filesystem | 1 | 12.02 MiB on that filesystem |
| Populated cache, same filesystem | 0 | 0.27 MiB on that filesystem |
| Empty cache, separate filesystems | 2 | 12.07 MiB on the cache volume and 12.01 MiB on the target |

The cache and installed file shared an identity in the first two runs. They had separate identities across volumes. The small additional allocation includes installer bookkeeping and possible background writes. The experiment checks an existing local wheel and a fresh environment. An HTTP download, different link mode, filesystem compression or parallel installers can change the peak.

Reproduce with **python scripts/calibrate.py**. To include a second filesystem, pass an existing writable directory there, for example **python scripts/calibrate.py --other-root D:/**. The calibration creates and removes its own temporary environments and fixture. No network or model is required.

## What can be measured before downloading?

| Public wheel | Compressed bytes | Expanded entry bytes | Bytes read from wheel |
| --- | ---: | ---: | ---: |
| torch 2.8.0, cp311-win_amd64 | 241,366,752 | 1,281,773,951 | 1,130,894 |
| numpy 2.2.6, cp311-win_amd64 | 12,907,455 | 43,350,894 | 90,129 |
| idna 3.10, py3-none-any | 70,442 | 350,069 | 887 |

The wheel transfers use HTTP byte ranges. Registry JSON, the lock file itself, retries and optional requirements resolution are separate from this measurement. For the small idna control, a full in-memory ZIP read matched all 13 entry names and lengths. [PyTorch files](https://pypi.org/project/torch/2.8.0/#files) · [NumPy files](https://pypi.org/project/numpy/2.2.6/#files) · [idna files](https://pypi.org/project/idna/3.10/#files)

## Real projects

The CLI took each public GitHub URL with a pinned commit and read its root lock and project metadata. These commands measured runtime dependencies for the host interpreter. A second scan from a local copy of each manifest produced the same result. Local workspace builds count as unknown.

| Pinned input | Measured wheels | Compressed / expanded | Wheel metadata fetched | Result |
| --- | ---: | ---: | ---: | --- |
| [OpenAI Agents SDK](https://github.com/openai/openai-agents-python/tree/b3a6f39247cf00cc2c8103513fe54deed0a98568) | 42 | 20.68 / 56.96 MiB | 336.28 KiB | All selected wheels measured |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk/tree/643f5e9242b1f6012ba713f0e820bca44cacb15e) | 28 | 16.65 / 42.38 MiB | 108.46 KiB | Partial, mcp-types is a local workspace project |

## Why this problem

An InvokeAI install chose K: for its environment and then failed while expanding a dependency into a cache on C:. pip users have reported the related failure mode with large AI packages and a smaller temporary filesystem. These reports document failures across projects. Estimating prevalence would require a population sample. [InvokeAI Launcher #69](https://github.com/invoke-ai/launcher/issues/69) · [pip #12868](https://github.com/pypa/pip/issues/12868) · [Stability Matrix #1262](https://github.com/LykosAI/StabilityMatrix/issues/1262)

For a dependency download-size estimate, see pip-size. For installed footprints measured in isolated environments, see pip-weigh. WheelBudget models which local filesystem receives each copy and compares those costs with the actual available bytes. [pip-size measurement scope](https://mohammadraziei.github.io/pip-size/concepts/limitations/) · [pip-weigh](https://pypi.org/project/pip-weigh/) · [uv cache location and cross-filesystem copies](https://docs.astral.sh/uv/concepts/cache/#cache-location)
