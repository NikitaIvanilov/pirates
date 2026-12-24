"""Tests for the Pirates world model."""

from pirates.world import GOODS, Port, SeaMap, Ship


def test_market_catalog_and_prices_are_positive():
    sea = SeaMap()
    for port in sea.ports.values():
        for item in GOODS:
            assert port.price(item["id"]) >= 1
            assert port.stock[item["id"]] >= 0


def test_ship_cargo_weight_respects_heavy_goods():
    ship = Ship("Test", 100, 100, cargo={"provisions": 2, "timber": 3})
    assert ship.cargo_load == 8


def test_ports_are_outside_island_collision_areas():
    sea = SeaMap()
    for port in sea.ports.values():
        assert not any(island.blocks(port.x, port.y, margin=0) for island in sea.islands)


def test_port_market_rows_are_serializable():
    port = Port("test", "Test Port", 0, 0)
    rows = port.market_rows()
    assert [row["id"] for row in rows] == [item["id"] for item in GOODS]
    assert all(row["sell_price"] <= row["price"] for row in rows)
