"""World data and domain objects for the Pirates game."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import hypot
from typing import Any

from engine.entities import Entity
from engine.inventory import Inventory


GOODS = (
    {"id": "provisions", "name": "Провизия", "base_price": 5, "weight": 1},
    {"id": "rum", "name": "Ром", "base_price": 9, "weight": 1},
    {"id": "sugar", "name": "Сахар", "base_price": 7, "weight": 1},
    {"id": "tobacco", "name": "Табак", "base_price": 8, "weight": 1},
    {"id": "spices", "name": "Пряности", "base_price": 15, "weight": 1},
    {"id": "timber", "name": "Древесина", "base_price": 6, "weight": 2},
)
GOODS_BY_ID = {item["id"]: item for item in GOODS}


@dataclass(frozen=True, slots=True)
class Island:
    id: str
    name: str
    x: float
    y: float
    rx: float
    ry: float

    def blocks(self, x: float, y: float, *, margin: float = 13.0) -> bool:
        """Return whether a point is inside the island's expanded ellipse."""
        dx = (x - self.x) / (self.rx + margin)
        dy = (y - self.y) / (self.ry + margin)
        return dx * dx + dy * dy < 1.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "x": self.x, "y": self.y,
            "rx": self.rx, "ry": self.ry,
        }


@dataclass(slots=True)
class Port:
    id: str
    name: str
    x: float
    y: float
    price_modifiers: dict[str, float] = field(default_factory=dict)
    stock: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.stock:
            self.stock = {item["id"]: 80 for item in GOODS}

    def distance_to(self, x: float, y: float) -> float:
        return hypot(self.x - x, self.y - y)

    def price(self, item_id: str) -> int:
        item = GOODS_BY_ID[item_id]
        modifier = self.price_modifiers.get(item_id, 1.0)
        return max(1, round(item["base_price"] * modifier))

    def market_rows(self) -> list[dict[str, Any]]:
        rows = []
        for item in GOODS:
            item_id = item["id"]
            buy_price = self.price(item_id)
            rows.append({
                "id": item_id,
                "name": item["name"],
                "price": buy_price,
                "sell_price": max(1, round(buy_price * 0.65)),
                "stock": self.stock.get(item_id, 0),
                "weight": item["weight"],
            })
        return rows

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "x": self.x, "y": self.y}


class Ship(Entity):
    """A ship with continuous world coordinates and a game-owned cargo hold."""

    def __init__(
        self,
        name: str,
        x: float,
        y: float,
        *,
        heading: float = -1.5708,
        cargo: dict[str, int] | None = None,
    ) -> None:
        super().__init__(float(x), float(y))
        self.name = name
        self.heading = float(heading)
        self.speed = 0.0
        self.throttle = 0
        self.rudder = 0
        self.max_speed = 145.0
        self.acceleration = 42.0
        self.turn_rate = 1.35
        self.hull = 100
        self.max_hull = 100
        self.cannon_cooldown = 0.0
        self.cargo_capacity = 100
        self.cargo = Inventory(cargo or {})

    @property
    def cargo_load(self) -> int:
        return sum(
            quantity * GOODS_BY_ID[item_id]["weight"]
            for item_id, quantity in self.cargo.items()
            if item_id in GOODS_BY_ID
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "x": round(self.x, 2),
            "y": round(self.y, 2),
            "heading": round(self.heading, 4),
            "speed": round(self.speed, 1),
            "max_speed": self.max_speed,
            "hull": self.hull,
            "max_hull": self.max_hull,
            "cannon_cooldown": round(self.cannon_cooldown, 2),
            "cargo": dict(self.cargo.items()),
            "cargo_load": self.cargo_load,
            "cargo_capacity": self.cargo_capacity,
        }


@dataclass(slots=True)
class EnemyShip:
    """A server-controlled hostile ship used by the first combat encounter."""

    id: str
    name: str
    x: float
    y: float
    heading: float
    hull: int = 90
    max_hull: int = 90
    speed: float = 0.0
    cannon_cooldown: float = 2.0
    sunk: bool = False
    crew: int = 24
    morale: int = 72
    captured: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "x": round(self.x, 2),
            "y": round(self.y, 2),
            "heading": round(self.heading, 4),
            "speed": round(self.speed, 1),
            "hull": self.hull,
            "max_hull": self.max_hull,
            "sunk": self.sunk,
            "crew": self.crew,
            "morale": self.morale,
            "captured": self.captured,
        }


@dataclass(slots=True)
class Cannonball:
    """A lightweight server-simulated cannon projectile."""

    id: int
    owner: str
    owner_id: int | None
    target_kind: str
    target_id: int | str
    x: float
    y: float
    vx: float
    vy: float
    damage: int
    ttl: float = 3.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "owner": self.owner,
            "x": round(self.x, 2),
            "y": round(self.y, 2),
            "vx": round(self.vx, 2),
            "vy": round(self.vy, 2),
        }


class Captain:
    """Player-owned captain, ship, and resources."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.gold = 250
        self.crew = 18
        self.max_crew = 70
        self.morale = 80
        self.reputation = 0
        self.captured_ships: list[dict[str, Any]] = []
        self.ship = Ship(
            "Морская Ласточка",
            275.0,
            600.0,
            cargo={"provisions": 12, "rum": 5},
        )
        self.docked_port: str | None = "azure"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "gold": self.gold,
            "crew": self.crew,
            "max_crew": self.max_crew,
            "morale": self.morale,
            "reputation": self.reputation,
            "captured_ships": [dict(ship) for ship in self.captured_ships],
        }


class SeaMap:
    """Static archipelago plus the mutable simulation clock."""

    width = 2200
    height = 1300
    dock_radius = 118.0

    def __init__(self) -> None:
        self.tick = 0
        self.enemies = [
            EnemyShip(
                "corsair",
                "Чёрный Корсар",
                690.0,
                640.0,
                3.141592653589793,
            ),
        ]
        self.projectiles: list[Cannonball] = []
        self.next_projectile_id = 1
        self.islands = [
            Island("verde", "Isla Verde", 420, 350, 160, 115),
            Island("cobre", "Isla Cobre", 1190, 290, 180, 130),
            Island("bruma", "Isla Bruma", 900, 990, 210, 150),
            Island("sol", "Isla del Sol", 1860, 850, 190, 130),
            Island("norte", "Isla Norte", 1950, 250, 145, 105),
        ]
        self.ports = {
            "azure": Port(
                "azure", "Port Azure", 260, 520,
                {"provisions": 0.9, "rum": 0.9, "sugar": 1.15,
                 "tobacco": 1.1, "spices": 1.2, "timber": 0.85},
            ),
            "cobre": Port(
                "cobre", "Puerto Cobre", 980, 390,
                {"provisions": 1.05, "rum": 1.1, "sugar": 0.85,
                 "tobacco": 0.9, "spices": 1.05, "timber": 1.2},
            ),
            "bruma": Port(
                "bruma", "Bahía Bruma", 620, 1020,
                {"provisions": 0.85, "rum": 1.15, "sugar": 1.05,
                 "tobacco": 0.8, "spices": 1.2, "timber": 0.9},
            ),
            "sol": Port(
                "sol", "Puerto del Sol", 1640, 900,
                {"provisions": 1.1, "rum": 0.8, "sugar": 0.9,
                 "tobacco": 1.2, "spices": 0.85, "timber": 1.05},
            ),
            "norte": Port(
                "norte", "Northwatch", 1780, 310,
                {"provisions": 0.95, "rum": 1.05, "sugar": 1.2,
                 "tobacco": 0.9, "spices": 1.1, "timber": 0.95},
            ),
        }

    def nearest_port(self, x: float, y: float) -> tuple[Port | None, float]:
        if not self.ports:
            return None, float("inf")
        port = min(self.ports.values(), key=lambda p: p.distance_to(x, y))
        return port, port.distance_to(x, y)

    def to_dict(self) -> dict[str, Any]:
        return {
            "width": self.width,
            "height": self.height,
            "islands": [island.to_dict() for island in self.islands],
            "ports": [port.to_dict() for port in self.ports.values()],
        }
