---
title: "How CPU Cache Works"
author: "Jane Doe"
date: "2026-01-15"
tags: ["computer-architecture", "performance"]
---

# How CPU Cache Works

A modern CPU uses multiple levels of cache to hide memory latency. The `L1 cache` is the fastest layer, and a *cache line* is the unit of transfer between cache and memory.

## Cache Lines

A cache line is typically 64 bytes. When the CPU reads $x_i$ from memory, the full line containing it is loaded at once.

$$
E = mc^2
$$

![CPU Architecture Diagram](images/cpu-arch.png)

*Figure 1: A simplified view of the CPU cache hierarchy.*

![Remote diagram](https://example.com/assets/diagram.png)

## Code Examples

The CPU executes the following Java code:

```java
public void execute() {
    System.out.println("Hello");
}
```

And the following Python snippet:

```python
def load_cache_line(addr: int) -> bytes:
    return memory[addr:addr + 64]
```

### Memory Flow

```mermaid
graph TD
    A[CPU] --> B{L1 Cache}
    B -->|hit| C[Register]
    B -->|miss| D[L2 Cache]
```

## Measurements

| Operation | Latency (ns) | Notes |
|:----------|-------------:|-------|
| L1 hit | 4 | Very fast |
| L2 hit | 12 | |
| DRAM access | 90 | Main memory |

## Hierarchy Levels

The cache hierarchy has multiple levels:

1. Level 1: split into instruction and data caches
2. Level 2: shared per core
3. Level 3: shared across cores

Key properties of caches:

- Small capacity
- Fast access
- Transparent to programs

> Cache size matters less than cache line utilization.
> A poor data layout can waste most of every line.

<div class="warning">
  <p>Transparent to programs means the OS is unaware of it.</p>
</div>

## References

The behavior is described in the <a href="https://example.com/spec">cache specification</a>. Press <kbd>Ctrl</kbd> + <kbd>C</kbd> to copy. See [the original paper](https://example.com/paper) for details[^1].

[^1]: Hennessy and Patterson, Computer Architecture, 6th edition.
