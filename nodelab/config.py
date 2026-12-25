"""Scenario configuration. Units are part of every field name."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Config(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    lat: float = Field(55.90, ge=55, le=69.5)
    lon: float = Field(13.72, ge=10.5, le=24.5)
    place: str = Field("Ekeröd", max_length=100)
    zone: Literal["SE1", "SE2", "SE3", "SE4"] | None = None   # set only when the user has confirmed it
    year: int = Field(2021, ge=2019, le=2030)
    # Demand. Default flows are back-calculated from thesis table 10, not measured.
    cars_per_day: float = Field(4761, ge=0, le=60000)
    trucks_per_day: float = Field(675, ge=0, le=15000)
    ev_share_cars: float = Field(0.5, ge=0, le=1)
    ev_share_trucks: float = Field(0.5, ge=0, le=1)
    growth_cars: float = Field(1.1078, ge=0, le=5)
    growth_trucks: float = Field(1.235, ge=0, le=5)
    station_distance_km: float = Field(30, gt=0, le=300)
    ev_range_km: float = Field(532, ge=1, le=2000)
    # Charging
    car_spots: int = Field(21, ge=0, le=200)
    truck_spots: int = Field(3, ge=0, le=60)
    installed_kw: float = Field(2200, ge=0, le=50000)
    block_kw: float = Field(50, ge=1, le=1000)
    car_spot_max_kw: float = Field(150, gt=0, le=1000)
    truck_spot_max_kw: float = Field(1000, gt=0, le=3000)
    target_soc: float = Field(0.9, gt=0.3, le=1)
    # Grid
    import_limit_kw: float = Field(2500, ge=0, le=100000)
    export_limit_kw: float = Field(1000, ge=0, le=100000)
    grid_efficiency: float = Field(0.95, gt=0, le=1)
    # Local generation
    solar_area_m2: float = Field(20000, ge=0, le=500000)
    solar_system_loss: float = Field(0.14, ge=0, lt=1)
    solar_mounting_loss: float = Field(0.30, ge=0, lt=1)
    # Battery
    battery_kwh: float = Field(5000, ge=0, le=200000)
    battery_kw: float = Field(2500, ge=0, le=100000)
    battery_efficiency: float = Field(0.975, gt=0, le=1)
    battery_start_soc: float = Field(0.0, ge=0, le=1)
    buy_threshold: float = Field(0.5, ge=0, le=1)
    # Economics
    price_level: float = Field(1.0, ge=0, le=10)
    converter_sek_per_kw: float = Field(731, ge=0, le=1e7)
    battery_sek_per_kwh: float = Field(1600, ge=0, le=1e7)
    solar_sek_per_panel: float = Field(1210, ge=0, le=1e7)
    converter_life_years: float = Field(15, ge=1, le=100)
    battery_life_years: float = Field(15, ge=1, le=100)
    solar_life_years: float = Field(25, ge=1, le=100)
    seed: int = Field(1, ge=0, le=2**31)


PANEL_AREA_M2 = 1.75
