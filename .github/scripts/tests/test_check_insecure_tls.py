import runpy
from io import BytesIO, TextIOWrapper
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

checker = runpy.run_path(str(Path(__file__).resolve().parents[1] / "check_insecure_tls.py"))
findings = checker["findings"]


def test_unexplained_verification_disable_is_refused() -> None:
    for assignment in (
        "context.check_hostname = False",
        "context.verify_mode = ssl.CERT_NONE",
        "context.verify_mode = ssl.VerifyMode.CERT_NONE",
        "context.verify_mode = CERT_NONE",
        "context.verify_mode = 'CERT_NONE'",
        "context.verify_mode = 'NONE'",
        "context.check_hostname: bool = False",
        "context.check_hostname = True if verify else False",
        "context.check_hostname, context.verify_mode = False, ssl.CERT_NONE",
    ):
        assert findings(assignment) == [1], assignment


def test_ssl_import_alias_is_refused() -> None:
    for module_import, value in (
        ("from ssl import CERT_NONE as off", "off"),
        ("import ssl as tls", "tls.CERT_NONE"),
        ("from ssl import VerifyMode as Mode", "Mode.CERT_NONE"),
    ):
        assert findings(f"{module_import}\ncontext.verify_mode = {value}") == [2], value


def test_reason_must_explain_the_exception() -> None:
    for reason in ("", "Q123", "https://example.test/decision"):
        assert findings(f"# insecure-tls: {reason}\ncontext.check_hostname = False") == [2], reason


def test_one_reason_covers_adjacent_context_assignments() -> None:
    assert (
        findings(
            "# insecure-tls: Private vendor database compatibility.\n"
            "context.check_hostname = False\n"
            "context.verify_mode = ssl.CERT_NONE\n"
        )
        == []
    )


def test_reason_cannot_carry_to_a_different_context() -> None:
    assert findings(
        "# insecure-tls: Private vendor database compatibility.\n"
        "first.check_hostname = False\n"
        "first.verify_mode = ssl.CERT_NONE\n"
        "second.check_hostname = False\n"
        "second.verify_mode = ssl.CERT_NONE\n"
    ) == [4, 5]
    assert findings(
        "# insecure-tls: Private vendor database compatibility.\nfirst.check_hostname = False\nsecond.verify_mode = ssl.CERT_NONE\n"
    ) == [3]


def test_annotation_stops_at_an_intervening_statement() -> None:
    assert findings(
        "# insecure-tls: Private vendor database compatibility.\n"
        "first.check_hostname = False\n"
        "second = ssl.create_default_context()\n"
        "second.verify_mode = ssl.CERT_NONE\n"
    ) == [4]


def test_unreadable_tracked_file_fails_the_gate() -> None:
    with TemporaryDirectory() as directory:
        missing = Path(directory) / "missing.py"
        with TextIOWrapper(BytesIO(missing.as_posix().encode() + b"\0")) as stdin, patch("sys.stdin", stdin):
            assert checker["main"]() != 0
