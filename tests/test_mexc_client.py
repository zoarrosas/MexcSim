import asyncio
import time

from mexcsim.mexc import RateLimiter


def test_rate_limiter_heavy_cost_does_not_block_forever():
    async def go():
        rl = RateLimiter(8)
        t0 = time.monotonic()
        await asyncio.wait_for(rl.acquire(40), 3)
        await asyncio.wait_for(rl.acquire(1), 3)
        return time.monotonic() - t0
    assert asyncio.run(go()) < 3


def test_rate_limiter_spreads_requests():
    async def go():
        rl = RateLimiter(10, burst=1)
        t0 = time.monotonic()
        for _ in range(6):
            await rl.acquire()
        return time.monotonic() - t0
    assert asyncio.run(go()) >= 0.45
