"""Import and rendering tests for the graphical client."""

import math

import pygame

from pirates.client import PiratesClient, is_key_repeat


def test_pygame_client_module_imports():
    assert callable(PiratesClient.handle_packet)
    assert callable(PiratesClient.draw_map)


def test_keydown_without_repeat_metadata_is_not_ignored():
    from types import SimpleNamespace

    event = SimpleNamespace(key=32, mod=0)
    assert is_key_repeat(event) is False


def test_keydown_with_repeat_metadata_respects_repeat_flag():
    from types import SimpleNamespace

    assert is_key_repeat(SimpleNamespace(repeat=False)) is False
    assert is_key_repeat(SimpleNamespace(repeat=True)) is True


def test_isometric_projection_fits_world_and_uses_diagonal_axes():
    client = PiratesClient.__new__(PiratesClient)
    client.world = {"width": 2200, "height": 1300}
    rect = pygame.Rect(24, 84, 1232, 616)
    transform = client._map_transform(rect)

    corners = [
        transform.project(0, 0),
        transform.project(2200, 0),
        transform.project(2200, 1300),
        transform.project(0, 1300),
    ]
    assert min(point[0] for point in corners) >= rect.left
    assert max(point[0] for point in corners) <= rect.right
    assert min(point[1] for point in corners) >= rect.top
    assert max(point[1] for point in corners) <= rect.bottom

    origin = transform.project(0, 0)
    east = transform.project(100, 0)
    south = transform.project(0, 100)
    assert east[0] > origin[0]
    assert south[0] < origin[0]
    assert east[1] > origin[1]
    assert south[1] > origin[1]
    assert abs(east[1] - south[1]) <= 1


def test_space_key_sends_fire_command():
    class FakeConnection:
        def __init__(self):
            self.sent = []

        def send(self, **packet):
            self.sent.append(packet)

    client = PiratesClient.__new__(PiratesClient)
    client.connection = FakeConnection()

    client.handle_key(pygame.K_SPACE, 0)

    assert client.connection.sent == [{"t": "fire"}]


def test_isometric_map_renders_islands_port_and_ship_to_surface():
    pygame.font.init()
    client = PiratesClient.__new__(PiratesClient)
    client.world = {
        "width": 2200,
        "height": 1300,
        "islands": [
            {"id": "verde", "name": "Isla Verde", "x": 420, "y": 350,
             "rx": 160, "ry": 115},
        ],
        "ports": [
            {"id": "azure", "name": "Port Azure", "x": 260, "y": 520},
        ],
    }
    client.state = {
        "players": [
            {"id": 1, "name": "Captain", "self": True,
             "ship": {"x": 275, "y": 600, "heading": -1.5708, "speed": 32}},
        ],
        "enemies": [
            {"id": "corsair", "name": "Чёрный Корсар",
             "x": 690, "y": 640, "heading": 3.1415, "speed": 20,
             "hull": 60, "max_hull": 90, "sunk": False},
        ],
        "projectiles": [
            {"id": 1, "owner": "player", "x": 400, "y": 610,
             "vx": 410, "vy": 0},
        ],
    }
    surface = pygame.Surface((1280, 800))

    client.draw_map(surface, pygame.Rect(24, 84, 1232, 616))

    # Drawing works on an ordinary software surface; no SDL window or server
    # is needed to exercise the full isometric rendering pass.
    assert surface.get_at((40, 100))[:3] != (0, 0, 0)
    assert surface.get_at((640, 392))[:3] != (0, 0, 0)



def test_projectiles_are_drawn_after_ships_to_keep_broadside_muzzles_visible():
    pygame.font.init()
    client = PiratesClient.__new__(PiratesClient)
    client.world = {
        "width": 2200,
        "height": 1300,
        "islands": [],
        "ports": [],
    }
    client.state = {
        "players": [
            {
                "id": 1,
                "name": "Captain",
                "self": True,
                "ship": {"x": 275, "y": 600, "heading": 0.0, "speed": 0},
            },
        ],
        "enemies": [
            {
                "id": "corsair",
                "name": "Чёрный Корсар",
                "x": 690,
                "y": 640,
                "heading": math.pi,
                "speed": 0,
                "hull": 90,
                "max_hull": 90,
                "sunk": False,
            },
        ],
        "projectiles": [
            {"id": 1, "owner": "enemy", "x": 671, "y": 659, "vx": -365, "vy": 0},
        ],
    }
    draw_calls = []

    def record_ship(screen, player, transform, name_font):
        draw_calls.append(("ship", "enemy" if player.get("enemy") else "player"))

    def record_projectile(screen, projectile, transform):
        draw_calls.append(("projectile", projectile["id"]))

    client._draw_ship = record_ship
    client._draw_projectile = record_projectile
    surface = pygame.Surface((1280, 800))

    client.draw_map(surface, pygame.Rect(24, 84, 1232, 616))

    assert draw_calls == [
        ("ship", "player"),
        ("ship", "enemy"),
        ("projectile", 1),
    ]



def test_boarding_duel_keys_send_selected_sword_move():
    class FakeConnection:
        def __init__(self):
            self.sent = []

        def send(self, **packet):
            self.sent.append(packet)

    client = PiratesClient.__new__(PiratesClient)
    client.connection = FakeConnection()
    client.state = {"boarding": {"phase": "duel"}}

    client.handle_key(pygame.K_1, 0)
    client.handle_key(pygame.K_2, 0)
    client.handle_key(pygame.K_3, 0)

    assert client.connection.sent == [
        {"t": "duel", "action": "attack"},
        {"t": "duel", "action": "parry"},
        {"t": "duel", "action": "feint"},
    ]


def test_boarding_victory_keys_send_capture_or_plunder_choice():
    class FakeConnection:
        def __init__(self):
            self.sent = []

        def send(self, **packet):
            self.sent.append(packet)

    client = PiratesClient.__new__(PiratesClient)
    client.connection = FakeConnection()
    client.state = {"boarding": {"phase": "victory"}}

    client.handle_key(pygame.K_1, 0)
    client.handle_key(pygame.K_2, 0)

    assert client.connection.sent == [
        {"t": "boarding_choice", "choice": "capture"},
        {"t": "boarding_choice", "choice": "plunder"},
    ]


def test_boarding_overlay_renders_without_a_network_connection():
    pygame.font.init()
    client = PiratesClient.__new__(PiratesClient)
    surface = pygame.Surface((1280, 800))
    boarding = {
        "phase": "duel",
        "enemy_name": "Чёрный Корсар",
        "round": 2,
        "player_health": 82,
        "enemy_health": 64,
        "player_crew": 15,
        "enemy_crew": 18,
        "player_morale": 76,
        "enemy_morale": 60,
        "log": ["Команды сошлись на палубах.", "Вы нашли брешь в защите."],
    }

    client.draw_boarding_overlay(surface, boarding)

    assert surface.get_at((640, 400))[:3] != (0, 0, 0)
