"""Export Windows' trusted CA certificates for tools that do not use its certificate store."""
from __future__ import annotations

import base64
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

DEFAULT_PATH = Path.home() / ".acapilot" / "ca-bundle.pem"


def export_windows_ca_bundle(output: str | os.PathLike | None = None) -> tuple[Path, int]:
    """Write the current-user and local-machine ROOT/CA certificates as PEM."""
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        raise OSError("Windows PowerShell was not found.")
    script = (
        "$ErrorActionPreference = 'Stop'; "
        "$locations = @('LocalMachine','CurrentUser'); $names = @('Root','CA'); "
        "foreach ($location in $locations) { foreach ($name in $names) { "
        "$store = [System.Security.Cryptography.X509Certificates.X509Store]::new($name, $location); "
        "$store.Open([System.Security.Cryptography.X509Certificates.OpenFlags]::ReadOnly); "
        "try { foreach ($cert in $store.Certificates) { [Convert]::ToBase64String($cert.RawData) } } "
        "finally { $store.Close() } } }"
    )
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        result = subprocess.run([powershell, "-NoProfile", "-NonInteractive", "-Command", script],
                                capture_output=True, text=True, encoding="ascii", errors="replace",
                                timeout=60, stdin=subprocess.DEVNULL, **kwargs)
    except (OSError, subprocess.SubprocessError) as exc:
        raise OSError(f"Could not read Windows certificate stores: {exc}") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout or f"exit code {result.returncode}").strip()[:240]
        raise OSError(f"Could not read Windows certificate stores: {detail}")
    try:
        certificates = {base64.b64decode(line, validate=True)
                        for line in result.stdout.splitlines() if line.strip()}
    except ValueError as exc:
        raise OSError("PowerShell returned invalid certificate data.") from exc
    if not certificates:
        raise OSError("No certificates were found in the Windows ROOT and CA stores.")

    path = Path(output).expanduser() if output else DEFAULT_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(_der_to_pem(cert) for cert in sorted(certificates)) + "\n"
    fd, temporary = tempfile.mkstemp(prefix="ca-bundle-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    return path, len(certificates)


def _der_to_pem(cert: bytes) -> str:
    encoded = base64.b64encode(cert).decode("ascii")
    lines = (encoded[i:i + 64] for i in range(0, len(encoded), 64))
    return "-----BEGIN CERTIFICATE-----\n" + "\n".join(lines) + "\n-----END CERTIFICATE-----"
