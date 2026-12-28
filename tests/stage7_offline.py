"""Явный набор изолированных проверок. Этот файл не является точкой запуска беты."""

import argparse
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

# Не запускаем штатный discovery, нативный клиент и сценарии удержания сообщений.
BASE = (
    "test_beta.Beta.test_gate",
    "test_beta.Beta.test_isolation_and_admin",
    "test_beta.Beta.test_revocation",
    "test_beta.Beta.test_accounts",
    "test_beta.Beta.test_job_retry",
    "test_beta.Beta.test_load",
    "test_beta.Beta.test_copy_and_range",
    "test_stand.Stand.test_env_config_and_hidden_credentials",
    "test_stand.Stand.test_secrets_fail_closed_and_fallback",
    "test_stand.Stand.test_retention_approval",
    "test_stand.Stand.test_exact_origin",
    "test_stand.Stand.test_offline_tls_preflight",
    "test_diagnostics.Diagnostics.test_synthetic",
    "test_diagnostics.Diagnostics.test_only_own_with_consent",
    "test_store.Archive.test_limit",
    "test_store.Archive.test_warning_and_topup",
    "test_export.Exports.test_checked_cleanup",
    "test_export.Exports.test_corrupt_missing_stale",
    "test_export.Exports.test_quota_disk",
    "test_export.Exports.test_one_automatic_copy_per_threshold_cycle",
    "test_export.Exports.test_interrupted_plan",
    "test_retention.BetaStorage.test_one_off_interrupt_restart_confirm_and_expire",
    "test_retention.BetaStorage.test_existing_receipts_without_confirm_time",
    "test_download.Download.test_beta_tls",
    "test_download.Download.test_ticket",
    "test_download.Download.test_beta_large",
    "test_download.Download.test_real_sizes",
    "test_issued.Issued",
    "test_volume.Volume",
    "test_stars.Payments",
    "test_stage6.StageSix",
)
EXTRA = ("test_stage7", "test_stage7_recovery")


def observe():
    # Не открываем диалоги. Временная база содержит две строки самой фикстуры.
    from dataclasses import replace
    from zipfile import ZipFile

    from test_beta import SECRET, init
    from test_stage7_recovery import SyntheticRecovery

    from archive_pilot.accounts import Account
    from archive_pilot.gate import Gate, Roster
    from archive_pilot.store import Store

    sample = SyntheticRecovery()
    try:
        sample.setUp()
        roster = replace(Roster.read("roster.example.toml"), developer_mode=False)
        peer = Account(Store(sample.root / "other", 107, sample.plan))
        gate = Gate(roster, {106: sample.account, 107: peer}, SECRET)
        token = gate.login(init(106))
        try:
            gate.subject(token, 107)
            admin_with_mode_off = True
        except PermissionError:
            admin_with_mode_off = False
        with ZipFile(sample.vault.path(sample.name)) as archive:
            readable_zip = not any(item.flag_bits & 1 for item in archive.infolist())
            readable_zip = readable_zip and sample.marker.encode() in archive.read(
                "part-00001.html"
            )
        return {
            "admin_subject_with_developer_mode_off": admin_with_mode_off,
            "visible_marker_in_sqlite": sample.marker.encode() in sample.source.path.read_bytes(),
            "document_stored_as_supplied": sample.media.read_bytes() == sample.file_content,
            "server_zip_readable_without_key": readable_zip,
        }
    finally:
        sample.doCleanups()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--baseline", action="store_true", help="Только набор из версии a83f34b")
    group.add_argument("--observe", action="store_true", help="Наблюдаемые блокеры выпуска, код 2")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    os.chdir(root)
    sys.path.insert(0, str(root))
    violations = []

    def boundary(event, values):
        if event not in {"socket.connect", "socket.bind", "socket.getaddrinfo"}:
            return
        address = values[0] if event == "socket.getaddrinfo" else values[1]
        if isinstance(address, tuple):
            address = address[0]
        if address not in {"127.0.0.1", "::1"}:
            violations.append(event)
            raise RuntimeError("Разрешён только числовой адрес loopback")

    sys.addaudithook(boundary)
    for name in list(os.environ):
        if name.startswith(("PILOT_", "SPYDOR_")):
            del os.environ[name]
    os.environ["SPYDOR_LARGE"] = "1"
    with tempfile.TemporaryDirectory(prefix="stage7-only-") as home:
        for name in ("LOCALAPPDATA", "APPDATA", "XDG_DATA_HOME", "USERPROFILE", "HOME"):
            os.environ[name] = home
        with patch("archive_pilot.td.Native.__init__", side_effect=AssertionError) as native:
            if args.observe:
                findings = observe()
                if native.called or violations:
                    return 1
                print(json.dumps(findings, indent=2))
                return 2 if any(findings.values()) else 0
            tests = BASE if args.baseline else BASE + EXTRA
            suite = unittest.defaultTestLoader.loadTestsFromNames(tests)
            result = unittest.TextTestRunner(verbosity=2).run(suite)
        print(f"TDLib native calls: {native.call_count}. Non-loopback attempts: {len(violations)}.")
        if native.called or violations or result.skipped or not result.wasSuccessful():
            return 1
        print("Проверены только изолированные компоненты. Допуск к запуску не выдаётся.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
