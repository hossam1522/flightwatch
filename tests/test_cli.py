from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from flightwatch import cli
from flightwatch.engine import RunResult
from flightwatch.models import Alert
from flightwatch.notify import Transport
from tests.helpers import make_fare, make_watch

CONFIG = """
[defaults]
providers = ["ryanair"]

[[watch]]
name = "Rome"
from = "MAD"
to = "FCO"
date_from = 2027-02-01
date_to = 2027-02-28
max_price = 45
"""


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.config = self.tmp / "config.toml"
        self.config.write_text(CONFIG, encoding="utf-8")

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    # -- init ---------------------------------------------------------------
    def test_healthcheck_without_a_token(self) -> None:
        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": ""}, clear=False):
            code, out, _err = self.run_cli("healthcheck")
        self.assertEqual(code, 2)
        self.assertIn("TELEGRAM_BOT_TOKEN", out)

    def test_healthcheck_ok_and_failure(self) -> None:
        from flightwatch.bot.api import TelegramError

        with patch.dict("os.environ", {"TELEGRAM_BOT_TOKEN": "123:TEST"}, clear=False):
            with patch("flightwatch.bot.api.TelegramAPI.get_me", return_value={"username": "x"}):
                code, out, _err = self.run_cli("healthcheck")
            self.assertEqual(code, 0)
            self.assertIn("@x", out)

            with patch("flightwatch.bot.api.TelegramAPI.get_me", side_effect=TelegramError("nope")):
                code, out, _err = self.run_cli("healthcheck")
            self.assertEqual(code, 1)
            self.assertIn("nope", out)

    def test_init_writes_a_usable_config(self) -> None:
        target = self.tmp / "new.toml"
        code, out, _ = self.run_cli("init", "-c", str(target))
        self.assertEqual(code, 0)
        self.assertIn("wrote", out)
        self.assertIn("[[watch]]", target.read_text(encoding="utf-8"))

    def test_init_refuses_to_overwrite(self) -> None:
        target = self.tmp / "new.toml"
        target.write_text(CONFIG, encoding="utf-8")
        code, _, err = self.run_cli("init", "-c", str(target))
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        code, _, _ = self.run_cli("init", "-c", str(target), "--force")
        self.assertEqual(code, 0)

    # -- check --------------------------------------------------------------
    def test_check_reports_alerts_and_exits_2(self) -> None:
        alert = Alert(watch=make_watch(), fare=make_fare(), reason="first")
        result = RunResult(
            started_at=datetime(2027, 1, 1, tzinfo=UTC),
            finished_at=datetime(2027, 1, 1, tzinfo=UTC),
            watches=1,
            fares_seen=3,
            alerts=[alert],
        )
        with patch("flightwatch.cli.run", return_value=result):
            code, out, _ = self.run_cli("check", "-c", str(self.config))
        self.assertEqual(code, 2)
        self.assertIn("MAD → FCO", out)
        self.assertIn("1 alert", out)

    def test_check_json_output_is_machine_readable(self) -> None:
        alert = Alert(watch=make_watch(), fare=make_fare(), reason="first")
        result = RunResult(
            started_at=datetime(2027, 1, 1, tzinfo=UTC),
            finished_at=datetime(2027, 1, 1, tzinfo=UTC),
            watches=1,
            fares_seen=3,
            alerts=[alert],
            dry_run=True,
        )
        with patch("flightwatch.cli.run", return_value=result):
            code, out, _ = self.run_cli("check", "-c", str(self.config), "--json", "--dry-run")
        payload = json.loads(out)
        self.assertEqual(code, 2)
        self.assertEqual(payload["alerts"][0]["origin"], "MAD")
        self.assertEqual(payload["alerts"][0]["price"], "39.99")
        self.assertTrue(payload["dry_run"])

    def test_check_without_alerts_exits_0(self) -> None:
        result = RunResult(
            started_at=datetime(2027, 1, 1, tzinfo=UTC),
            finished_at=datetime(2027, 1, 1, tzinfo=UTC),
            watches=1,
            fares_seen=0,
        )
        with patch("flightwatch.cli.run", return_value=result):
            code, out, _ = self.run_cli("check", "-c", str(self.config))
        self.assertEqual(code, 0)
        self.assertIn("0 alerts", out)

    def test_bad_config_exits_1_with_a_hint(self) -> None:
        code, _, err = self.run_cli("check", "-c", str(self.tmp / "missing.toml"))
        self.assertEqual(code, 1)
        self.assertIn("config error", err)

    # -- history / providers / doctor ---------------------------------------
    def test_history_on_empty_state_says_so(self) -> None:
        code, out, _ = self.run_cli("history", "-c", str(self.config))
        self.assertEqual(code, 0)
        self.assertIn("no fares recorded", out)

    def test_providers_lists_sources_and_keys(self) -> None:
        code, out, _ = self.run_cli("providers")
        self.assertEqual(code, 0)
        self.assertIn("ryanair", out)
        self.assertIn("TRAVELPAYOUTS_TOKEN", out)

    def test_doctor_is_green_with_no_channels(self) -> None:
        code, out, _ = self.run_cli("doctor", "-c", str(self.config))
        self.assertEqual(code, 0)
        self.assertIn("all good", out)
        self.assertIn("Rome", out)

    def test_doctor_flags_missing_provider_credentials(self) -> None:
        self.config.write_text(CONFIG.replace('["ryanair"]', '["travelpayouts"]'), encoding="utf-8")
        with patch.dict("os.environ", {}, clear=True):
            code, out, _ = self.run_cli("doctor", "-c", str(self.config))
        self.assertEqual(code, 1)
        self.assertIn("TRAVELPAYOUTS_TOKEN", out)

    # -- test-notify --------------------------------------------------------
    def test_test_notify_without_channels_exits_1(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            code, _, err = self.run_cli("test-notify")
        self.assertEqual(code, 1)
        self.assertIn("no channel configured", err)

    def test_test_notify_sends_a_sample(self) -> None:
        sent: list[str] = []
        with patch(
            "flightwatch.cli.build_transports", return_value=[Transport("capture", sent.append)]
        ):
            code, out, _ = self.run_cli("test-notify")
        self.assertEqual(code, 0)
        self.assertEqual(len(sent), 1)
        self.assertIn("self-test", out)
        self.assertIn("delivered: capture", out)

    def test_version_flag(self) -> None:
        out = io.StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as ctx:
            cli.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("flightwatch", out.getvalue())


if __name__ == "__main__":
    unittest.main()
