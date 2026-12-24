"""Command-line host for the Pirates game."""

from __future__ import annotations

import argparse
import asyncio
import logging

from engine.server import EngineServer

from .game import PirateGame


def build_server(*, tick: float = 0.1, seed: int | None = None) -> EngineServer:
    game = PirateGame(tick_seconds=tick)
    return EngineServer(
        game,
        tick_seconds=tick,
        seed=seed,
        max_name_length=20,
        max_half_width=48,
        max_half_height=40,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сервер игры Pirates")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7777)
    parser.add_argument("--tick", type=float, default=0.1)
    parser.add_argument("--seed", type=int, default=None)
    args = parser.parse_args(argv)

    if not 1 <= args.port <= 65535:
        parser.error("--port должен быть в диапазоне 1..65535")
    if args.tick <= 0:
        parser.error("--tick должен быть положительным")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    server = build_server(tick=args.tick, seed=args.seed)
    try:
        asyncio.run(server.run(args.host, args.port))
    except KeyboardInterrupt:
        logging.info("Сервер остановлен пользователем.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
