"""Pirates game rules implemented through the game-neutral engine contract."""

from __future__ import annotations

from math import atan2, ceil, cos, hypot, sin
from typing import Any

from engine.game_api import Game

from .world import Cannonball, EnemyShip, GOODS_BY_ID, Captain, SeaMap


class PirateGame(Game):
    """Server-authoritative sailing and port-trading game."""

    name = "pirates"
    protocol_version = 1
    per_player_keys = ("player", "current", "log")

    def __init__(self, *, tick_seconds: float = 0.1) -> None:
        if tick_seconds <= 0:
            raise ValueError("tick_seconds must be positive")
        self.tick_seconds = float(tick_seconds)
        self.sea: SeaMap | None = None
        self.sessions: dict[int, Any] = {}
        self.boardings: dict[int, dict[str, Any]] = {}

    def new_world(self, seed: int | None = None) -> dict[str, Any]:
        self.sea = SeaMap()
        return {"sea": self.sea}

    def start_level(self, shared: dict[str, Any]) -> SeaMap:
        return shared["sea"]

    def new_player(
        self, name: str, shared: dict[str, Any], *,
        start_level: Any | None = None,
    ) -> Captain:
        return Captain(name)

    def on_join(self, session: Any) -> None:
        self.sessions[session.id] = session
        session.view["log"].append(
            "Добро пожаловать в архипелаг. Отдайте швартовы клавишей E."
        )

    def on_leave(self, session: Any) -> None:
        self.sessions.pop(session.id, None)
        encounter = self.boardings.pop(session.id, None)
        if encounter is not None and self.sea is not None:
            enemy = next(
                (item for item in self.sea.enemies
                 if item.id == encounter["enemy_id"]),
                None,
            )
            if enemy is not None and not enemy.sunk and not enemy.captured:
                enemy.cannon_cooldown = max(enemy.cannon_cooldown, 1.0)

    def tick_systems(self):
        return (
            ("navigation", self._advance_navigation),
            ("combat", self._advance_combat),
        )

    def commands(self):
        return {
            "helm": self._command_helm,
            "dock": self._command_dock,
            "buy": self._command_buy,
            "sell": self._command_sell,
            "hire": self._command_hire,
            "repair": self._command_repair,
            "fire": self._command_fire,
            "board": self._command_board,
            "duel": self._command_duel,
            "boarding_choice": self._command_boarding_choice,
        }

    def serialize_welcome(self, session: Any | None = None) -> dict[str, Any]:
        if self.sea is None:
            return {}
        return {"game": self.name, "world": self.sea.to_dict()}

    def serialize_state(self, session: Any) -> dict[str, Any]:
        captain: Captain = session.view["player"]
        ship = captain.ship
        sea = self.sea
        assert sea is not None

        nearby, distance = sea.nearest_port(ship.x, ship.y)
        port_id = captain.docked_port
        market_port = sea.ports.get(port_id) if port_id else None
        players = []
        for other in self.sessions.values():
            other_captain: Captain = other.view["player"]
            other_ship = other_captain.ship
            players.append({
                "id": other.id,
                "name": other_captain.name,
                # Other captains are visible at sea, but their cargo and gold
                # remain private to their own player state.
                "ship": {
                    "name": other_ship.name,
                    "x": round(other_ship.x, 2),
                    "y": round(other_ship.y, 2),
                    "heading": round(other_ship.heading, 4),
                    "speed": round(other_ship.speed, 1),
                    "hull": other_ship.hull,
                    "max_hull": other_ship.max_hull,
                },
                "self": other.id == session.id,
            })

        return {
            "t": "state",
            "tick": sea.tick,
            "captain": captain.to_dict(),
            "ship": ship.to_dict(),
            "players": players,
            "enemies": [enemy.to_dict() for enemy in sea.enemies],
            "projectiles": [projectile.to_dict() for projectile in sea.projectiles],
            "docked_port": port_id,
            "near_port": (
                {"id": nearby.id, "name": nearby.name, "distance": round(distance)}
                if nearby is not None and distance <= sea.dock_radius * 1.8
                else None
            ),
            "market": market_port.market_rows() if market_port else [],
            "boarding": self._serialize_boarding(session.id),
        }

    def _advance_navigation(self, shared: dict[str, Any]) -> None:
        sea: SeaMap = shared["sea"]
        sea.tick += 1
        dt = self.tick_seconds

        for session in tuple(self.sessions.values()):
            captain: Captain = session.view["player"]
            ship = captain.ship
            if (
                session.id in self.boardings
                or captain.docked_port is not None
                or ship.hull <= 0
            ):
                ship.speed = 0.0
                ship.throttle = 0
                ship.rudder = 0
                continue

            if ship.rudder:
                ship.heading += ship.rudder * ship.turn_rate * dt
                ship.heading = (ship.heading + 3.141592653589793) % (
                    2 * 3.141592653589793
                ) - 3.141592653589793

            if ship.throttle > 0:
                ship.speed = min(
                    ship.max_speed, ship.speed + ship.acceleration * dt,
                )
            elif ship.throttle < 0:
                ship.speed = max(0.0, ship.speed - ship.acceleration * 2.2 * dt)
            else:
                ship.speed = max(0.0, ship.speed - 5.0 * dt)

            old_x, old_y = ship.x, ship.y
            new_x = max(
                12.0,
                min(sea.width - 12.0, old_x + cos(ship.heading) * ship.speed * dt),
            )
            new_y = max(
                12.0,
                min(sea.height - 12.0, old_y + sin(ship.heading) * ship.speed * dt),
            )

            # Sweep the movement segment so a larger server tick cannot tunnel
            # through a narrow island between two simulation updates.
            distance = hypot(new_x - old_x, new_y - old_y)
            steps = max(1, ceil(distance / 8.0))
            collision = None
            for index in range(1, steps + 1):
                fraction = index / steps
                sample_x = old_x + (new_x - old_x) * fraction
                sample_y = old_y + (new_y - old_y) * fraction
                collision = next(
                    (island for island in sea.islands if island.blocks(sample_x, sample_y)),
                    None,
                )
                if collision is not None:
                    break

            if collision is not None:
                ship.x, ship.y = old_x, old_y
                ship.speed = 0.0
                ship.throttle = 0
                session.view["log"].append(
                    f"Корабль остановлен у берегов: {collision.name}."
                )
            else:
                ship.x, ship.y = new_x, new_y

    def _serialize_boarding(self, session_id: int) -> dict[str, Any] | None:
        encounter = self.boardings.get(session_id)
        if encounter is None:
            return None
        return {
            "phase": encounter["phase"],
            "enemy_name": encounter["enemy_name"],
            "round": encounter["round"],
            "player_health": encounter["player_health"],
            "enemy_health": encounter["enemy_health"],
            "player_crew": encounter["player_crew"],
            "enemy_crew": encounter["enemy_crew"],
            "player_morale": encounter["player_morale"],
            "enemy_morale": encounter["enemy_morale"],
            "last_player_action": encounter["last_player_action"],
            "last_enemy_action": encounter["last_enemy_action"],
            "outcome": encounter["outcome"],
            "log": list(encounter["log"][-5:]),
        }

    def _command_board(self, session: Any, message: dict[str, Any]) -> None:
        if session.id in self.boardings:
            self._say(session, "Вы уже участвуете в абордаже.")
            return
        captain: Captain = session.view["player"]
        ship = captain.ship
        if captain.docked_port is not None or ship.hull <= 0:
            self._say(session, "Начать абордаж можно только в открытом море.")
            return

        assert self.sea is not None
        available = [
            enemy for enemy in self.sea.enemies
            if not enemy.sunk and not enemy.captured
            and not any(
                item["enemy_id"] == enemy.id
                for item in self.boardings.values()
            )
        ]
        if not available:
            self._say(session, "Рядом нет кораблей, с которыми можно сцепиться.")
            return

        enemy = min(
            available,
            key=lambda item: hypot(item.x - ship.x, item.y - ship.y),
        )
        distance = hypot(enemy.x - ship.x, enemy.y - ship.y)
        if distance > 92:
            self._say(
                session,
                "Для абордажа нужно подойти вплотную — не дальше 92 миль.",
            )
            return
        if max(ship.speed, enemy.speed) > 38:
            self._say(
                session,
                "Слишком большой ход для абордажа. Сбросьте скорость обоих кораблей.",
            )
            return

        ship.speed = 0.0
        ship.throttle = 0
        ship.rudder = 0
        enemy.speed = 0.0
        self.sea.projectiles = [
            projectile for projectile in self.sea.projectiles
            if not (
                (projectile.target_kind == "player"
                 and int(projectile.target_id) == session.id)
                or (projectile.target_kind == "enemy"
                    and str(projectile.target_id) == enemy.id)
            )
        ]
        self.boardings[session.id] = {
            "enemy_id": enemy.id,
            "enemy_name": enemy.name,
            "phase": "duel",
            "round": 0,
            "player_health": 100,
            "enemy_health": 100,
            "player_crew": captain.crew,
            "enemy_crew": enemy.crew,
            "player_morale": captain.morale,
            "enemy_morale": enemy.morale,
            "last_player_action": None,
            "last_enemy_action": None,
            "outcome": None,
            "log": [
                "Крюки сцепились! Команды сошлись на палубах.",
                "Исход абордажа решат бой команд и поединок капитанов.",
            ],
        }
        self._say(session, f"Абордаж! Вы сцепились с кораблём «{enemy.name}».")

    def _command_duel(self, session: Any, message: dict[str, Any]) -> None:
        encounter = self.boardings.get(session.id)
        if encounter is None or encounter["phase"] != "duel":
            self._say(session, "Сейчас вы не участвуете в поединке.")
            return
        action = message.get("action")
        if action not in ("attack", "parry", "feint"):
            self._say(session, "Неизвестный приём. Выберите атаку, парирование или финт.")
            return

        captain: Captain = session.view["player"]
        enemy = next(
            (item for item in self.sea.enemies
             if item.id == encounter["enemy_id"]),
            None,
        ) if self.sea is not None else None
        if enemy is None or enemy.sunk or enemy.captured:
            encounter["phase"] = "victory"
            encounter["outcome"] = "victory"
            encounter["log"].append("Противник больше не может продолжать бой.")
            return

        enemy_action = ("attack", "parry", "feint")[encounter["round"] % 3]
        defeats = {"attack": "feint", "feint": "parry", "parry": "attack"}
        player_wins = defeats[action] == enemy_action
        enemy_wins = defeats[enemy_action] == action

        if player_wins:
            encounter["enemy_health"] = max(0, encounter["enemy_health"] - 20)
            captain.morale = min(100, captain.morale + 3)
            enemy.morale = max(0, enemy.morale - 6)
            result_text = "Вы нашли брешь в защите противника и нанесли удар."
        elif enemy_wins:
            encounter["player_health"] = max(0, encounter["player_health"] - 18)
            captain.morale = max(0, captain.morale - 5)
            enemy.morale = min(100, enemy.morale + 2)
            result_text = "Противник перехватил инициативу и ранил вас."
        else:
            captain.morale = max(0, captain.morale - 1)
            enemy.morale = max(0, enemy.morale - 1)
            result_text = "Клинки встретились. Ни один капитан не получил преимущества."

        player_power = max(1.0, captain.crew * (0.55 + captain.morale / 200))
        enemy_power = max(1.0, enemy.crew * (0.55 + enemy.morale / 200))
        player_losses = max(1, min(4, round(2 * enemy_power / player_power)))
        enemy_losses = max(1, min(4, round(2 * player_power / enemy_power)))
        if player_wins:
            enemy_losses += 1
        elif enemy_wins:
            player_losses += 1

        captain.crew = max(0, captain.crew - player_losses)
        enemy.crew = max(0, enemy.crew - enemy_losses)
        encounter["player_crew"] = captain.crew
        encounter["enemy_crew"] = enemy.crew
        encounter["player_morale"] = captain.morale
        encounter["enemy_morale"] = enemy.morale
        encounter["last_player_action"] = action
        encounter["last_enemy_action"] = enemy_action
        encounter["round"] += 1
        encounter["log"].append(
            f"Вы: {action}. Противник: {enemy_action}. {result_text}"
        )
        encounter["log"].append(
            f"Потери команд — ваши: {player_losses}, противника: {enemy_losses}."
        )

        if (
            encounter["enemy_health"] <= 0
            or enemy.crew <= 0
            or enemy.morale <= 0
        ):
            encounter["phase"] = "victory"
            encounter["outcome"] = "victory"
            encounter["log"].append(
                f"Команда «{enemy.name}» сломлена. Корабль сдаётся!"
            )
        elif (
            encounter["player_health"] <= 0
            or captain.crew <= 0
            or captain.morale <= 15
        ):
            encounter["phase"] = "defeat"
            encounter["outcome"] = "defeat"
            captain.ship.hull = max(1, captain.ship.hull - 25)
            captain.gold = max(0, captain.gold - 25)
            captain.crew = max(5, captain.crew)
            captain.morale = max(25, captain.morale)
            port, _ = self.sea.nearest_port(captain.ship.x, captain.ship.y)
            if port is not None:
                captain.docked_port = port.id
                captain.ship.x, captain.ship.y = port.x, port.y
                captain.ship.speed = 0.0
            encounter["log"].append(
                "Вы проиграли абордаж. Корабль повреждён, команда отступила."
            )
            if port is not None:
                encounter["log"].append(f"Вас отбуксировали в {port.name}.")

    def _command_boarding_choice(self, session: Any, message: dict[str, Any]) -> None:
        encounter = self.boardings.get(session.id)
        if encounter is None:
            self._say(session, "Сейчас нет завершённого абордажа.")
            return
        choice = message.get("choice")
        captain: Captain = session.view["player"]

        if encounter["phase"] == "victory":
            enemy = next(
                (item for item in self.sea.enemies
                 if item.id == encounter["enemy_id"]),
                None,
            ) if self.sea is not None else None
            if enemy is None:
                encounter["phase"] = "complete"
                encounter["outcome"] = "victory"
            elif choice == "capture":
                enemy.captured = True
                enemy.speed = 0.0
                captain.captured_ships.append({
                    "name": enemy.name,
                    "hull": enemy.hull,
                    "max_hull": enemy.max_hull,
                    "crew": enemy.crew,
                })
                reinforcements = max(1, enemy.crew // 3)
                captain.crew = min(captain.max_crew, captain.crew + reinforcements)
                encounter["phase"] = "complete"
                encounter["outcome"] = "captured"
                encounter["log"].append(
                    f"Вы захватили «{enemy.name}». Он пополнил ваш список призов."
                )
            elif choice == "plunder":
                reward = 80 + enemy.hull // 2
                captain.gold += reward
                enemy.sunk = True
                enemy.speed = 0.0
                encounter["phase"] = "complete"
                encounter["outcome"] = "plundered"
                encounter["log"].append(
                    f"Вы забрали добычу: {reward} золотых. Корабль противника затонул."
                )
            else:
                self._say(session, "Выберите: захватить корабль или забрать добычу.")
                return
        elif encounter["phase"] in ("complete", "defeat") and choice == "leave":
            self.boardings.pop(session.id, None)
            self._say(session, "Вы вернулись к управлению кораблём.")

    def _command_fire(self, session: Any, message: dict[str, Any]) -> None:
        captain: Captain = session.view["player"]
        ship = captain.ship
        if captain.docked_port is not None:
            self._say(session, "С борта пришвартованного корабля стрелять нельзя.")
            return
        if ship.hull <= 0:
            self._say(session, "Корабль выведен из строя и не может вести огонь.")
            return
        if ship.cannon_cooldown > 0:
            self._say(session, "Пушки перезаряжаются.")
            return

        assert self.sea is not None
        targets = [enemy for enemy in self.sea.enemies if not enemy.sunk]
        if not targets:
            self._say(session, "В открытом море больше нет вражеских кораблей.")
            return
        target = min(
            targets,
            key=lambda enemy: hypot(enemy.x - ship.x, enemy.y - ship.y),
        )
        distance = hypot(target.x - ship.x, target.y - ship.y)
        if distance > 650:
            self._say(session, "Противник вне дальности пушек (650 миль).")
            return

        forward_x, forward_y = cos(ship.heading), sin(ship.heading)
        right_x, right_y = -sin(ship.heading), cos(ship.heading)
        dx, dy = target.x - ship.x, target.y - ship.y
        forward_distance = dx * forward_x + dy * forward_y
        lateral_distance = dx * right_x + dy * right_y
        # Broadside guns cover a 70-degree arc around either beam,
        # not the bow or stern.
        if abs(lateral_distance) < abs(forward_distance) * 1.428:
            self._say(
                session,
                "Цель в дальности, но не на траверзе. Разверните к ней борт!",
            )
            return

        self._spawn_volley(
            shooter=ship,
            owner="player",
            owner_id=session.id,
            target_kind="enemy",
            target_id=target.id,
            target_x=target.x,
            target_y=target.y,
            count=3,
            damage=12,
            speed=410.0,
        )
        ship.cannon_cooldown = 2.4
        self._say(session, f"Бортовой залп! Цель — {target.name}.")

    @staticmethod
    def _segment_distance_squared(
        point_x: float,
        point_y: float,
        start_x: float,
        start_y: float,
        end_x: float,
        end_y: float,
    ) -> float:
        segment_x = end_x - start_x
        segment_y = end_y - start_y
        length_squared = segment_x * segment_x + segment_y * segment_y
        if length_squared <= 1e-9:
            return (point_x - start_x) ** 2 + (point_y - start_y) ** 2
        fraction = (
            (point_x - start_x) * segment_x
            + (point_y - start_y) * segment_y
        ) / length_squared
        fraction = max(0.0, min(1.0, fraction))
        closest_x = start_x + segment_x * fraction
        closest_y = start_y + segment_y * fraction
        return (point_x - closest_x) ** 2 + (point_y - closest_y) ** 2

    def _spawn_volley(
        self,
        *,
        shooter: Any,
        owner: str,
        owner_id: int | None,
        target_kind: str,
        target_id: int | str,
        target_x: float,
        target_y: float,
        count: int,
        damage: int,
        speed: float,
    ) -> None:
        assert self.sea is not None
        heading = float(shooter.heading)
        forward_x, forward_y = cos(heading), sin(heading)
        right_x, right_y = -sin(heading), cos(heading)
        relative_side = (
            (target_x - shooter.x) * right_x
            + (target_y - shooter.y) * right_y
        )
        side = 1.0 if relative_side >= 0 else -1.0

        for index in range(count):
            # Three distinct gunports along the beam. The muzzle positions
            # sit outside the hull edge, never at the bow or ship centre.
            longitudinal = (index - (count - 1) / 2) * 19.0
            muzzle_offset = 19.0
            start_x = (
                shooter.x + forward_x * longitudinal
                + right_x * side * muzzle_offset
            )
            start_y = (
                shooter.y + forward_y * longitudinal
                + right_y * side * muzzle_offset
            )
            angle = atan2(target_y - start_y, target_x - start_x)
            angle += (index - (count - 1) / 2) * 0.012
            projectile = Cannonball(
                id=self.sea.next_projectile_id,
                owner=owner,
                owner_id=owner_id,
                target_kind=target_kind,
                target_id=target_id,
                x=start_x,
                y=start_y,
                vx=cos(angle) * speed,
                vy=sin(angle) * speed,
                damage=damage,
            )
            self.sea.next_projectile_id += 1
            self.sea.projectiles.append(projectile)

    def _advance_combat(self, shared: dict[str, Any]) -> None:
        sea: SeaMap = shared["sea"]
        dt = self.tick_seconds

        for session in tuple(self.sessions.values()):
            ship = session.view["player"].ship
            ship.cannon_cooldown = max(0.0, ship.cannon_cooldown - dt)
        for enemy in sea.enemies:
            enemy.cannon_cooldown = max(0.0, enemy.cannon_cooldown - dt)

        self._advance_enemy_ships(sea, dt)
        self._advance_projectiles(sea, dt)

    def _advance_enemy_ships(self, sea: SeaMap, dt: float) -> None:
        active_players = [
            session
            for session in self.sessions.values()
            if session.view["player"].docked_port is None
            and session.view["player"].ship.hull > 0
        ]
        if not active_players:
            return

        for enemy in sea.enemies:
            if (
                enemy.sunk
                or enemy.captured
                or any(
                    encounter["enemy_id"] == enemy.id
                    for encounter in self.boardings.values()
                )
            ):
                continue
            target_session = min(
                active_players,
                key=lambda session: hypot(
                    session.view["player"].ship.x - enemy.x,
                    session.view["player"].ship.y - enemy.y,
                ),
            )
            target_ship = target_session.view["player"].ship
            distance = hypot(target_ship.x - enemy.x, target_ship.y - enemy.y)
            bearing_to_target = atan2(
                target_ship.y - enemy.y,
                target_ship.x - enemy.x,
            )
            if distance <= 510:
                # Close enough to engage: turn one of the broadsides toward
                # the target instead of keeping the bow pointed at it.
                broadside_headings = (
                    bearing_to_target - 3.141592653589793 / 2,
                    bearing_to_target + 3.141592653589793 / 2,
                )
                desired_heading = min(
                    broadside_headings,
                    key=lambda heading: abs(
                        (heading - enemy.heading + 3.141592653589793)
                        % (2 * 3.141592653589793) - 3.141592653589793
                    ),
                )
            else:
                # Outside cannon range, sail directly toward the player.
                desired_heading = bearing_to_target

            angle_delta = (
                desired_heading - enemy.heading + 3.141592653589793
            ) % (2 * 3.141592653589793) - 3.141592653589793
            max_turn = 1.15 * dt
            enemy.heading += max(-max_turn, min(max_turn, angle_delta))

            if distance > 235:
                enemy.speed = min(44.0, enemy.speed + 24.0 * dt)
                next_x = enemy.x + cos(enemy.heading) * enemy.speed * dt
                next_y = enemy.y + sin(enemy.heading) * enemy.speed * dt
                if (
                    12 <= next_x <= sea.width - 12
                    and 12 <= next_y <= sea.height - 12
                    and not any(island.blocks(next_x, next_y) for island in sea.islands)
                ):
                    enemy.x, enemy.y = next_x, next_y
                else:
                    enemy.speed = 0.0
            else:
                enemy.speed = max(0.0, enemy.speed - 60.0 * dt)

            # Enemy broadsides may fire only when the target is actually
            # alongside the ship. A target in the bow/stern arc is not a
            # valid firing solution, even when it is within cannon range.
            fire_dx = target_ship.x - enemy.x
            fire_dy = target_ship.y - enemy.y
            fire_distance = hypot(fire_dx, fire_dy)
            forward_distance = (
                fire_dx * cos(enemy.heading) + fire_dy * sin(enemy.heading)
            )
            lateral_distance = (
                -fire_dx * sin(enemy.heading) + fire_dy * cos(enemy.heading)
            )
            on_broadside = (
                abs(forward_distance) <= abs(lateral_distance) * 0.466
            )
            if (
                fire_distance <= 510
                and on_broadside
                and enemy.cannon_cooldown <= 0
            ):
                self._spawn_volley(
                    shooter=enemy,
                    owner="enemy",
                    owner_id=None,
                    target_kind="player",
                    target_id=target_session.id,
                    target_x=target_ship.x,
                    target_y=target_ship.y,
                    count=2,
                    damage=7,
                    speed=365.0,
                )
                enemy.cannon_cooldown = 3.7
                self._say(target_session, f"{enemy.name} дал бортовой залп!")

    def _advance_projectiles(self, sea: SeaMap, dt: float) -> None:
        remaining: list[Cannonball] = []
        enemies = {enemy.id: enemy for enemy in sea.enemies}

        for projectile in sea.projectiles:
            old_x, old_y = projectile.x, projectile.y
            projectile.x += projectile.vx * dt
            projectile.y += projectile.vy * dt
            projectile.ttl -= dt
            hit = False

            if projectile.target_kind == "enemy":
                target = enemies.get(str(projectile.target_id))
                if target is not None and not target.sunk:
                    hit = self._segment_distance_squared(
                        target.x, target.y, old_x, old_y,
                        projectile.x, projectile.y,
                    ) <= 29.0 ** 2
                    if hit:
                        target.hull = max(0, target.hull - projectile.damage)
                        owner_session = self.sessions.get(projectile.owner_id)
                        if owner_session is not None:
                            self._say(
                                owner_session,
                                f"Попадание! {target.name}: "
                                f"{target.hull}/{target.max_hull} корпуса.",
                            )
                        if target.hull <= 0:
                            target.sunk = True
                            target.speed = 0.0
                            if owner_session is not None:
                                self._say(
                                    owner_session,
                                    f"{target.name} пошёл ко дну! Победа в морском бою.",
                                )
            elif projectile.target_kind == "player":
                target_session = self.sessions.get(int(projectile.target_id))
                if target_session is not None:
                    captain: Captain = target_session.view["player"]
                    target_ship = captain.ship
                    if target_ship.hull <= 0:
                        hit = True
                    else:
                        hit = self._segment_distance_squared(
                            target_ship.x, target_ship.y, old_x, old_y,
                            projectile.x, projectile.y,
                        ) <= 27.0 ** 2
                        if hit:
                            target_ship.hull = max(
                                0, target_ship.hull - projectile.damage,
                            )
                            self._say(
                                target_session,
                                f"Вражеское ядро попало! Корпус: "
                                f"{target_ship.hull}/{target_ship.max_hull}.",
                            )
                            if target_ship.hull <= 0:
                                target_ship.speed = 0.0
                                target_ship.throttle = 0
                                target_ship.rudder = 0
                                port, _ = sea.nearest_port(
                                    target_ship.x, target_ship.y,
                                )
                                if port is not None:
                                    captain.docked_port = port.id
                                    target_ship.x, target_ship.y = port.x, port.y
                                    self._say(
                                        target_session,
                                        f"Корабль потерпел поражение. Вас "
                                        f"отбуксировали в {port.name}; R — ремонт.",
                                    )
                                else:
                                    self._say(
                                        target_session,
                                        "Ваш корабль выведен из строя.",
                                    )

            if hit:
                continue
            if (
                projectile.ttl > 0
                and 0 <= projectile.x <= sea.width
                and 0 <= projectile.y <= sea.height
            ):
                remaining.append(projectile)

        sea.projectiles = remaining

    @staticmethod
    def _say(session: Any, message: str) -> None:
        session.view["log"].append(message)

    @staticmethod
    def _quantity(message: dict[str, Any]) -> int | None:
        quantity = message.get("quantity", 5)
        if type(quantity) is not int or not 1 <= quantity <= 50:
            return None
        return quantity

    def _docked_port(self, session: Any):
        captain: Captain = session.view["player"]
        if captain.docked_port is None or self.sea is None:
            return None
        return self.sea.ports.get(captain.docked_port)

    def _command_helm(self, session: Any, message: dict[str, Any]) -> None:
        captain: Captain = session.view["player"]
        ship = captain.ship
        if session.id in self.boardings:
            ship.throttle = 0
            ship.rudder = 0
            self._say(session, "Во время абордажа нельзя управлять кораблём.")
            return
        if captain.docked_port is not None:
            ship.throttle = 0
            ship.rudder = 0
            return
        throttle = message.get("throttle", 0)
        rudder = message.get("rudder", 0)
        if type(throttle) is not int or type(rudder) is not int:
            self._say(session, "Некорректная команда управления.")
            return
        ship.throttle = max(-1, min(1, throttle))
        ship.rudder = max(-1, min(1, rudder))

    def _command_dock(self, session: Any, message: dict[str, Any]) -> None:
        captain: Captain = session.view["player"]
        ship = captain.ship
        if captain.docked_port is not None:
            old_port = self.sea.ports[captain.docked_port]  # type: ignore[union-attr]
            captain.docked_port = None
            self._say(session, f"Вы вышли из порта {old_port.name}. Попутного ветра!")
            return

        assert self.sea is not None
        port, distance = self.sea.nearest_port(ship.x, ship.y)
        if port is None or distance > self.sea.dock_radius:
            self._say(session, "Порт слишком далеко. Подойдите ближе к берегу.")
            return
        if ship.speed > 28:
            self._say(session, "Слишком высокая скорость для швартовки. Сбросьте ход.")
            return
        captain.docked_port = port.id
        ship.speed = 0.0
        ship.throttle = 0
        ship.rudder = 0
        self._say(session, f"Вы пришвартовались: {port.name}.")

    def _command_buy(self, session: Any, message: dict[str, Any]) -> None:
        port = self._docked_port(session)
        if port is None:
            self._say(session, "Покупать товары можно только в порту.")
            return
        item_id = message.get("item")
        quantity = self._quantity(message)
        if not isinstance(item_id, str) or item_id not in GOODS_BY_ID or quantity is None:
            self._say(session, "Неизвестный товар или количество.")
            return

        captain: Captain = session.view["player"]
        ship = captain.ship
        price = port.price(item_id)
        item = GOODS_BY_ID[item_id]
        if port.stock.get(item_id, 0) < quantity:
            self._say(session, "В порту недостаточно товара.")
        elif captain.gold < price * quantity:
            self._say(session, "Недостаточно золота.")
        elif ship.cargo_load + item["weight"] * quantity > ship.cargo_capacity:
            self._say(session, "В трюме недостаточно места.")
        else:
            captain.gold -= price * quantity
            port.stock[item_id] -= quantity
            ship.cargo.add(item_id, quantity)
            self._say(
                session,
                f"Куплено: {item['name']} × {quantity} за {price * quantity} золотых.",
            )

    def _command_sell(self, session: Any, message: dict[str, Any]) -> None:
        port = self._docked_port(session)
        if port is None:
            self._say(session, "Продавать товары можно только в порту.")
            return
        item_id = message.get("item")
        quantity = self._quantity(message)
        if not isinstance(item_id, str) or item_id not in GOODS_BY_ID or quantity is None:
            self._say(session, "Неизвестный товар или количество.")
            return

        captain: Captain = session.view["player"]
        ship = captain.ship
        if not ship.cargo.has(item_id, quantity):
            self._say(session, "В трюме нет такого количества товара.")
            return
        item = GOODS_BY_ID[item_id]
        unit_price = max(1, round(port.price(item_id) * 0.65))
        ship.cargo.remove(item_id, quantity)
        port.stock[item_id] = port.stock.get(item_id, 0) + quantity
        captain.gold += unit_price * quantity
        self._say(
            session,
            f"Продано: {item['name']} × {quantity} за {unit_price * quantity} золотых.",
        )

    def _command_hire(self, session: Any, message: dict[str, Any]) -> None:
        port = self._docked_port(session)
        if port is None:
            self._say(session, "Нанять команду можно только в порту.")
            return
        captain: Captain = session.view["player"]
        amount = 5
        cost = amount * 12
        if captain.crew + amount > captain.max_crew:
            self._say(session, "На корабле больше нет места для матросов.")
        elif captain.gold < cost:
            self._say(session, "Недостаточно золота для найма команды.")
        else:
            captain.gold -= cost
            captain.crew += amount
            captain.morale = min(100, captain.morale + 2)
            self._say(session, f"Нанято матросов: {amount}. Команда: {captain.crew}.")

    def _command_repair(self, session: Any, message: dict[str, Any]) -> None:
        if self._docked_port(session) is None:
            self._say(session, "Ремонт доступен только в порту.")
            return
        captain: Captain = session.view["player"]
        ship = captain.ship
        if ship.hull >= ship.max_hull:
            self._say(session, "Корабль не нуждается в ремонте.")
        elif captain.gold < 35:
            self._say(session, "Для ремонта нужно 35 золотых.")
        else:
            captain.gold -= 35
            ship.hull = min(ship.max_hull, ship.hull + 30)
            self._say(session, "Корабль отремонтирован. Корпус восстановлен на 30 пунктов.")
