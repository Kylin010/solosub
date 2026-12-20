"""Create an isolated self-signed Windows CEP build and verify its signature.

Never bundle this tool, the signing credential or developer local.json.
"""

from __future__ import annotations

import argparse
import hashlib
import secrets
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import ZipFile

# Adobe-CEP/CEP-Resources, revision 5fd8f99eb0c53f8facff8179c031bfdb837fdb4d.
SIGNER_SHA = "ffc2223167225ce61d024eb463fc5ad1a1be16133f99ef334a646f7311916c98"
FILES = ("CSXS/manifest.xml", "index.html", "panel.css", "panel.js", "host.jsx")
ROOT = Path(__file__).resolve().parents[1]


def sign(tool, output):
    if hashlib.sha256(tool.read_bytes()).hexdigest() != SIGNER_SHA:
        raise ValueError("Expected Adobe ZXPSignCmd 4.1.3 x64.")
    with tempfile.TemporaryDirectory(prefix="solosub-cep-") as temp:
        base = Path(temp)
        source = base / "panel"
        for name in FILES:
            path = source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / "integrations" / "premiere" / "cep" / name, path)
        password = secrets.token_hex(24)

        def run(*args):
            result = subprocess.run(
                [str(tool), *args],
                cwd=base,
                timeout=80,
                capture_output=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
            report = (
                (result.stdout + result.stderr)
                .decode("utf8", "replace")
                .replace(password, "[redacted]")
            )
            if result.returncode:
                raise RuntimeError(
                    f"CEP {args[0]} failed ({result.returncode}) {report[:190]}"
                )
            return report

        run(
            "-selfSignedCert",
            "CN",
            "solosub",
            "solosub",
            "solosub CEP",
            password,
            "local.p12",
            "-validityDays",
            "1825",
        )
        run("-sign", "panel", "solosub.zxp", "local.p12", password)
        print(run("-verify", "solosub.zxp").strip())
        with ZipFile(base / "solosub.zxp") as z:
            assert {f.filename for f in z.infolist() if not f.is_dir()} == set(
                FILES
            ) | {"META-INF/signatures.xml", "mimetype"}
            for name in FILES:
                assert z.read(name) == (source / name).read_bytes()
            z.extractall(base / "panel-installed")
        print(run("-verify", "panel-installed").strip())
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(base / "solosub.zxp", output)
        print("ZXP", hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("tool", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    sign(args.tool.resolve(), args.output.resolve())
