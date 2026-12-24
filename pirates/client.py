"""Pygame presentation and input for Pirates."""

from __future__ import annotations

import argparse
import math
import sys
import time
from dataclasses import dataclass
from typing import Any

import pygame

from engine.client.connection import Connection
from engine.client.loop import drain_packets


NAVY = (8, 29, 44)
OCEAN = (13, 57, 76)
OCEAN_DEEP = (9, 43, 61)
WAVE = (39, 101, 116)
WAVE_LIGHT = (54, 121, 132)
SAND = (213, 184, 124)
SHALLOW = (69, 133, 129)
ISLAND_GREEN = (79, 125, 78)
ISLAND_DARK = (48, 87, 64)
ISLAND_LIGHT = (111, 151, 91)
GOLD = (238, 194, 104)
WHITE = (238, 235, 218)
MUTED = (171, 190, 192)
PANEL = (9, 29, 43)
PANEL_EDGE = (63, 105, 117)
RED = (190, 94, 78)
GREEN = (111, 177, 130)
WOOD_DARK = (61, 43, 34)
WOOD = (128, 79, 48)
WOOD_LIGHT = (190, 139, 82)
SAIL = (239, 230, 199)


@dataclass(frozen=True, slots=True)
class MapTransform:
    """Projection from world coordinates onto a 2:1 isometric map."""

    scale: float
    offset_x: float
    offset_y: float
    world_height: float

    def project(self, x: float, y: float) -> tuple[int, int]:
        # The world rectangle becomes a diamond. Keeping the projection here
        # makes every map layer (shore, harbor, wake and ship) use one basis.
        screen_x = self.offset_x + (x - y + self.world_height) * self.scale
        screen_y = self.offset_y + (x + y) * 0.5 * self.scale
        return round(screen_x), round(screen_y)


def is_key_repeat(event: Any) -> bool:
    """Return whether a KEYDOWN event is an auto-repeat.

    Some Pygame/SDL builds omit the optional repeat attribute entirely.
    Missing metadata means an ordinary first key press.
    """
    return bool(getattr(event, "repeat", False))


class PiratesClient:
    def __init__(self, host: str, port: int, name: str) -> None:
        self.host = host
        self.port = port
        self.name = name
        self.connection = Connection(host, port)
        self.connection.send(
            t="hello", name=name, half_w=48, half_h=40,
        )
        self.world: dict[str, Any] | None = None
        self.state: dict[str, Any] | None = None
        self.messages: list[str] = []
        self.closed_by_server = False
        self.running = True
        self.held_keys: set[int] = set()
        self.last_controls = (0, 0)
        self.last_ping = time.monotonic()
        self.show_help = True

    def close(self) -> None:
        self.connection.close()

    def handle_packet(self, packet: dict[str, Any]) -> None:
        kind = packet.get("t")
        if kind == "welcome":
            self.world = packet.get("world")
            self.messages.append("Вы прибыли в архипелаг.")
        elif kind == "state":
            self.state = packet
        elif kind == "log":
            self.messages.extend(str(line) for line in packet.get("lines", []))
        elif kind == "info":
            self.messages.append(str(packet.get("text", "")))
        elif kind == "error":
            self.messages.append(str(packet.get("text", "Ошибка сервера.")))
        self.messages = self.messages[-5:]

    def _send_controls(self, force: bool = False) -> None:
        forward = pygame.K_w in self.held_keys or pygame.K_UP in self.held_keys
        reverse = pygame.K_s in self.held_keys or pygame.K_DOWN in self.held_keys
        left = pygame.K_a in self.held_keys or pygame.K_LEFT in self.held_keys
        right = pygame.K_d in self.held_keys or pygame.K_RIGHT in self.held_keys
        throttle = 1 if forward else -1 if reverse else 0
        rudder = -1 if left and not right else 1 if right and not left else 0
        controls = (throttle, rudder)
        if force or controls != self.last_controls:
            self.connection.send(
                t="helm", throttle=throttle, rudder=rudder,
            )
            self.last_controls = controls

    def handle_key(self, key: int, modifiers: int) -> None:
        boarding = (self.state or {}).get("boarding")
        if boarding:
            phase = boarding.get("phase")
            if phase == "duel":
                actions = {
                    pygame.K_1: "attack",
                    pygame.K_2: "parry",
                    pygame.K_3: "feint",
                }
                if key in actions:
                    self.connection.send(t="duel", action=actions[key])
                return
            if phase == "victory":
                if key == pygame.K_1:
                    self.connection.send(t="boarding_choice", choice="capture")
                elif key == pygame.K_2:
                    self.connection.send(t="boarding_choice", choice="plunder")
                return
            if phase in ("complete", "defeat"):
                if key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
                    self.connection.send(t="boarding_choice", choice="leave")
                return

        if key in (pygame.K_w, pygame.K_a, pygame.K_s, pygame.K_d,
                   pygame.K_UP, pygame.K_DOWN, pygame.K_LEFT, pygame.K_RIGHT):
            self.held_keys.add(key)
            self._send_controls()
            return
        if key == pygame.K_b:
            self.connection.send(t="board")
        elif key == pygame.K_e:
            self.connection.send(t="dock")
            self._send_controls(force=True)
        elif key == pygame.K_h:
            self.connection.send(t="hire")
        elif key == pygame.K_r:
            self.connection.send(t="repair")
        elif key == pygame.K_SPACE:
            self.connection.send(t="fire")
        elif key == pygame.K_F1:
            self.show_help = not self.show_help
        elif pygame.K_1 <= key <= pygame.K_6:
            if self.state and self.state.get("docked_port"):
                index = key - pygame.K_1
                market = self.state.get("market", [])
                if index < len(market):
                    action = "sell" if modifiers & pygame.KMOD_SHIFT else "buy"
                    self.connection.send(
                        t=action, item=market[index]["id"], quantity=5,
                    )

    def handle_key_up(self, key: int) -> None:
        if key in self.held_keys:
            self.held_keys.remove(key)
            self._send_controls()

    def _map_transform(self, rect: pygame.Rect) -> MapTransform:
        if not self.world:
            return MapTransform(1.0, float(rect.x), float(rect.y), 0.0)
        world_width = max(1.0, float(self.world["width"]))
        world_height = max(1.0, float(self.world["height"]))
        span = world_width + world_height
        # An isometric rectangle has a 2:1 aspect ratio.
        scale = min(rect.width / span, rect.height / (span * 0.5))
        projected_width = span * scale
        projected_height = span * 0.5 * scale
        offset_x = rect.x + (rect.width - projected_width) / 2
        offset_y = rect.y + (rect.height - projected_height) / 2
        return MapTransform(scale, offset_x, offset_y, world_height)

    @staticmethod
    def _point(
        x: float, y: float, transform: MapTransform,
    ) -> tuple[int, int]:
        return transform.project(x, y)

    @staticmethod
    def _ellipse_points(
        x: float,
        y: float,
        rx: float,
        ry: float,
        transform: MapTransform,
        *,
        phase: float = 0.0,
        segments: int = 56,
    ) -> list[tuple[int, int]]:
        points = []
        for index in range(segments):
            angle = math.tau * index / segments
            ripple = 1.0 + 0.022 * math.sin(3 * angle + phase)
            ripple += 0.014 * math.cos(5 * angle - phase)
            points.append(transform.project(
                x + math.cos(angle) * rx * ripple,
                y + math.sin(angle) * ry * ripple,
            ))
        return points

    @staticmethod
    def _ship_point(
        ship: dict[str, Any],
        local_x: float,
        local_y: float,
        transform: MapTransform,
    ) -> tuple[int, int]:
        heading = float(ship.get("heading", 0.0))
        cosine, sine = math.cos(heading), math.sin(heading)
        world_x = float(ship["x"]) + local_x * cosine - local_y * sine
        world_y = float(ship["y"]) + local_x * sine + local_y * cosine
        return transform.project(world_x, world_y)

    @classmethod
    def _ship_polygon(
        cls,
        ship: dict[str, Any],
        coordinates: tuple[tuple[float, float], ...],
        transform: MapTransform,
    ) -> list[tuple[int, int]]:
        return [
            cls._ship_point(ship, x, y, transform)
            for x, y in coordinates
        ]

    def _draw_island(
        self,
        screen: pygame.Surface,
        island: dict[str, Any],
        transform: MapTransform,
        label_font: pygame.font.Font,
    ) -> None:
        x, y = float(island["x"]), float(island["y"])
        rx, ry = float(island["rx"]), float(island["ry"])
        phase = sum(ord(char) for char in island["id"]) * 0.17

        # A layered shoreline gives each island a raised, hand-painted edge.
        outer = self._ellipse_points(
            x, y, rx + 44, ry + 32, transform, phase=phase,
        )
        shallows = self._ellipse_points(
            x, y, rx + 25, ry + 17, transform, phase=phase + 0.3,
        )
        land = self._ellipse_points(
            x, y, rx + 5, ry + 3, transform, phase=phase + 0.7,
        )
        pygame.draw.polygon(screen, SAND, outer)
        pygame.draw.lines(screen, (235, 213, 158), True, outer, 2)
        pygame.draw.polygon(screen, SHALLOW, shallows)
        pygame.draw.polygon(screen, ISLAND_GREEN, land)
        pygame.draw.lines(screen, ISLAND_DARK, True, land, 2)

        # Low hills and a few irregular groves break up the flat green surface.
        hill = self._ellipse_points(
            x - rx * 0.16, y - ry * 0.12,
            rx * 0.53, ry * 0.43, transform, phase=phase + 1.2,
        )
        hill_light = self._ellipse_points(
            x + rx * 0.20, y + ry * 0.17,
            rx * 0.25, ry * 0.21, transform, phase=phase + 2.1,
        )
        pygame.draw.polygon(screen, ISLAND_DARK, hill)
        pygame.draw.polygon(screen, ISLAND_LIGHT, hill_light)
        pygame.draw.lines(screen, (126, 157, 101), False, hill, 1)

        tree_radius = max(3, min(6, round(5 * transform.scale / 0.35)))
        groves = (
            (-0.38, -0.22), (-0.17, -0.38), (0.13, -0.34),
            (0.34, -0.12), (0.27, 0.24), (-0.04, 0.30),
            (-0.30, 0.13), (0.04, -0.02),
        )
        for index, (dx, dy) in enumerate(groves):
            tree_x = x + rx * dx
            tree_y = y + ry * dy
            center = transform.project(tree_x, tree_y)
            radius = tree_radius if index % 3 else tree_radius + 1
            pygame.draw.ellipse(
                screen, (41, 75, 58),
                pygame.Rect(center[0] - radius + 1, center[1] - 1,
                            radius * 2 + 2, radius + 4),
            )
            pygame.draw.line(
                screen, (91, 67, 43),
                (center[0], center[1] + 2),
                (center[0], center[1] - radius), 2,
            )
            canopy = (44, 91, 61) if index % 2 else (59, 108, 68)
            pygame.draw.circle(
                screen, canopy,
                (center[0], center[1] - radius // 2), radius,
            )
            pygame.draw.circle(
                screen, (94, 137, 79),
                (center[0] - radius // 3, center[1] - radius),
                max(1, radius // 2),
            )

        center = transform.project(x, y)
        label = label_font.render(island["name"], True, WHITE)
        label_y = center[1] + round((rx + ry) * 0.19 * transform.scale) + 10
        label_rect = label.get_rect(center=(center[0], label_y))
        backing = label_rect.inflate(12, 6)
        pygame.draw.rect(screen, (15, 47, 54), backing, border_radius=5)
        pygame.draw.rect(screen, (93, 130, 102), backing, 1, border_radius=5)
        screen.blit(label, label_rect)

    @staticmethod
    def _draw_harbor_house(
        screen: pygame.Surface,
        x: float,
        y: float,
        size: float,
        transform: MapTransform,
        roof_color: tuple[int, int, int],
    ) -> None:
        footprint = (
            (x - size, y - size * 0.7),
            (x + size, y - size * 0.7),
            (x + size, y + size * 0.7),
            (x - size, y + size * 0.7),
        )
        base = [transform.project(px, py) for px, py in footprint]
        roof = [(px, py - 7) for px, py in base]
        # Two visible walls and a raised roof make a tiny isometric building.
        pygame.draw.polygon(
            screen, (119, 82, 58), [base[1], base[2], roof[2], roof[1]],
        )
        pygame.draw.polygon(
            screen, (155, 105, 68), [base[2], base[3], roof[3], roof[2]],
        )
        pygame.draw.polygon(screen, roof_color, roof)
        pygame.draw.lines(screen, WOOD_DARK, True, roof, 1)

    def _draw_port(
        self,
        screen: pygame.Surface,
        port: dict[str, Any],
        islands: list[dict[str, Any]],
        transform: MapTransform,
        label_font: pygame.font.Font,
    ) -> None:
        if not islands:
            return
        px, py = float(port["x"]), float(port["y"])
        nearest = min(
            islands,
            key=lambda item: (float(item["x"]) - px) ** 2
            + (float(item["y"]) - py) ** 2,
        )
        dx = px - float(nearest["x"])
        dy = py - float(nearest["y"])
        distance = max(1.0, math.hypot(dx, dy))
        outward_x, outward_y = dx / distance, dy / distance
        side_x, side_y = -outward_y, outward_x

        # Wooden jetty: a narrow isometric footprint with cross-planks and posts.
        start = (px - side_x * 9, py - side_y * 9)
        start_far = (px + side_x * 9, py + side_y * 9)
        end = (px + outward_x * 48 - side_x * 5,
               py + outward_y * 48 - side_y * 5)
        end_far = (px + outward_x * 48 + side_x * 5,
                   py + outward_y * 48 + side_y * 5)
        jetty = [transform.project(*point) for point in (start, end, end_far, start_far)]
        pygame.draw.polygon(screen, WOOD, jetty)
        pygame.draw.lines(screen, WOOD_DARK, True, jetty, 2)
        for fraction in (0.30, 0.58, 0.84):
            plank_x = px + outward_x * (48 * fraction)
            plank_y = py + outward_y * (48 * fraction)
            a = transform.project(
                plank_x - side_x * 5, plank_y - side_y * 5,
            )
            b = transform.project(
                plank_x + side_x * 5, plank_y + side_y * 5,
            )
            pygame.draw.line(screen, WOOD_LIGHT, a, b, 2)

        # A couple of small waterfront buildings give the port a readable scale.
        house_x = px - outward_x * 16
        house_y = py - outward_y * 16
        self._draw_harbor_house(
            screen,
            house_x + side_x * 23,
            house_y + side_y * 23,
            8,
            transform,
            (151, 76, 57),
        )
        self._draw_harbor_house(
            screen,
            house_x - side_x * 20,
            house_y - side_y * 20,
            7,
            transform,
            (194, 145, 78),
        )

        point = transform.project(px, py)
        pygame.draw.circle(screen, (7, 37, 48), point, 9)
        pygame.draw.circle(screen, GOLD, point, 7, 2)
        pygame.draw.circle(screen, WHITE, point, 2)
        label = label_font.render(port["name"], True, GOLD)
        label_rect = label.get_rect(midleft=(point[0] + 12, point[1] - 12))
        backing = label_rect.inflate(10, 6)
        pygame.draw.rect(screen, (12, 39, 52), backing, border_radius=4)
        pygame.draw.rect(screen, (105, 91, 66), backing, 1, border_radius=4)
        screen.blit(label, label_rect)

    def _draw_ship(
        self,
        screen: pygame.Surface,
        player: dict[str, Any],
        transform: MapTransform,
        name_font: pygame.font.Font,
    ) -> None:
        ship = player["ship"]
        is_self = bool(player.get("self"))
        center = transform.project(float(ship["x"]), float(ship["y"]))

        # Wake trails behind the stern and fades into the water.
        speed = float(ship.get("speed", 0.0))
        if speed > 8:
            wake_color = (87, 158, 169) if is_self else (73, 132, 145)
            for side in (-1, 1):
                wake_start = self._ship_point(
                    ship, -45, side * 9, transform,
                )
                wake_end = self._ship_point(
                    ship, -83 - min(speed * 0.09, 15), side * 15, transform,
                )
                pygame.draw.line(screen, wake_color, wake_start, wake_end, 2)

        hull_shape = (
            (48, 0), (34, -9), (15, -14), (-24, -14),
            (-40, -8), (-46, 0), (-40, 8), (-24, 14),
            (15, 14), (34, 9),
        )
        deck_shape = (
            (35, 0), (24, -6), (12, -10), (-24, -10),
            (-35, -5), (-39, 0), (-35, 5), (-24, 10),
            (12, 10), (24, 6),
        )
        hull = self._ship_polygon(ship, hull_shape, transform)
        deck = self._ship_polygon(ship, deck_shape, transform)
        shadow = [(x + 2, y + 5) for x, y in hull]
        pygame.draw.polygon(screen, (5, 29, 39), shadow)
        is_enemy = bool(player.get("enemy"))
        hull_color = (
            (66, 42, 39) if is_enemy
            else (101, 54, 37) if is_self
            else (72, 66, 57)
        )
        deck_color = (
            (145, 105, 83) if is_enemy
            else (188, 132, 75) if is_self
            else (157, 148, 119)
        )
        pygame.draw.polygon(screen, hull_color, hull)
        pygame.draw.lines(screen, WOOD_DARK, True, hull, 2)
        pygame.draw.polygon(screen, deck_color, deck)
        pygame.draw.lines(screen, (226, 178, 111), True, deck, 1)

        # Planks and a stern cabin make the hull read as a vessel, not a cursor.
        for local_x in (17, 5, -8, -21):
            a = self._ship_point(ship, local_x, -8, transform)
            b = self._ship_point(ship, local_x, 8, transform)
            pygame.draw.line(screen, (132, 86, 54), a, b, 1)

        # Visible gunports on both broadsides: their position matches
        # the server-side muzzle coordinates used for cannonball spawns.
        for local_x in (-19, 0, 19):
            for side in (-1, 1):
                gunport = self._ship_point(
                    ship, local_x, side * 13.5, transform,
                )
                pygame.draw.circle(screen, (42, 34, 29), gunport, 2)
                pygame.draw.circle(screen, (218, 180, 119), gunport, 1)
        cabin = self._ship_polygon(
            ship,
            ((-31, -6), (-17, -6), (-13, 0), (-17, 6), (-31, 6)),
            transform,
        )
        pygame.draw.polygon(screen, (109, 72, 50), cabin)
        pygame.draw.lines(screen, (65, 45, 35), True, cabin, 1)
        cabin_roof = self._ship_polygon(
            ship,
            ((-29, -5), (-18, -5), (-15, 0), (-18, 5), (-29, 5)),
            transform,
        )
        pygame.draw.polygon(screen, (213, 174, 116), cabin_roof)

        # Two upright canvas sails and masts complete the recognizable ship silhouette.
        heading = float(ship.get("heading", 0.0))
        forward_x = math.cos(heading) - math.sin(heading)
        forward_y = 0.5 * (math.cos(heading) + math.sin(heading))
        magnitude = max(0.001, math.hypot(forward_x, forward_y))
        axis_x, axis_y = forward_x / magnitude, forward_y / magnitude
        for local_x, half_width, mast_height in ((5, 10, 20), (23, 7, 13)):
            base = self._ship_point(ship, local_x, 0, transform)
            left = (
                round(base[0] - axis_x * half_width),
                round(base[1] - axis_y * half_width - 2),
            )
            right = (
                round(base[0] + axis_x * half_width),
                round(base[1] + axis_y * half_width - 2),
            )
            top = (
                round(base[0] + axis_x * 1.5),
                base[1] - mast_height,
            )
            sail = (top, left, right)
            pygame.draw.polygon(screen, SAIL, sail)
            pygame.draw.lines(screen, (173, 151, 116), True, sail, 1)
            pygame.draw.line(screen, WOOD_DARK, base, top, 2)
            pygame.draw.circle(screen, (226, 195, 139), base, 2)

        # A small pennant marks the bow; its direction follows the ship heading.
        bow = self._ship_point(ship, 43, 0, transform)
        flag = [
            (bow[0] - round(axis_x * 4), bow[1] - round(axis_y * 4) - 5),
            (bow[0] + round(axis_x * 7), bow[1] + round(axis_y * 7) - 4),
            (bow[0] + round(axis_x * 1), bow[1] + round(axis_y * 1) + 1),
        ]
        flag_color = RED if is_self or is_enemy else (105, 137, 151)
        pygame.draw.polygon(screen, flag_color, flag)

        if is_self:
            halo = pygame.Rect(0, 0, 54, 36)
            halo.center = (center[0], center[1] + 1)
            pygame.draw.ellipse(screen, GOLD, halo, 1)

        name = str(player.get("name", ship.get("name", "Корабль")))
        label = name_font.render(name, True, GOLD if is_self else WHITE)
        label_bg = label.get_rect(midbottom=(center[0], center[1] - 25)).inflate(9, 5)
        pygame.draw.rect(screen, (9, 35, 47), label_bg, border_radius=4)
        screen.blit(label, label.get_rect(center=label_bg.center))

        if is_enemy:
            ratio = max(0.0, min(
                1.0,
                float(ship.get("hull", 0)) / max(1.0, float(ship.get("max_hull", 1))),
            ))
            bar = pygame.Rect(center[0] - 23, center[1] + 25, 46, 5)
            pygame.draw.rect(screen, (37, 32, 31), bar, border_radius=2)
            fill = pygame.Rect(bar.x, bar.y, round(bar.width * ratio), bar.height)
            if fill.width:
                pygame.draw.rect(screen, RED, fill, border_radius=2)
            pygame.draw.rect(screen, (208, 176, 150), bar, 1, border_radius=2)

    @staticmethod
    def _draw_projectile(
        screen: pygame.Surface,
        projectile: dict[str, Any],
        transform: MapTransform,
    ) -> None:
        x, y = float(projectile["x"]), float(projectile["y"])
        vx, vy = float(projectile["vx"]), float(projectile["vy"])
        point = transform.project(x, y)
        trail = transform.project(x - vx * 0.035, y - vy * 0.035)
        pygame.draw.line(screen, (64, 46, 35), trail, point, 3)
        pygame.draw.circle(screen, (27, 29, 29), point, 4)
        pygame.draw.circle(screen, (211, 176, 119), point, 2)

    def draw_map(self, screen: pygame.Surface, rect: pygame.Rect) -> None:
        pygame.draw.rect(screen, OCEAN_DEEP, rect, border_radius=9)
        pygame.draw.rect(screen, PANEL_EDGE, rect, width=2, border_radius=9)
        if not self.world:
            return

        transform = self._map_transform(rect)
        world_w = float(self.world["width"])
        world_h = float(self.world["height"])
        diamond = [
            transform.project(0, 0),
            transform.project(world_w, 0),
            transform.project(world_w, world_h),
            transform.project(0, world_h),
        ]
        old_clip = screen.get_clip()
        screen.set_clip(rect)
        pygame.draw.polygon(screen, OCEAN, diamond)
        pygame.draw.lines(screen, (69, 133, 139), True, diamond, 2)

        # Deterministic short wave strokes stay aligned with the isometric sea.
        for index in range(245):
            x = (index * 149 + 37) % int(world_w)
            y = (index * 83 + 19) % int(world_h)
            start = transform.project(x, y)
            end = transform.project(x + 27, y - 7)
            color = WAVE_LIGHT if index % 5 == 0 else WAVE
            pygame.draw.line(screen, color, start, end, 1)
            if index % 11 == 0:
                dot = transform.project(x + 9, y + 6)
                pygame.draw.circle(screen, (70, 130, 139), dot, 1)

        island_font = pygame.font.SysFont("DejaVu Sans", 12, bold=True)
        port_font = pygame.font.SysFont("DejaVu Sans", 12, bold=True)
        ship_font = pygame.font.SysFont("DejaVu Sans", 11, bold=True)
        islands = self.world.get("islands", [])
        for island in sorted(islands, key=lambda item: item["x"] + item["y"]):
            self._draw_island(screen, island, transform, island_font)

        for port in self.world.get("ports", []):
            self._draw_port(screen, port, islands, transform, port_font)

        state = self.state or {}
        own_player = next(
            (item for item in state.get("players", []) if item.get("self")),
            None,
        )
        if own_player is not None:
            own_ship = own_player["ship"]
            range_ring = self._ellipse_points(
                float(own_ship["x"]), float(own_ship["y"]),
                650.0, 650.0, transform, segments=96,
            )
            pygame.draw.lines(screen, (212, 177, 103), True, range_ring, 1)
            own_center = transform.project(
                float(own_ship["x"]), float(own_ship["y"]),
            )
            pygame.draw.circle(screen, (235, 197, 117), own_center, 3)

        players = state.get("players", [])
        for player in sorted(
            players,
            key=lambda item: item["ship"]["x"] + item["ship"]["y"],
        ):
            self._draw_ship(screen, player, transform, ship_font)

        enemies = state.get("enemies", [])
        for enemy in sorted(enemies, key=lambda item: item["x"] + item["y"]):
            self._draw_ship(
                screen,
                {"name": enemy["name"], "ship": enemy, "self": False, "enemy": True},
                transform,
                ship_font,
            )

        # Projectiles must be drawn after ships. Otherwise the hull covers the
        # first frames of a broadside and makes the cannonballs appear to emerge
        # from the bow as soon as they become visible beyond the sprite.
        for projectile in state.get("projectiles", []):
            self._draw_projectile(screen, projectile, transform)

        # A compact compass reinforces the chart-like presentation.
        compass_x, compass_y = rect.right - 34, rect.y + 34
        pygame.draw.circle(screen, (9, 38, 51), (compass_x, compass_y), 19)
        pygame.draw.circle(screen, (94, 139, 143), (compass_x, compass_y), 19, 1)
        pygame.draw.polygon(
            screen, GOLD,
            ((compass_x, compass_y - 13),
             (compass_x - 4, compass_y + 3),
             (compass_x, compass_y),
             (compass_x + 4, compass_y + 3)),
        )
        pygame.draw.line(
            screen, WHITE, (compass_x, compass_y),
            (compass_x, compass_y + 12), 1,
        )
        north = ship_font.render("N", True, WHITE)
        screen.blit(north, north.get_rect(midbottom=(compass_x, compass_y - 21)))

        screen.set_clip(old_clip)

    def draw_boarding_overlay(
        self,
        screen: pygame.Surface,
        boarding: dict[str, Any],
    ) -> None:
        width, height = screen.get_size()
        shade = pygame.Surface((width, height), pygame.SRCALPHA)
        shade.fill((3, 12, 19, 205))
        screen.blit(shade, (0, 0))

        panel = pygame.Rect(0, 0, min(720, width - 48), min(430, height - 48))
        panel.center = (width // 2, height // 2)
        pygame.draw.rect(screen, (10, 31, 43), panel, border_radius=12)
        pygame.draw.rect(screen, (174, 133, 75), panel, 2, border_radius=12)

        title_font = pygame.font.SysFont("DejaVu Sans", 27, bold=True)
        heading_font = pygame.font.SysFont("DejaVu Sans", 18, bold=True)
        body_font = pygame.font.SysFont("DejaVu Sans", 15)
        small_font = pygame.font.SysFont("DejaVu Sans", 13)
        phase = boarding.get("phase")
        title = (
            "АБОРДАЖ: ДУЭЛЬ КАПИТАНОВ" if phase == "duel"
            else "ПОБЕДА В АБОРДАЖЕ" if phase == "victory"
            else "АБОРДАЖ ЗАВЕРШЁН" if phase == "complete"
            else "ПОРАЖЕНИЕ В АБОРДАЖЕ"
        )
        title_surface = title_font.render(title, True, (238, 194, 104))
        screen.blit(title_surface, title_surface.get_rect(
            midtop=(panel.centerx, panel.y + 20),
        ))
        subtitle = body_font.render(
            f"Противник: {boarding.get('enemy_name', 'неизвестный корабль')}  •  "
            f"Раунд: {boarding.get('round', 0)}",
            True, (225, 225, 211),
        )
        screen.blit(subtitle, subtitle.get_rect(
            midtop=(panel.centerx, panel.y + 62),
        ))

        def draw_bar(x: int, y: int, label: str, value: int, maximum: int) -> None:
            text = body_font.render(f"{label}: {value}/{maximum}", True, (235, 231, 211))
            screen.blit(text, (x, y))
            bar = pygame.Rect(x, y + 23, 280, 12)
            pygame.draw.rect(screen, (48, 47, 43), bar, border_radius=5)
            fill = pygame.Rect(
                bar.x, bar.y,
                round(bar.width * max(0, min(1, value / max(1, maximum)))),
                bar.height,
            )
            if fill.width:
                pygame.draw.rect(screen, (164, 83, 68), fill, border_radius=5)
            pygame.draw.rect(screen, (118, 127, 120), bar, 1, border_radius=5)

        draw_bar(panel.x + 42, panel.y + 105, "Ваше здоровье", int(boarding.get("player_health", 0)), 100)
        draw_bar(panel.x + 398, panel.y + 105, "Капитан противника", int(boarding.get("enemy_health", 0)), 100)

        status = (
            f"Ваша команда: {boarding.get('player_crew', 0)}   "
            f"Мораль: {boarding.get('player_morale', 0)}"
        )
        enemy_status = (
            f"Команда врага: {boarding.get('enemy_crew', 0)}   "
            f"Мораль: {boarding.get('enemy_morale', 0)}"
        )
        screen.blit(body_font.render(status, True, (220, 226, 218)), (panel.x + 42, panel.y + 158))
        screen.blit(body_font.render(enemy_status, True, (220, 226, 218)), (panel.x + 398, panel.y + 158))

        for index, line in enumerate(boarding.get("log", [])[-4:]):
            surface = small_font.render(str(line), True, (207, 212, 204))
            screen.blit(surface, (panel.x + 42, panel.y + 205 + index * 23))

        if phase == "duel":
            hint = "1 — Атака (бьёт финт)    2 — Парирование (бьёт атаку)    3 — Финт (бьёт защиту)"
        elif phase == "victory":
            hint = "1 — Захватить корабль и добавить его в призы    2 — Забрать добычу"
        else:
            hint = "Enter — вернуться к управлению кораблём"
        hint_surface = heading_font.render(hint, True, (238, 194, 104))
        hint_rect = hint_surface.get_rect(
            midbottom=(panel.centerx, panel.bottom - 22),
        )
        if hint_rect.width > panel.width - 32:
            hint_surface = small_font.render(hint, True, (238, 194, 104))
            hint_rect = hint_surface.get_rect(midbottom=(panel.centerx, panel.bottom - 22))
        screen.blit(hint_surface, hint_rect)

    def draw(self, screen: pygame.Surface, fonts: tuple[pygame.font.Font, ...]) -> None:
        font, small, tiny = fonts
        width, height = screen.get_size()
        screen.fill(NAVY)

        top = pygame.Rect(24, 18, width - 48, 54)
        pygame.draw.rect(screen, PANEL, top, border_radius=8)
        pygame.draw.rect(screen, PANEL_EDGE, top, 1, border_radius=8)
        title = font.render("PIRATES", True, GOLD)
        screen.blit(title, (top.x + 16, top.y + 10))

        captain = (self.state or {}).get("captain", {})
        ship = (self.state or {}).get("ship", {})
        near = (self.state or {}).get("near_port")
        docked_id = (self.state or {}).get("docked_port")
        docked_name = next(
            (p["name"] for p in (self.world or {}).get("ports", [])
             if p["id"] == docked_id),
            None,
        )
        cannon_cooldown = float(ship.get("cannon_cooldown", 0.0))
        cannon_status = (
            "готовы" if cannon_cooldown <= 0.05
            else f"{cannon_cooldown:.1f}с"
        )
        info = (
            f"{captain.get('name', self.name)}   "
            f"Золото: {captain.get('gold', '—')}   "
            f"Команда: {captain.get('crew', '—')}   "
            f"Корпус: {ship.get('hull', '—')}/{ship.get('max_hull', '—')}   "
            f"Ход: {round(ship.get('speed', 0))}   "
            f"Пушки: {cannon_status}   Дальность: 650"
        )
        info_surface = small.render(info, True, WHITE)
        screen.blit(info_surface, (top.x + 150, top.y + 17))
        place = f"В порту: {docked_name}" if docked_name else (
            f"Рядом: {near['name']}" if near else "Открытое море"
        )
        place_surface = tiny.render(place, True, GOLD if docked_name else MUTED)
        screen.blit(place_surface, (top.right - place_surface.get_width() - 16, top.y + 20))

        map_rect = pygame.Rect(24, 84, width - 48, height - 184)
        self.draw_map(screen, map_rect)

        bottom = pygame.Rect(24, height - 88, width - 48, 66)
        pygame.draw.rect(screen, PANEL, bottom, border_radius=8)
        pygame.draw.rect(screen, PANEL_EDGE, bottom, 1, border_radius=8)

        if docked_id:
            market = (self.state or {}).get("market", [])
            market_text = "   ".join(
                f"{index + 1} {item['name']} {item['price']}/{item['sell_price']}g ({item['stock']})"
                for index, item in enumerate(market)
            )
            market_surface = small.render(market_text, True, GOLD)
            screen.blit(market_surface, (bottom.x + 14, bottom.y + 8))
            hint = "1–6 купить   Shift+1–6 продать   H команда   R ремонт   E выйти"
        else:
            hint = "W/↑ ход   S/↓ тормоз   A/← D/→ поворот   E швартовка   Space — залп   B — абордаж рядом с врагом   F1 помощь"
        hint_surface = tiny.render(hint, True, MUTED)
        screen.blit(hint_surface, (bottom.x + 14, bottom.y + 42))

        if self.messages:
            message = tiny.render(self.messages[-1], True, WHITE)
            screen.blit(message, (map_rect.x + 12, map_rect.bottom - 24))

        if self.show_help and not (self.state or {}).get("boarding"):
            help_rect = pygame.Rect(map_rect.x + 14, map_rect.y + 14, 352, 116)
            pygame.draw.rect(screen, PANEL, help_rect, border_radius=6)
            pygame.draw.rect(screen, PANEL_EDGE, help_rect, 1, border_radius=6)
            lines = (
                "ПЕРВОЕ ПУТЕШЕСТВИЕ",
                "Вы начинаете в Port Azure.",
                "E — выйти из порта, WASD — управлять.",
                "Space — дать залп из бортовых пушек.",
                "F1 — скрыть эту подсказку.",
            )
            for index, line in enumerate(lines):
                color = GOLD if index == 0 else WHITE
                text = tiny.render(line, True, color)
                screen.blit(text, (help_rect.x + 12, help_rect.y + 8 + index * 20))

        boarding = (self.state or {}).get("boarding")
        if boarding:
            self.draw_boarding_overlay(screen, boarding)

    def run(self) -> int:
        pygame.init()
        screen = pygame.display.set_mode((1280, 800), pygame.RESIZABLE)
        pygame.display.set_caption("Pirates — Caribbean Seas")
        fonts = (
            pygame.font.SysFont("DejaVu Sans", 19, bold=True),
            pygame.font.SysFont("DejaVu Sans", 15),
            pygame.font.SysFont("DejaVu Sans", 12),
        )
        clock = pygame.time.Clock()

        try:
            while self.running:
                for event in pygame.event.get():
                    if event.type == pygame.QUIT:
                        self.running = False
                    elif event.type == pygame.KEYDOWN:
                        if event.key == pygame.K_ESCAPE:
                            self.running = False
                        elif not is_key_repeat(event):
                            self.handle_key(event.key, event.mod)
                    elif event.type == pygame.KEYUP:
                        self.handle_key_up(event.key)

                drain_packets(
                    self.connection,
                    self.handle_packet,
                    on_closed=lambda: setattr(self, "closed_by_server", True),
                )
                now = time.monotonic()
                if now - self.last_ping >= 10:
                    self.connection.send(t="ping")
                    self.last_ping = now
                if self.closed_by_server:
                    self.messages.append("Соединение с сервером потеряно.")
                    self.running = False

                self.draw(screen, fonts)
                pygame.display.flip()
                clock.tick(60)
        finally:
            self.close()
            pygame.quit()
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Клиент игры Pirates")
    parser.add_argument("host", nargs="?", default="127.0.0.1")
    parser.add_argument("port", nargs="?", type=int, default=7777)
    parser.add_argument("--name", default="Captain")
    args = parser.parse_args(argv)
    try:
        client = PiratesClient(args.host, args.port, args.name)
    except OSError as exc:
        print(
            f"Не удалось подключиться к серверу {args.host}:{args.port}: {exc}\n"
            "Сначала запустите server_main.py или используйте ./run.sh.",
            file=sys.stderr,
        )
        return 1
    return client.run()


if __name__ == "__main__":
    raise SystemExit(main())
