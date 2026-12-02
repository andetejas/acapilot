# Third-party notices

acapilot itself is MIT licensed (see [LICENSE](LICENSE)). The Windows `acapilot.exe` and the zip are built with
PyInstaller and bundle the Python runtime and the libraries below. Each keeps its own licence; the full texts ship with
the packages on PyPI and in each project's repository. The exact versions in a release are listed in its CycloneDX
SBOM (`acapilot-<version>-sbom.cdx.json`) attached to the GitHub Release.

| Component | Licence |
| --- | --- |
| Python (CPython) | PSF License 2.0 |
| Textual, Rich, markdown-it-py, mdurl, platformdirs, tomli | MIT |
| Pygments | BSD-2-Clause |
| requests, urllib3, charset-normalizer, idna | Apache-2.0 / MIT / MIT / BSD-3-Clause |
| certifi | MPL-2.0 (source: <https://github.com/certifi/python-certifi>) |
| truststore | MIT |
| azure-identity, azure-core | MIT |
| msal, msal-extensions, PyJWT | MIT |
| cryptography, cffi, pycparser | Apache-2.0 OR BSD-3-Clause / MIT / BSD-3-Clause |
| typing-extensions | PSF License 2.0 |
| PyInstaller (build tool and bootloader) | GPL-2.0-or-later with the PyInstaller bootloader exception, which allows use in programs under any licence |
| pathspec (build tool only) | MPL-2.0 |

MPL-2.0 components (certifi, pathspec) are used unmodified. Their source is available at the links above.

To list the exact licences in your environment: `pip install pip-licenses && pip-licenses --format=markdown`.

acapilot is an independent open-source project. It is not made, endorsed or supported by Microsoft. "Azure" and
"Microsoft" are trademarks of Microsoft Corporation, used here only to say what the tool works with.
