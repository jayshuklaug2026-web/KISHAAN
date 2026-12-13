"""Environment isolation guards for KISHAAN API."""

import importlib.util
from pathlib import Path

import app


def test_api_environment_excludes_ml_libraries() -> None:
    """Ensure heavy ML packages are never installed/imported inside the API venv."""
    for pkg in ("xgboost", "torch", "transformers", "sklearn", "pandas"):
        assert importlib.util.find_spec(pkg) is None, (
            f"ML dependency '{pkg}' must not be installed in the API virtual environment."
        )


def test_api_app_package_resolves_to_services_api() -> None:
    """Ensure 'app' resolves to services/api/app and not services/ml/app."""
    app_file = Path(app.__file__).resolve()
    assert "services" in app_file.parts and "api" in app_file.parts
    assert "ml" not in app_file.parts
