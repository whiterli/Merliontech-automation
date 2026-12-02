import os

os.environ["DATABASE_URL"] = os.getenv("TEST_DATABASE_URL", "sqlite:///./test_price_monitor.db")
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["LEGACY_DEMO_CATALOG"] = "true"
os.environ["SEED_ON_STARTUP"] = "false"
os.environ["LOG_LEVEL"] = "WARNING"

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, update

from app.database import Base, engine
from app.main import app
from app.models import Product


def _drop_test_tables():
    with engine.begin() as connection:
        if inspect(connection).has_table("products"):
            connection.execute(update(Product).values(merged_into_id=None))
        Base.metadata.drop_all(bind=connection)


@pytest.fixture
def client():
    _drop_test_tables()
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as test_client:
        yield test_client
    _drop_test_tables()
