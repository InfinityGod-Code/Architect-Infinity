import bisect
import hashlib
from collections import Counter


class ConsistentHashRing:
    def __init__(self, servers, vnodes=256):
        self.ring = {}
        self.positions = []
        self.servers = set()

        for server in servers:
            self.add_server(server, vnodes)

    @staticmethod
    def hash(value):
        digest = hashlib.sha256(value.encode("utf-8")).digest()
        return int.from_bytes(digest[:16], "big")

    def add_server(self, server, vnodes=256):
        if server in self.servers:
            return

        self.servers.add(server)
        for index in range(vnodes):
            vnode_name = f"{server}:{index:04d}"
            position = self.hash(vnode_name)
            if position in self.ring:
                raise RuntimeError(
                    f"vnode position collision for {vnode_name}: {position}"
                )
            self.ring[position] = server

        self.positions = sorted(self.ring)

    def remove_server(self, server):
        if server not in self.servers:
            return

        for position in [
            position
            for position, owner in self.ring.items()
            if owner == server
        ]:
            del self.ring[position]

        self.servers.remove(server)
        self.positions = sorted(self.ring)

    def get_server(self, key):
        if not self.positions:
            raise RuntimeError("ring has no servers")

        position = self.hash(key)
        index = bisect.bisect_left(self.positions, position)
        if index == len(self.positions):
            index = 0

        return self.ring[self.positions[index]]


def measure_movement(before, after, key_count=100_000):
    moved = sum(
        before.get_server(f"key:{index}") != after.get_server(f"key:{index}")
        for index in range(key_count)
    )
    return moved, moved / key_count


if __name__ == "__main__":
    ring = ConsistentHashRing(["S1", "S2", "S3", "S4"])

    distribution = Counter(
        ring.get_server(f"key:{index}") for index in range(100_000)
    )
    print("Four-server distribution:")
    for server in sorted(distribution):
        print(f"{server}: {distribution[server]:>7}")

    ring.add_server("S5")
    moved, percentage = measure_movement(
        ConsistentHashRing(["S1", "S2", "S3", "S4"]),
        ring,
    )
    print(f"\nKeys moved after adding S5: {moved} ({percentage:.2%})")