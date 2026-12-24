"""Tests for Pirates game rules and engine integration."""

import math

from engine.game_api import Game
from engine.inventory import Inventory
from engine.server import EngineServer

from math import cos, sin

from pirates.game import PirateGame
from pirates.world import Captain, SeaMap, Ship


class FakeTransport:
    def get_write_buffer_size(self):
        return 0


class FakeWriter:
    def __init__(self):
        self.transport = FakeTransport()
        self.messages = []
        self.closed = False

    def write(self, payload):
        self.messages.append(payload)

    def close(self):
        self.closed = True


def make_host():
    game = PirateGame(tick_seconds=0.1)
    host = EngineServer(game, tick_seconds=0.1, seed=7)
    session = host.join("Captain", FakeWriter(), 30, 20)
    return game, host, session


def test_pirate_game_implements_engine_contract_and_reuses_primitives():
    game = PirateGame()
    assert isinstance(game, Game)
    captain = Captain("Test")
    assert isinstance(captain.ship, Ship)
    assert isinstance(captain.ship.cargo, Inventory)


def test_world_has_an_archipelago_and_several_ports():
    sea = SeaMap()
    assert sea.width > 0 and sea.height > 0
    assert len(sea.islands) >= 4
    assert len(sea.ports) >= 4
    assert sea.nearest_port(260, 520)[0].id == "azure"


def test_player_starts_docked_with_a_ship_and_initial_supplies():
    game, host, session = make_host()
    captain = session.view["player"]
    assert isinstance(captain, Captain)
    assert captain.docked_port == "azure"
    assert captain.ship.cargo.count("provisions") == 12
    assert session.view["current"] is game.sea


def test_engine_server_handles_undocking_and_helm_commands():
    game, host, session = make_host()
    host.handle(session, {"t": "dock"})
    captain = session.view["player"]
    assert captain.docked_port is None

    host.handle(session, {"t": "helm", "throttle": 1, "rudder": -1})
    assert captain.ship.throttle == 1
    assert captain.ship.rudder == -1

    for _ in range(10):
        game._advance_navigation(host.shared)
    assert captain.ship.speed > 0
    assert captain.ship.heading < -math.pi / 2


def test_buying_goods_changes_gold_stock_and_cargo():
    game, host, session = make_host()
    captain = session.view["player"]
    port = game.sea.ports["azure"]
    initial_gold = captain.gold
    initial_stock = port.stock["provisions"]

    host.handle(session, {
        "t": "buy", "item": "provisions", "quantity": 5,
    })

    assert captain.gold == initial_gold - port.price("provisions") * 5
    assert captain.ship.cargo.count("provisions") == 17
    assert port.stock["provisions"] == initial_stock - 5


def test_buying_is_rejected_when_ship_is_not_docked():
    game, host, session = make_host()
    captain = session.view["player"]
    initial_gold = captain.gold
    host.handle(session, {"t": "dock"})
    host.handle(session, {
        "t": "buy", "item": "provisions", "quantity": 5,
    })
    assert captain.gold == initial_gold
    assert captain.ship.cargo.count("provisions") == 12


def test_selling_goods_returns_them_to_port_stock():
    game, host, session = make_host()
    captain = session.view["player"]
    port = game.sea.ports["azure"]
    initial_gold = captain.gold
    initial_stock = port.stock["rum"]

    host.handle(session, {"t": "sell", "item": "rum", "quantity": 3})

    assert captain.ship.cargo.count("rum") == 2
    assert port.stock["rum"] == initial_stock + 3
    assert captain.gold > initial_gold


def test_invalid_trade_input_does_not_mutate_economy():
    game, host, session = make_host()
    captain = session.view["player"]
    port = game.sea.ports["azure"]
    snapshot = (captain.gold, dict(captain.ship.cargo.items()), dict(port.stock))

    host.handle(session, {
        "t": "buy", "item": "__invalid__", "quantity": 10_000,
    })

    assert (captain.gold, dict(captain.ship.cargo.items()), dict(port.stock)) == snapshot


def test_ship_cannot_sail_through_an_island():
    game, host, session = make_host()
    captain = session.view["player"]
    ship = captain.ship
    captain.docked_port = None
    island = game.sea.islands[0]
    game.tick_seconds = 0.6  # A larger step must not tunnel through the island.
    ship.x = island.x - island.rx - 25
    ship.y = island.y
    ship.heading = 0.0
    ship.speed = 100.0
    ship.throttle = 1
    old_position = (ship.x, ship.y)

    game._advance_navigation(host.shared)

    assert (ship.x, ship.y) == old_position
    assert ship.speed == 0.0


def test_hiring_and_repairs_are_port_services():
    game, host, session = make_host()
    captain = session.view["player"]
    initial_gold = captain.gold
    host.handle(session, {"t": "hire"})
    assert captain.crew == 23
    assert captain.gold == initial_gold - 60

    captain.ship.hull = 60
    host.handle(session, {"t": "repair"})
    assert captain.ship.hull == 90
    assert captain.gold == initial_gold - 95


def test_leave_removes_session_from_game_tick_registry():
    game, host, session = make_host()
    host.leave(session)
    assert session.id not in game.sessions

def test_other_captain_snapshot_does_not_expose_private_cargo():
    game = PirateGame()
    host = EngineServer(game, tick_seconds=0.1, seed=7)
    first = host.join("CaptainA", FakeWriter(), 30, 20)
    second = host.join("CaptainB", FakeWriter(), 30, 20)

    first_state = game.serialize_state(first)
    remote_player = next(
        player for player in first_state["players"]
        if player["id"] == second.id
    )

    assert "cargo" not in remote_player["ship"]
    assert "cargo_load" not in remote_player["ship"]
    assert "gold" not in remote_player



def test_player_can_fire_a_three_cannon_broadside_and_damage_enemy():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    enemy.x = ship.x + 125
    enemy.y = ship.y
    enemy.cannon_cooldown = 10.0

    host.handle(session, {"t": "fire"})
    assert len(game.sea.projectiles) == 3
    assert ship.cannon_cooldown > 0

    host.handle(session, {"t": "fire"})
    assert len(game.sea.projectiles) == 3

    for _ in range(8):
        game._advance_combat(host.shared)

    assert enemy.hull == 54
    assert any("Попадание!" in line for line in session.view["log"])


def test_cannon_fire_is_rejected_while_docked():
    game, host, session = make_host()

    host.handle(session, {"t": "fire"})

    assert game.sea.projectiles == []
    assert session.view["player"].ship.cannon_cooldown == 0.0


def test_enemy_returns_fire_and_damages_player_ship():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    enemy.x = ship.x + 100
    enemy.y = ship.y
    enemy.cannon_cooldown = 0.0

    for _ in range(24):
        game._advance_combat(host.shared)

    assert ship.hull == 86
    assert any("Вражеское ядро попало" in line for line in session.view["log"])


def test_enemy_is_marked_sunk_when_hull_reaches_zero():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    enemy.x = ship.x + 125
    enemy.y = ship.y
    enemy.hull = 24
    enemy.cannon_cooldown = 10.0

    host.handle(session, {"t": "fire"})
    for _ in range(8):
        game._advance_combat(host.shared)

    assert enemy.hull == 0
    assert enemy.sunk is True
    assert any("пошёл ко дну" in line for line in session.view["log"])



def test_sunk_player_is_towed_to_port_and_can_repair():
    game, host, session = make_host()
    captain = session.view["player"]
    ship = captain.ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    ship.hull = 7
    enemy.x = ship.x + 100
    enemy.y = ship.y
    enemy.cannon_cooldown = 0.0

    for _ in range(24):
        game._advance_combat(host.shared)

    assert ship.hull == 0
    assert captain.docked_port == "azure"
    assert (ship.x, ship.y) == (
        game.sea.ports["azure"].x,
        game.sea.ports["azure"].y,
    )

    host.handle(session, {"t": "repair"})
    assert ship.hull == 30



def test_cannons_require_target_in_broadside_arc():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    # The ship starts heading north (negative Y), so this is a bow target.
    enemy.x = ship.x
    enemy.y = ship.y - 150
    enemy.cannon_cooldown = 10.0

    host.handle(session, {"t": "fire"})

    assert game.sea.projectiles == []
    assert ship.cannon_cooldown == 0.0


def test_broadside_projectiles_spawn_outside_beam_not_at_bow_or_center():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    # Place the target to starboard; the starting heading is north.
    enemy.x = ship.x + 150
    enemy.y = ship.y
    enemy.cannon_cooldown = 10.0

    host.handle(session, {"t": "fire"})

    assert len(game.sea.projectiles) == 3
    for projectile in game.sea.projectiles:
        dx = projectile.x - ship.x
        dy = projectile.y - ship.y
        forward = dx * cos(ship.heading) + dy * sin(ship.heading)
        lateral = -dx * sin(ship.heading) + dy * cos(ship.heading)
        assert abs(lateral) >= 18.9
        assert abs(forward) <= 19.1


def test_target_outside_650_unit_range_cannot_be_fired_on():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    enemy.x = ship.x
    enemy.y = ship.y + 700

    host.handle(session, {"t": "fire"})

    assert game.sea.projectiles == []


def test_enemy_does_not_fire_from_bow_and_maneuvers_to_broadside():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    enemy.x = ship.x + 100
    enemy.y = ship.y
    enemy.heading = math.pi  # Bow points directly at the player.
    enemy.cannon_cooldown = 0.0

    game._advance_enemy_ships(game.sea, game.tick_seconds)

    assert game.sea.projectiles == []
    assert enemy.heading != math.pi

    for _ in range(20):
        game._advance_enemy_ships(game.sea, game.tick_seconds)
        if game.sea.projectiles:
            break

    assert len(game.sea.projectiles) == 2
    assert all(projectile.owner == "enemy" for projectile in game.sea.projectiles)

    dx = ship.x - enemy.x
    dy = ship.y - enemy.y
    forward = dx * cos(enemy.heading) + dy * sin(enemy.heading)
    lateral = -dx * sin(enemy.heading) + dy * cos(enemy.heading)
    assert abs(forward) <= abs(lateral) * 0.466

    for projectile in game.sea.projectiles:
        muzzle_dx = projectile.x - enemy.x
        muzzle_dy = projectile.y - enemy.y
        muzzle_forward = (
            muzzle_dx * cos(enemy.heading) + muzzle_dy * sin(enemy.heading)
        )
        muzzle_lateral = (
            -muzzle_dx * sin(enemy.heading) + muzzle_dy * cos(enemy.heading)
        )
        assert abs(muzzle_lateral) >= 18.9
        assert abs(muzzle_forward) <= 9.6


def test_boarding_requires_close_range_and_low_speed():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    enemy.x = ship.x + 150
    enemy.y = ship.y
    host.handle(session, {"t": "board"})
    assert session.id not in game.boardings

    enemy.x = ship.x + 70
    ship.speed = 45
    host.handle(session, {"t": "board"})
    assert session.id not in game.boardings


def test_boarding_starts_duel_and_locks_both_ships():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    enemy.x = ship.x + 70
    enemy.y = ship.y
    enemy.speed = 12
    ship.speed = 15
    ship.throttle = 1

    host.handle(session, {"t": "board"})

    boarding = game.serialize_state(session)["boarding"]
    assert boarding["phase"] == "duel"
    assert boarding["player_health"] == 100
    assert boarding["enemy_health"] == 100
    assert ship.speed == enemy.speed == 0
    assert ship.throttle == ship.rudder == 0


def test_sword_duel_actions_have_clear_counters_and_affect_crew():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    enemy.x = ship.x + 70
    enemy.y = ship.y
    host.handle(session, {"t": "board"})

    host.handle(session, {"t": "duel", "action": "parry"})

    boarding = game.serialize_state(session)["boarding"]
    assert boarding["last_player_action"] == "parry"
    assert boarding["last_enemy_action"] == "attack"
    assert boarding["enemy_health"] == 80
    assert boarding["player_crew"] < 18
    assert boarding["enemy_crew"] < 24


def test_boarding_victory_can_capture_enemy_ship_as_a_prize():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    enemy.x = ship.x + 70
    enemy.y = ship.y
    host.handle(session, {"t": "board"})
    game.boardings[session.id]["enemy_crew"] = 1
    enemy.crew = 1

    host.handle(session, {"t": "duel", "action": "parry"})
    assert game.boardings[session.id]["phase"] == "victory"

    host.handle(session, {"t": "boarding_choice", "choice": "capture"})

    assert enemy.captured is True
    assert session.view["player"].captured_ships[0]["name"] == enemy.name
    assert game.boardings[session.id]["outcome"] == "captured"


def test_boarding_victory_can_choose_plunder():
    game, host, session = make_host()
    ship = session.view["player"].ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    enemy.x = ship.x + 70
    enemy.y = ship.y
    host.handle(session, {"t": "board"})
    game.boardings[session.id]["enemy_crew"] = 1
    enemy.crew = 1
    initial_gold = session.view["player"].gold

    host.handle(session, {"t": "duel", "action": "parry"})
    host.handle(session, {"t": "boarding_choice", "choice": "plunder"})

    assert enemy.sunk is True
    assert session.view["player"].gold > initial_gold
    assert game.boardings[session.id]["outcome"] == "plundered"


def test_defeat_in_boarding_returns_survivors_to_nearest_port():
    game, host, session = make_host()
    captain = session.view["player"]
    ship = captain.ship
    enemy = game.sea.enemies[0]
    host.handle(session, {"t": "dock"})
    enemy.x = ship.x + 70
    enemy.y = ship.y
    host.handle(session, {"t": "board"})
    encounter = game.boardings[session.id]
    encounter["player_health"] = 1
    encounter["player_crew"] = 1
    captain.crew = 1
    captain.morale = 20

    host.handle(session, {"t": "duel", "action": "feint"})

    assert encounter["phase"] == "defeat"
    assert captain.docked_port == "azure"
    assert ship.hull < ship.max_hull
    assert captain.crew >= 5
