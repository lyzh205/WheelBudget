# WheelBudget

**Installing on D: but running out of space on C:?** Your Python environment and the uv cache can live on different drives. WheelBudget checks both before you install and shows whether moving the cache would help.

[**Try the live demo**](https://lyzh205.github.io/WheelBudget/?lang=en) · [Download the portable app](https://github.com/lyzh205/WheelBudget/releases/latest/download/wheelbudget.pyz) · [简体中文](README.zh-CN.md) · [Measurements](docs/measurements.md)

[![The Windows wheels for PyTorch 2.8 and NumPy 2.2.6 total 242.49 MiB compressed and 1.23 GiB unpacked. Open the interactive example.](docs/wheelbudget.png)](https://lyzh205.github.io/WheelBudget/?lang=en)

In the [two-drive example](https://lyzh205.github.io/WheelBudget/?lang=en), D: has 8 GiB free, yet the cache on C: is **495.74 MiB short**. Select **On target drive** to see the same install fit. The wheel sizes are measured and the free space is simulated.

## Try it with Python 3.11+

Download [wheelbudget.pyz](https://github.com/lyzh205/WheelBudget/releases/latest/download/wheelbudget.pyz) and run the offline example in the download directory. The app bundles its Python dependency. [All downloads and checksums](https://github.com/lyzh205/WheelBudget/releases/latest)

~~~sh
python wheelbudget.pyz --demo --html demo.html
~~~

To check a public GitHub project, give WheelBudget its URL. This example needs [uv](https://docs.astral.sh/uv/) to read the repository's `uv.lock`. Open `report.html` to compare the cache and installation drives on your machine.

~~~sh
python wheelbudget.pyz https://github.com/openai/openai-agents-python --html report.html
~~~

WheelBudget reads wheel ZIP directories with HTTP range requests. For the two wheels above, it read **1.16 MiB** of wheel data. The [measurement notes](docs/measurements.md) cover the requests counted, cross-drive installs and two real project scans.

### Install from source

From the repository root, run

~~~sh
python -m pip install .
wheelbudget --demo
wheelbudget /path/to/project --html report.html
~~~

With uv installed, you can also run `uv run wheelbudget --demo` from the checkout. Open `docs/index.html` locally for the offline interactive example.

## Supported inputs

| Input | What the scan covers |
| --- | --- |
| A public GitHub repository URL | Reads root manifests at one commit. Use --ref for a tag or SHA. The --target and --cache-dir options describe the local machine. |
| A directory with uv.lock, or uv.lock itself | Frozen runtime dependencies. WheelBudget asks your installed uv to export the lock offline. Project builds and default dependency groups are excluded. Include an optional extra with --extra NAME. |
| A PEP 751 pylock.toml file | Wheels selected by its Python, platform, extras and default-group markers for the running interpreter. |
| A plain requirements.txt or .in file with --resolve | uv resolves direct and transitive binary dependencies for the running Python. Accepts package names, versions, extras and environment markers. |
| A .whl file, HTTPS wheel URL, or --pypi NAME==VERSION | The specified wheel only. Use a lock to cover dependencies. |

~~~sh
wheelbudget . --html report.html
wheelbudget . --cache-dir D:/AI/cache --target D:/AI/project/.venv
wheelbudget . --warm --json
wheelbudget requirements.txt --resolve --html report.html
wheelbudget --pypi torch==2.8.0
~~~

The paths identify the planned install location. Run WheelBudget with the Python version and architecture you intend to install for. Scanning a lock reads filesystem capacity, resolves matching wheel tags, and inspects ZIP directories. Creating an HTML report writes the requested file. The uv export helper may initialize its own cache metadata.

Online requirements resolution is optional. It contacts your configured package indexes and may fetch an archive if the index lacks separate distribution metadata. The reported range bytes cover the subsequent measurement of successful wheels. Use a frozen lock to skip dependency resolution. For nested requirements, editable packages, URLs or pip option lines, supply an exported lock.

GitHub mode uses public endpoints without credentials. It checks pylock.toml, uv.lock, then requirements.txt at the repository root. PyPI and PyTorch distribution hosts are supported in this mode. Other artifact hosts and workspace-only wheels are reported as unknown. For private repositories, subdirectories or custom indexes, use a trusted local checkout. With a public input, the default planned environment is .venv in your current directory.

## Read the result

[![WheelBudget report showing a cache-drive shortage and enough room on the install drive](docs/preview.png)](https://lyzh205.github.io/WheelBudget/?lang=en)

- **Payload** counts the expanded files expected on each filesystem. For a cold cache it includes the extracted wheels. A target on a different filesystem needs its own copy. On the same filesystem the default model assumes sharing. Use --link-mode copy when copying is required.
- **Allowance** also budgets for same-filesystem copy fallback, all compressed archives potentially coexisting, and 256 MiB of headroom per filesystem with planned writes. Change that margin with --reserve-mib. Compressed staging follows the cache unless you set --staging DIR.
- **Warm** assumes every selected wheel is already cached and the environment is new. The interactive report compares this assumption with an empty cache.
- **Unknown** lists source builds, incompatible wheels and servers that refused range reads. The known subtotal remains visible. Model weights, external installers, compiler output, interpreter downloads and activity from other processes are outside the calculation.

The allowance is a planning scenario. Actual peak allocation depends on the installer, filesystem and concurrent writes. A positive result on a lock covers the selected binary dependencies. Full wheel hash verification belongs to the installation step.

| Exit | Meaning |
| ---: | --- |
| 0 | Budget fits, or the offline demo completed. |
| 1 | A known payload exceeds free space, including when there are additional unknowns. |
| 2 | Input error or an incomplete estimate. |
| 3 | Payload fits but the planning allowance does not. |

The JSON output includes a schema version, raw bytes, wheel measurements, unknowns and four comparable scenarios. The HTML report is self-contained and can be opened offline. It includes wheel names and filesystem labels, so review it before sharing.

## Development

~~~sh
python -m pip install .
python -m unittest discover -s tests
python scripts/build_portable.py
~~~

Standard-library ZIP, HTTP and filesystem APIs handle measurement. The only Python runtime dependency is PyPA's **packaging** for wheel tags, specifiers and environment markers.

MIT licensed. [License](LICENSE)
