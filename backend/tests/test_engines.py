import pytest
from httpx import AsyncClient

from app.api.v1.endpoints import engines as engines_module
from app.api.v1.endpoints.engines import _gurobi_license_configured
from app.core.config import settings


async def _register(client: AsyncClient) -> dict[str, str]:
    resp = await client.post(
        "/api/v1/auth/register",
        json={
            "email": "engines@example.com",
            "password": "password123",
            "name": "Engines User",
        },
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def test_metalearn_engine_reports_unlicensed_by_default(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gurobi_license_configured.cache_clear()
    monkeypatch.setattr(engines_module, "_default_license_locations", lambda: ())
    monkeypatch.setattr(settings, "GRB_LICENSE_FILE", None)
    monkeypatch.setattr(settings, "GRB_WLSACCESSID", None)
    monkeypatch.setattr(settings, "GRB_WLSSECRET", None)
    monkeypatch.setattr(settings, "GRB_LICENSEID", None)

    headers = await _register(client)
    resp = await client.get("/api/v1/engines", headers=headers)
    assert resp.status_code == 200
    engines = {e["id"]: e for e in resp.json()}
    assert "metalearn" in engines
    assert engines["metalearn"]["license_status"] == "unlicensed"
    non_metalearn = [e for e in engines.values() if e["id"] != "metalearn"]
    assert all(e["license_status"] is None for e in non_metalearn)


async def test_metalearn_engine_reports_licensed_with_license_file(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gurobi_license_configured.cache_clear()
    monkeypatch.setattr(settings, "GRB_LICENSE_FILE", "/tmp/gurobi.lic")

    headers = await _register(client)
    resp = await client.get("/api/v1/engines", headers=headers)
    assert resp.status_code == 200
    engines = {e["id"]: e for e in resp.json()}
    assert engines["metalearn"]["license_status"] == "licensed"


async def test_metalearn_engine_reports_licensed_with_wls_credentials(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gurobi_license_configured.cache_clear()
    monkeypatch.setattr(settings, "GRB_LICENSE_FILE", None)
    monkeypatch.setattr(settings, "GRB_WLSACCESSID", "access-id")
    monkeypatch.setattr(settings, "GRB_WLSSECRET", "secret")
    monkeypatch.setattr(settings, "GRB_LICENSEID", "12345")

    headers = await _register(client)
    resp = await client.get("/api/v1/engines", headers=headers)
    assert resp.status_code == 200
    engines = {e["id"]: e for e in resp.json()}
    assert engines["metalearn"]["license_status"] == "licensed"


async def test_metalearn_engine_reports_licensed_with_default_path_license_file(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "GRB_LICENSE_FILE", None)
    monkeypatch.setattr(settings, "GRB_WLSACCESSID", None)
    monkeypatch.setattr(settings, "GRB_WLSSECRET", None)
    monkeypatch.setattr(settings, "GRB_LICENSEID", None)
    license_file = tmp_path / "gurobi.lic"
    license_file.write_text("TOKEN=...")
    monkeypatch.setattr(
        engines_module, "_default_license_locations", lambda: (license_file,)
    )
    engines_module._gurobi_license_configured.cache_clear()

    headers = await _register(client)
    resp = await client.get("/api/v1/engines", headers=headers)
    assert resp.status_code == 200
    engines = {e["id"]: e for e in resp.json()}
    assert engines["metalearn"]["license_status"] == "licensed"


async def test_default_license_locations_cover_platform_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from pathlib import Path

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(engines_module.Path, "home", classmethod(lambda cls: fake_home))
    monkeypatch.setattr(engines_module.Path, "cwd", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(engines_module.sys, "platform", "darwin")
    locations = engines_module._default_license_locations()
    assert Path("/Library/gurobi/gurobi.lic") in locations
    assert fake_home / "gurobi.lic" in locations
    assert tmp_path / "gurobi.lic" in locations
