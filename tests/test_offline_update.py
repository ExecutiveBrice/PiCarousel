import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts import offline_update


@pytest.mark.parametrize("scenario", ["install", "already_installed", "tampered", "install_error"])
def test_offline_update_validates_signature_before_running_installer(tmp_path, monkeypatch, scenario):
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("OpenSSL est requis pour ce test de signature.")
    monkeypatch.setattr(offline_update, "OPENSSL", openssl)
    if not hasattr(os, "O_NOFOLLOW"):
        monkeypatch.setattr(os, "O_NOFOLLOW", 0, raising=False)
    if not hasattr(os, "O_NONBLOCK"):
        monkeypatch.setattr(os, "O_NONBLOCK", 0, raising=False)

    private = tmp_path / "private.pem"
    public = tmp_path / "public.pem"
    inbox = tmp_path / "inbox"
    status = tmp_path / "status.json"
    boot = tmp_path / "boot-id"
    deployment = tmp_path / "deployment.json"
    boot.write_text("test-boot")
    bundle = tmp_path / "bundle"
    (bundle / "scripts").mkdir(parents=True)
    (bundle / "scripts/manage.py").write_text("# test only")
    (bundle / "manifest.json").write_text("{}")
    subprocess.run([openssl, "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                    "-out", private], check=True, capture_output=True)
    subprocess.run([openssl, "pkey", "-in", private, "-pubout", "-out", public], check=True)
    offline_update.sign_bundle(bundle, private, inbox)
    monkeypatch.setattr(offline_update, "PUBLIC_KEY", public)
    monkeypatch.setattr(offline_update, "INBOX", inbox)
    monkeypatch.setattr(offline_update, "BOOT_ID", boot)
    monkeypatch.setattr(offline_update, "STATUS", status)
    monkeypatch.setattr(offline_update, "DEPLOYMENT", deployment)
    installed = {"graphics": "x11"}
    if scenario == "already_installed":
        saved = inbox.read_bytes()
        installed["package_digest"] = offline_update.verify_package(tmp_path)
        inbox.write_bytes(saved)
    if scenario == "tampered":
        with inbox.open("ab") as package:
            package.write(b"alteration")
    deployment.write_text(json.dumps(installed))

    real_run = subprocess.run
    actions = []

    def run(command, **kwargs):
        executable = command[0]
        if executable == openssl:
            return real_run(command, **kwargs)
        actions.append(executable)
        if executable == "/usr/bin/python3":
            assert Path(command[1]).read_text() == "# test only"
            assert command[2:4] == ["update", "--offline"]
            assert command[5:8] == ["--graphics", "x11", "--package-digest"]
            if scenario == "install_error":
                raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(subprocess, "run", run)
    expected = {
        "install": (0, "rebooting", None, ["/usr/bin/python3", "/usr/bin/systemctl"]),
        "already_installed": (0, "current", None, []),
        "tampered": (1, "failed", "verify", []),
        "install_error": (1, "failed", "install", ["/usr/bin/python3"]),
    }
    code = offline_update.install_package()
    result = json.loads(status.read_text())
    assert (code, result["phase"], result["error"], actions) == expected[scenario]
    assert not inbox.exists()
    assert list(tmp_path.glob("package-*")) == []
