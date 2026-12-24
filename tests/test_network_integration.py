"""End-to-end handshake check against the engine's TCP host."""

import asyncio

from engine.net.protocol import decode_message, encode_message
from engine.server import EngineServer

from pirates.game import PirateGame


def test_engine_network_handshake_and_game_command():
    async def scenario():
        game = PirateGame(tick_seconds=0.1)
        host = EngineServer(game, tick_seconds=0.1, seed=3)
        listener = await asyncio.start_server(
            host.network.client, "127.0.0.1", 0,
        )
        port = listener.sockets[0].getsockname()[1]

        async with listener:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(encode_message({
                "t": "hello", "name": "NetCaptain",
                "half_w": 30, "half_h": 20,
            }))
            await writer.drain()

            packets = [
                decode_message(await asyncio.wait_for(reader.readline(), 1))
                for _ in range(4)
            ]
            welcome, log_packet, state, info = packets
            assert welcome["t"] == "welcome"
            assert welcome["game"] == "pirates"
            assert len(welcome["world"]["ports"]) == 5
            assert len(state["enemies"]) == 1
            assert state["enemies"][0]["name"] == "Чёрный Корсар"
            assert log_packet["t"] == "log"
            assert state["t"] == "state"
            assert state["captain"]["name"] == "NetCaptain"
            assert info["t"] == "info"

            writer.write(encode_message({"t": "dock"}))
            await writer.drain()
            action_log = decode_message(
                await asyncio.wait_for(reader.readline(), 1)
            )
            updated_state = decode_message(
                await asyncio.wait_for(reader.readline(), 1)
            )
            assert action_log["t"] == "log"
            assert updated_state["t"] == "state"
            assert updated_state["docked_port"] is None

            writer.close()
            await writer.wait_closed()
            await asyncio.sleep(0.02)

    asyncio.run(scenario())
