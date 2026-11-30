"""Shared fixtures for the machine learning client tests."""

import mongomock
import pytest

import database


@pytest.fixture(autouse=True)
def mongo():
    """Give every test its own in-memory MongoDB."""
    database.set_client(mongomock.MongoClient())
    yield database.get_collection()
    database.set_client(None)
