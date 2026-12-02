"""Provision isolated SQLite databases for the API and service tests."""

import os
import runpy
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from docguard.services.profiles import ReviewTypeRegistry

_REPO = Path(__file__).resolve().parents[1]
_PROVISION = runpy.run_path(str(_REPO / "init" / "apply_sql.py"))["provision_database"]
_API_DATABASE = TemporaryDirectory(prefix="docguard-api-tests-")
_api_path = Path(_API_DATABASE.name) / "docguard.sqlite3"
_PROVISION(_api_path)
os.environ["DOCGUARD_DATABASE_PATH"] = str(_api_path)


@pytest.fixture
def provision_database():
    return _PROVISION


@pytest.fixture
def review_type_database_path(tmp_path):
    path = tmp_path / "review-types.sqlite3"
    _PROVISION(path)
    return path


@pytest.fixture
def review_type_registry(review_type_database_path):
    return ReviewTypeRegistry(review_type_database_path)


@pytest.fixture
def technical_review_type(review_type_registry):
    return review_type_registry.get("technical-architecture")
