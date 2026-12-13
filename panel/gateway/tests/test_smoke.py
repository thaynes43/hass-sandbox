import pytest
from fastapi.testclient import TestClient

from panel_gateway import app


@pytest.mark.parametrize("path", ["/", "/docs", "/redoc", "/openapi.json"])
def test_scaffold_exposes_no_routes(path: str) -> None:
    with TestClient(app) as client:
        response = client.get(path)

    assert response.status_code == 404
    assert response.json() == {"detail": "Not Found"}
