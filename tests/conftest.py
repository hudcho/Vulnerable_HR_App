import pytest

from app import app


@pytest.fixture
def client(tmp_path):
    app.config.update(
        TESTING=True,
        DATABASE=str(tmp_path / "test_hr.db"),
        USER_HOME_ROOT=str(tmp_path / "home"),
        UPLOAD_FOLDER=str(tmp_path / "uploads"),
    )

    with app.test_client() as test_client:
        yield test_client
