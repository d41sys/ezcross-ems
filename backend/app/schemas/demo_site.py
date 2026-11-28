from typing import Any

from pydantic import BaseModel


class DemoSiteResponse(BaseModel):
    id: int
    name: str
    country: str
    city: str
    latitude: float
    longitude: float
    site_type: str
    description: str | None
    assets: list[dict[str, Any]] | None
    kpis: dict[str, Any] | None

    model_config = {"from_attributes": True}
