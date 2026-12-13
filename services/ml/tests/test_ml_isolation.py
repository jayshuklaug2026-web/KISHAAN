"""Environment isolation guards for the KISHAAN AI/ML service."""

import importlib.util
from pathlib import Path

import app


def test_ml_app_package_resolves_to_services_ml() -> None:
    """Ensure 'app' resolves to services/ml/app and not services/api/app."""
    app_file = Path(app.__file__).resolve()
    assert "services" in app_file.parts and "ml" in app_file.parts
    assert "api" not in app_file.parts


def test_ml_environment_has_ml_libs_and_excludes_api_db_libs() -> None:
    """Verify ML packages are installed and API DB migration libs are excluded."""
    for ml_pkg in ("numpy", "pandas", "sklearn", "xgboost", "transformers"):
        assert importlib.util.find_spec(ml_pkg) is not None, (
            f"Expected ML package '{ml_pkg}' to be installed in services/ml/.venv."
        )
    for api_only_pkg in ("sqlalchemy", "alembic", "geoalchemy2", "asyncpg"):
        assert importlib.util.find_spec(api_only_pkg) is None, (
            f"API database dependency '{api_only_pkg}' must not be installed in services/ml/.venv."
        )
