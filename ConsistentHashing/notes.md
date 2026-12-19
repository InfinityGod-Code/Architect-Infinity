# Consistent Hashing: Practical Design

This note is for a system that currently has **4 servers** and must support adding and removing servers later.

Example:

```text
S1  S2  S3  S4
```

Consistent hashing ensures that adding `S5` moves only part of the key space to `S5`. It should not require rebuilding every cache entry.

## 1. Hash Function

Use the same hash implementation and ring width on every application instance.

### Recommended choice

For a new system:

- **Use xxHash3 (128-bit) for keys and vnode names.**
- If xxHash is unavailable, use **MurmurHash3 x64 128-bit**.
- A 64-bit ring is sufficient for small to medium systems, but use **128 bits** if the team can support a 128-bit implementation consistently.

Example vnode and key positions:

```text
hash(key)                       -> key position
hash(server_id + ":" + vnode)   -> server position
```

For example:

```text
S1:0  = hash("S1:0")
S1:1  = hash("S1:1")
S1:255 = hash("S1:255")
```

The server identifier must be stable. Use a server ID such as `cache-01`, not a container IP or hostname that changes after a restart.

### Hash stability rules

- Do not change hash versions in production without a migration plan.
- Do not use Python's built-in `hash()` for keys or server names.
- Do not use unstable serialization such as a Go map iteration order.
- Use one key format everywhere:

```text
tenant_id + ":" + object_id
```

- Keep the hash separator unambiguous. Use length-prefixing if collisions or ambiguous values are possible.

### What not to use

| Function | Practical concern |
|---|---|
| Python `hash()` | Randomized between processes |
| CRC32 alone | Not suitable as the whole partition key for an adversarial or patterned keyset |
| `MD5` | Usable for stable hashing, but slower than modern non-cryptographic hashes |
| SHA-256 | Stable and available everywhere, but more expensive per lookup than xxHash/MurmurHash |

SHA-256 is acceptable for a small cache or prototype. For high-throughput services, prefer xxHash3 or a library already used by the organization's infrastructure.

## 2. Hash Ring

Map both server vnodes and keys to the same integer ring.

```text
Ring

0                                                2^128
|---- A:12 -- key-100 -- B:7 -- key-200 -- A:8 ---|
                  |
                  v
       first vnode clockwise
```

Lookup rule:

> Find the first vnode position greater than or equal to the key position. If none exists, wrap to the first vnode at position zero.

The key goes to the physical server that owns that vnode.

```mermaid
flowchart LR
    K["Hash key"] --> P["Key position on 128-bit ring"]
    P --> BS["Binary search sorted vnode positions"]
    BS --> V["Next vnode clockwise"]
    V --> S["Physical server"]
```

For a sorted ring:

```text
lookup(key):
    position = hash(key)
    vnode = upper_bound(vnode_positions, position)
    if vnode does not exist:
        vnode = vnode_positions[0]
    return vnode_to_server[vnode]
```

Lookup complexity is `O(log V)`, where `V` is the total vnode count.

## 3. When to Use Virtual Nodes

Always use virtual nodes for a real server cluster. A server with one ring position can own an uneven segment and can create hot spots.

### Starting point for 4 servers

Start with **128 to 256 vnodes per server**:

```text
4 servers x 256 vnodes = 1,024 ring entries
```

This is a practical balance for most caches and application-level sharding:

- More evenly distributed than 1-16 vnodes.
- Small enough to copy and update quickly.
- Fast lookup because there are only about 1,024 entries.
- Easy to tune by measuring actual server load.

Do not assume the vnode count is enough. Measure key distribution and request load.

### Example vnode distribution

```text
S1: hash("server:S1:vnode:000")  ... hash("server:S1:vnode:255")
S2: hash("server:S2:vnode:000")  ... hash("server:S2:vnode:255")
S3: hash("server:S3:vnode:000")  ... hash("server:S3:vnode:255")
S4: hash("server:S4:vnode:000")  ... hash("server:S4:vnode:255")
```

Every physical server owns many small ring segments.

```text
Physical server S1:
  S1-vnode-17 -> 61KB key segment
  S1-vnode-42 -> 58KB key segment
  S1-vnode-91 -> 65KB key segment
  ...

Physical server S2:
  S2-vnode-03 -> 60KB key segment
  S2-vnode-88 -> 63KB key segment
  ...
```

Use larger segments for larger machines only if weight-based vnode allocation is supported.

## 4. Capacity and Weighted Vnodes

For servers with different capacity, assign vnodes by normalized weight:

```text
base_vnodes = 256

S1 capacity = 1x -> 256 vnodes
S2 capacity = 1x -> 256 vnodes
S3 capacity = 2x -> 512 vnodes
S4 capacity = 1x -> 256 vnodes
```

For a server with weight `W`, use:

```text
vnode_count = round(base_vnodes * W)
```

Example capacity weights:

| Server | CPU/RAM | Relative weight | Vnodes |
|---|---:|---:|---:|
| S1 | 8 CPU, 32 GB | 1 | 256 |
| S2 | 8 CPU, 32 GB | 1 | 256 |
| S3 | 16 CPU, 64 GB | 2 | 512 |
| S4 | 8 CPU, 32 GB | 1 | 256 |

Do not compensate for a slow disk or network by changing vnode count alone. The limiting resource may require a separate retry, replica, or load-balancing strategy.

## 5. Adding a New Server

Adding `S5`:

```text
Before:
S1, S2, S3, S4

Add:
S5 with 256 vnodes
```

The ring becomes:

```text
S1 ---- S2 ---- S5 ---- S3 ---- S4 ---- S1
```

Only keys whose next clockwise vnode changes to `S5` move.

For an approximately uniform ring with `K` keys:

```text
Moved keys is approximately K / 5
```

The exact number depends on the current key distribution and ring partition sizes.

### Safe add procedure

1. Start `S5` and join it to the service.
2. Add `S5` vnodes to a ring copy.
3. Build or copy the affected key ranges.
4. Update application ring state atomically.
5. Monitor request latency, cache misses, and key movement.
6. Remove old replicas only after clients use the new ring and data migration completes.

Do not point traffic at `S5` and update the ring without a readiness check.

### Replication

If a key needs two copies, select distinct physical servers as successors:

```text
Key
  |
  v
Primary -> Replica 1 -> Replica 2
 S1         S3          S4
```

For a replication factor of 3, choose 3 different physical servers. Do not count another vnode of the same server as a replica.

## 6. Removing a Server

Removing `S3` is not a lookup-only operation.

```text
Before:
S1 ---- S2 ---- S3 ---- S4

Remove:
S1 ---- S2 ----------- S4
```

Only keys owned by `S3` move to the next clockwise successor.

### Safe removal procedure

1. Mark `S3` draining so it receives no new traffic.
2. Replicate or migrate keys owned by `S3`.
3. Remove `S3` vnodes from a ring copy.
4. Update the ring atomically across clients or through a versioned registry.
5. Verify migration metrics.
6. Stop `S3`.

Keep the old ring available in process until every client has observed the new ring version.

## 7. Avoid a Hot Node

A balanced ring does not guarantee a balanced system.

Keys may become hot if one object or user receives disproportionate traffic:

```text
Key A: 500,000 requests/sec
Key B: 100 requests/sec
Key C: 50 requests/sec
```

Virtual nodes cannot split a single popular key.

Use application-level solutions:

- Cache the popular key in multiple application instances.
- Add cache or CDN read replicas.
- Partition the hot key with secondary keys.
- Rate limit or queue heavy requests.
- Measure request count and bytes, not key count alone.

## 8. Ring and Data Consistency

All application instances must use the same:

```text
hash algorithm
ring width
vnode naming format
server ID format
vnode weight
ring version
```

Do not derive ring membership from `os.hostname()` when container names or pods may change.

For a small deployment, publish ring membership in configuration. For a larger deployment, use:

- A service registry
- ZooKeeper, etcd, or Consul
- A versioned control-plane record
- One ring owner that computes and publishes the ring

Clients should reject or retry when they receive different ring versions during a migration.

## 9. Implementation Example

This Python example uses `SHA-256` for the ring. It is stable and sufficient for a prototype or moderate-throughput service.

```python
import bisect
import hashlib


class ConsistentHashRing:
    def __init__(self, servers, vnodes=256):
        self.ring = {}
        self.positions = []
        self._servers = set()

        for server in servers:
            self.add_server(server, vnodes)

    @staticmethod
    def hash(value):
        digest = hashlib.sha256(value.encode("utf-8")).digest()
        return int.from_bytes(digest[:16], "big")

    def add_server(self, server, vnodes=256):
        if server in self._servers:
            return

        self._servers.add(server)
        for index in range(vnodes):
            name = f"{server}:{index:04d}"
            position = self.hash(name)
            self.ring[position] = server

        self.positions = sorted(self.ring)

    def remove_server(self, server):
        if server not in self._servers:
            return

        self._servers.remove(server)
        to_remove = [
            position
            for position, owner in self.ring.items()
            if owner == server
        ]
        for position in to_remove:
            del self.ring[position]

        self.positions = sorted(self.ring)

    def get_server(self, key):
        if not self.positions:
            raise RuntimeError("ring has no servers")

        position = self.hash(key)
        index = bisect.bisect_left(self.positions, position)
        if index == len(self.positions):
            index = 0

        return self.ring[self.positions[index]]


ring = ConsistentHashRing(["S1", "S2", "S3", "S4"])
print(ring.get_server("user:1001"))

ring.add_server("S5")
print(ring.get_server("user:1001"))

ring.remove_server("S3")
print(ring.get_server("user:1001"))
```

## 10. Monitoring

Monitor these values before and after a server change:

```text
Key count per server
Requests per server
Bytes per server
P95 and P99 latency
Cache miss rate
Ring version
Migration backlog
Rebalance percentage
```

Add/replace a server when one of these conditions is true:

- CPU, memory, or network is persistently saturated.
- Request distribution differs substantially from server capacity.
- Replication or availability requirements require more nodes.
- Growth forecasts exceed current capacity.

Do not scale only on key count. A server with 10 million low-cost keys may be lighter than a server with 1 million expensive keys.

## 11. Initial Production Recommendation

For 4 servers:

```text
Hash:         xxHash3 128-bit or MurmurHash3 x64 128-bit
Ring:         128-bit key space
Vnodes:       256 per standard server
Lookup:       binary search
Server ID:    stable ID such as cache-01
Migration:    copy affected ranges, then atomically switch ring
Replicas:     3 distinct physical servers
```

Use 128 to 256 vnodes initially. Increase only if the key distribution remains uneven after a production load test.
