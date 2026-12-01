import os

os.environ["DATABASE_URL"] = "sqlite:///./test_price_monitor.db"
os.environ["SCHEDULER_ENABLED"] = "false"
os.environ["LEGACY_DEMO_CATALOG"] = "true"
os.environ["SEED_ON_STARTUP"] = "false"
os.environ["LOG_LEVEL"] = "WARNING"

import pytest
from fastapi.testclient import TestClient

from app.database import Base, engine
from app.main import app


@pytest.fixture
def client():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    with TestClient(app) as test_client:
        yield test_client
    Base.metadata.drop_all(bind=engine)
