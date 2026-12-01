"""Pre-delivery secret scan: real OAuth tokens, JWTs, Google API keys, unmasked emails and private keys.

Scans every text file of the project (including logs/, data/ and the SQLite DB as bytes). Exit code 1 if anything
is found. Known synthetic test values (forged tokens used by the 401/403 tests) are allow-listed explicitly.
"""

from __future__ import annotations

from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", ".pytest_cache", "node_modules"}
PATTERNS = {
    "google_oauth_access_token": re.compile(rb"ya29\.[A-Za-z0-9_\-.]{20,}"),
    "jwt": re.compile(rb"eyJ[A-Za-z0-9_\-]{10,}\.eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),
    "google_api_key": re.compile(rb"AIza[0-9A-Za-z_\-]{30,}"),
    "private_key": re.compile(rb"-----BEGIN (RSA |EC )?PRIVATE KEY-----"),
    "unmasked_email": re.compile(rb"(?<![\w*])[A-Za-z0-9._%+-]{3,}@(?!dominio)[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
}
ALLOWED = {b"ya29.forged-invalid-google-oauth-token", b"ya29.forged-invalid-oauth-token", b"noreply@anthropic.com"}
BINARY_EXT = {".pyc", ".pyo", ".exe", ".dll"}


def main() -> int:
    findings: list[str] = []
    temp_binaries: list[str] = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.relative_to(ROOT).parts):
            if path.is_file() and path.suffix in BINARY_EXT:
                temp_binaries.append(str(path.relative_to(ROOT)))
            continue
        if path.suffix == ".pdf" or path.name == "scan_secrets.py":
            continue
        data = path.read_bytes()
        for name, pattern in PATTERNS.items():
            for match in pattern.findall(data) if name != "private_key" else ([b"x"] if pattern.search(data) else []):
                value = match if isinstance(match, bytes) else b""
                if value in ALLOWED:
                    continue
                findings.append(f"{path.relative_to(ROOT)}: {name}: {value[:12].decode(errors='replace')}…")
    print(f"Archivos binarios temporales (ignorados por .gitignore, no entregar): {len(temp_binaries)}")
    if findings:
        print("SECRETOS / DATOS SENSIBLES ENCONTRADOS:")
        for f in sorted(set(findings)):
            print("  -", f)
        return 1
    print("Escaneo de secretos: 0 credenciales expuestas, 0 correos sin enmascarar.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
