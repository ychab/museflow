from collections.abc import Iterable
from unittest import mock

import pytest
import typer
from typer.testing import CliRunner

from museflow.infrastructure.config.settings.app import app_settings
from museflow.infrastructure.entrypoints.cli.options import EmailOption
from museflow.infrastructure.entrypoints.cli.options import PayerEmailOption
from museflow.infrastructure.entrypoints.cli.options import ServiceOption
from museflow.infrastructure.entrypoints.cli.options import resolve_payer_email

from tests.unit.infrastructure.entrypoints.cli.conftest import TextCleaner


@pytest.fixture
def cli_email(request: pytest.FixtureRequest) -> Iterable[str | None]:
    with mock.patch.object(app_settings, "CLI_DEFAULT_EMAIL", request.param):
        yield request.param


class TestEmailOption:
    @pytest.fixture
    def app(self) -> typer.Typer:
        email_app = typer.Typer()

        @email_app.command()
        def show(email: EmailOption) -> None:
            typer.echo(f"email={email}")

        return email_app

    @pytest.mark.parametrize("cli_email", ["setting@example.com"], indirect=True)
    def test__setting__fallback(self, app: typer.Typer, runner: CliRunner, cli_email: str) -> None:
        result = runner.invoke(app)
        assert result.exit_code == 0
        assert f"email={cli_email}" in result.output

    @pytest.mark.parametrize("cli_email", ["setting@example.com", None], indirect=True)
    def test__option__wins(self, app: typer.Typer, runner: CliRunner, cli_email: str | None) -> None:
        result = runner.invoke(app, ["--email", "option@example.com"])
        assert result.exit_code == 0
        assert "email=option@example.com" in result.output

    @pytest.mark.parametrize("cli_email", [None], indirect=True)
    def test__missing(
        self,
        app: typer.Typer,
        runner: CliRunner,
        cli_email: None,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(app)
        assert result.exit_code != 0
        assert "Invalid value for '--email': required, pass it or set MUSEFLOW_CLI_DEFAULT_EMAIL" in clean_typer_text(
            result.output
        )

    @pytest.mark.parametrize("cli_email", ["setting@example.com"], indirect=True)
    @pytest.mark.parametrize("email", ["", "not-an-email"])
    def test__option__invalid(
        self,
        app: typer.Typer,
        runner: CliRunner,
        cli_email: str,
        email: str,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(app, ["--email", email])
        assert result.exit_code != 0
        assert "An email address must have an @-sign" in clean_typer_text(result.output)


class TestPayerEmailOption:
    @pytest.fixture
    def app(self) -> typer.Typer:
        payer_app = typer.Typer()

        @payer_app.command()
        def show(email: PayerEmailOption = None, service: ServiceOption = False) -> None:
            typer.echo(f"payer={resolve_payer_email(email, service)}")

        return payer_app

    @pytest.mark.parametrize("cli_email", ["setting@example.com"], indirect=True)
    @pytest.mark.parametrize(
        ("args", "expected_payer"),
        [
            pytest.param([], "setting@example.com", id="setting"),
            pytest.param(["--email", "option@example.com"], "option@example.com", id="option"),
            pytest.param(["--service"], "None", id="service"),
        ],
    )
    def test__nominal(
        self,
        app: typer.Typer,
        runner: CliRunner,
        cli_email: str,
        args: list[str],
        expected_payer: str,
    ) -> None:
        result = runner.invoke(app, args)
        assert result.exit_code == 0
        assert f"payer={expected_payer}" in result.output

    @pytest.mark.parametrize("cli_email", [None], indirect=True)
    def test__missing(
        self,
        app: typer.Typer,
        runner: CliRunner,
        cli_email: None,
        clean_typer_text: TextCleaner,
    ) -> None:
        result = runner.invoke(app)
        assert result.exit_code != 0
        assert "Invalid value for '--email': required, pass it or set MUSEFLOW_CLI_DEFAULT_EMAIL" in clean_typer_text(
            result.output
        )

    def test__service_and_email(self, app: typer.Typer, runner: CliRunner, clean_typer_text: TextCleaner) -> None:
        result = runner.invoke(app, ["--service", "--email", "option@example.com"])
        assert result.exit_code != 0
        assert "--service is no user's: drop --email" in clean_typer_text(result.output)
