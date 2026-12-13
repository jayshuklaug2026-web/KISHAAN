"""Export or drift-check the FastAPI OpenAPI 3.1 schema against docs/api/openapi.json."""

import argparse
import difflib
import json
import sys
from pathlib import Path

from app.main import create_app


def get_openapi_output_path() -> Path:
    """Return canonical path to the committed OpenAPI JSON schema."""
    return Path(__file__).resolve().parents[3] / "docs" / "api" / "openapi.json"


def render_openapi_json() -> str:
    """Serialize the FastAPI OpenAPI schema deterministically."""
    app = create_app()
    schema = app.openapi()
    return json.dumps(schema, indent=2) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Export or drift-check KISHAAN OpenAPI schema.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Fail with exit code 1 if committed docs/api/openapi.json has drifted.",
    )
    args = parser.parse_args()

    output_path = get_openapi_output_path()
    rendered = render_openapi_json()

    if args.check:
        if not output_path.exists():
            print(f"OpenAPI drift check failed: {output_path} does not exist.", file=sys.stderr)
            return 1
        committed = output_path.read_text(encoding="utf-8")
        if committed != rendered:
            diff = difflib.unified_diff(
                committed.splitlines(keepends=True),
                rendered.splitlines(keepends=True),
                fromfile=str(output_path),
                tofile="generated-openapi.json",
            )
            sys.stderr.writelines(diff)
            print(
                "\nOpenAPI schema drift detected. Re-run `python scripts/export_openapi.py`.",
                file=sys.stderr,
            )
            return 1
        print("OpenAPI schema is up to date (no drift).")
        return 0

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(rendered, encoding="utf-8")
    print(f"Exported OpenAPI schema to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
