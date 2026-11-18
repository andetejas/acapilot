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


PUBLIC_ROOT_HINTS = ("digicert", "globalsign", "microsoft", "baltimore", "isrg", "let's encrypt", "amazon",
                     "sectigo", "comodo", "usertrust", "godaddy", "entrust", "verisign", "starfield", "certum",
                     "buypass", "identrust", "geotrust", "thawte", "google trust", "gts root", "d-trust",
                     "swisssign", "telia", "actalis", "hellenic", "quovadis", "ssl.com", "trustwave",
                     "network solutions", "affirmtrust", "secom", "harica", "e-tugra", "atos", "izenpe",
                     "certigna", "camerfirma", "autoridad", "ca disig", "tubitak", "chunghwa", "taiwan",
                     "emsign", "trustcor", "netlock", "krajowa", "ancert", "oiste", "accv", "ec-acc")


def private_ca_subjects(path: str | os.PathLike) -> list[str] | None:
    """Subjects in a PEM bundle that do not look like a well-known public root; None when it cannot be told."""
    try:
        import ssl
        pem = Path(path).read_text(encoding="ascii", errors="replace")
        subjects = []
        for block in pem.split("-----END CERTIFICATE-----"):
            if "-----BEGIN CERTIFICATE-----" not in block:
                continue
            der = ssl.PEM_cert_to_DER_cert(block[block.index("-----BEGIN CERTIFICATE-----"):]
                                           + "-----END CERTIFICATE-----\n")
            subjects.append(_subject_text(der))
    except Exception:
        return None
    if not subjects or not any(subjects):
        return None
    return [s for s in subjects if s and not any(h in s.lower() for h in PUBLIC_ROOT_HINTS)]


def _subject_text(der: bytes) -> str:
    try:
        from cryptography import x509
        cert = x509.load_der_x509_certificate(der)
        return cert.subject.rfc4514_string()
    except Exception:
        return ""


PROBE_URL = "https://management.azure.com/"


def probe_https(url: str, bundle: str | None = None) -> None:
    """Verified HTTPS request; any HTTP status is success. bundle=None uses the OS store (truststore)."""
    import requests
    session = requests.Session()
    if bundle:
        session.verify = bundle
    else:
        import ssl

        import truststore
        from requests.adapters import HTTPAdapter

        context = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

        class _Adapter(HTTPAdapter):
            def init_poolmanager(self, *args, **kwargs):
                kwargs["ssl_context"] = context
                super().init_poolmanager(*args, **kwargs)

            def proxy_manager_for(self, *args, **kwargs):
                kwargs["ssl_context"] = context
                return super().proxy_manager_for(*args, **kwargs)
        session.mount("https://", _Adapter())
    session.get(url, timeout=(5, 10), stream=True).close()


def fix_certs(*, check_only: bool = False, output: str | None = None, config_path: str | None = None,
              system: str | None = None, exporter=export_windows_ca_bundle, prober=probe_https,
              out=print) -> int:
    """Make the az CLI trust the CAs Windows already trusts. Never turns certificate verification off."""
    import platform

    from . import config as config_mod
    system = system or platform.system()
    if system != "Windows":
        out("This is not Windows: acapilot already uses the operating system's certificate store.")
        out("If the az CLI still reports a certificate error, ask IT for the company CA as a PEM file and set\n"
            "  ca_bundle = '/path/to/company-ca.pem'\nin your acapilot config (acapilot --write-config shows "
            "where it lives).")
        out("Certificate verification stays ON.")
        return 0

    def test(label: str, bundle: str | None) -> bool:
        try:
            prober(PROBE_URL, bundle)
        except Exception as exc:
            out(f"  {label}: FAILED ({str(exc)[:160]})")
            return False
        out(f"  {label}: OK")
        return True

    if check_only:
        out("Dry run (--check): nothing is exported or changed.")
        existing = Path(output).expanduser() if output else DEFAULT_PATH
        ok = test("Windows certificate store (what acapilot itself uses)", None)
        if existing.is_file():
            ok = test(f"bundle {existing} (what the az CLI uses)", str(existing)) and ok
        else:
            out(f"  No exported bundle yet at {existing}. Run: acapilot fix-certs")
            ok = False
        return 0 if ok else 1

    out("Exporting the certificates Windows trusts (Root and Intermediate stores) ...")
    try:
        path, count = exporter(output)
    except OSError as exc:
        out(f"Could not export the Windows certificates: {exc}")
        out("Nothing was changed. Ask IT for the company CA as a PEM file and set it as ca_bundle in your config.")
        return 1
    out(f"Exported {count} certificates to {path}")
    private = private_ca_subjects(path)
    if private is not None and not private:
        out("Note: the bundle contains only well-known public roots. If a company proxy re-signs HTTPS, its CA "
            "is not installed in Windows; ask IT to install it or to give you the PEM file.")
    elif private:
        out(f"Found {len(private)} certificate(s) that are not well-known public roots (such as a company proxy CA).")

    out("Testing https://management.azure.com/ with full verification:")
    bundle_ok = test("with the exported bundle (az CLI)", str(path))
    store_ok = test("with the Windows store (acapilot)", None)
    if not bundle_ok:
        out("The exported bundle did not fix it, so your config was NOT changed.")
        out("Ask IT which CA your network proxy uses and for its PEM file, then set ca_bundle to that file.")
        out("Certificate verification stays ON.")
        return 1
    config_file = config_mod.set_value("ca_bundle", str(path), config_path)
    out(f"Done. Wrote  ca_bundle = '{path}'  to {config_file}")
    out("The az CLI started by acapilot now trusts the same certificates as Windows.")
    out(f"To undo: delete the ca_bundle line in {config_file} (and the file {path}).")
    out("Certificate verification stays ON.")
    if not store_ok:
        out("Warning: the Windows store itself failed the test, so acapilot's own requests may still fail.")
    return 0
