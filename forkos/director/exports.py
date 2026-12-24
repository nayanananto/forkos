"""Binary sales reports for the opt-in Linux workload."""

import mmap
import struct

QUERY = """
SELECT id, value, id % 100 AS store_id, value * 100 AS amount_cents,
       (id % 12) + 1 AS month
FROM sales WHERE id >= $1 AND id < $2 ORDER BY id
"""
MAGIC = b"PGCOPY\n\xff\r\n\x00" + bytes(8)
RECORD = struct.Struct("!h10i")
END = b"\xff\xff"


def packed_row(i):
    return RECORD.pack(5, 4, i, 4, i, 4, i % 100, 4, i * 100, 4, i % 12 + 1)


def validate(body, start, count):
    if (
        len(body) != len(MAGIC) + RECORD.size * count + len(END)
        or not body.startswith(MAGIC + packed_row(start))
        or not body.endswith(packed_row(start + count - 1) + END)
    ):
        raise ValueError("Incorrect PostgreSQL report")


async def query(pool, start, count):
    chunks = []

    async def receive(data):
        chunks.append(bytes(data))

    async with pool.acquire() as link:
        await link.copy_from_query(
            QUERY, start, start + count, output=receive, format="binary"
        )
    return b"".join(chunks)


def resident(body):
    """Store only the actual HTTP payload. Unmapping releases evicted reports."""
    page = mmap.mmap(-1, len(body))
    page[:] = body
    return page
