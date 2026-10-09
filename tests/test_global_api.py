from pathlib import Path
import subprocess
import sys
import textwrap


def test_unbound_model_reports_unconfigured_api_in_fresh_process():
    """Проверяет начальное состояние API без инициализации fixture-ой isolate."""
    script = textwrap.dedent("""
        import ggselflow.globals as gg_globals
        from ggselflow.exceptions import InvalidStateException
        from ggselflow.other.models.base import BaseSchema

        model = BaseSchema()
        try:
            model.api
        except InvalidStateException as error:
            assert error.code == "API_NOT_CONFIGURED"
        else:
            raise AssertionError("Ожидалась ошибка ненастроенного API")

        assert gg_globals.ggsel_api is None

        bound_api = object()
        model.bind_api(bound_api)
        assert model.api is bound_api

        global_api = object()
        gg_globals.ggsel_api = global_api
        assert BaseSchema().api is global_api
        assert model.api is bound_api
    """)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stdout + result.stderr
