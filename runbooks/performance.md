# Search replica tuning

## Memory pressure and batch size
Each worker reserves a private buffer of batch × 128 KiB for a 64-page query. Peak RSS includes the interpreter. Reduce batch size or the worker count to lower memory use. Smaller batches need more fetches per request. Keep enough workers for the offered load.

## Throughput, queue and latency
The replica uses a thread pool. Each request waits for a simulated service response and one page fetch per batch. With a backlog, increase concurrency if memory allows. Larger batches reduce fetches but increase peak memory. Check the p95 time from scheduled arrival through completion, including queue time.

## Verification and rollback
Keep the snapshot and request schedule fixed. Count correct responses per second including drain time. Require every answer to match the reference, no requests waiting to start at the end of intake and two fresh windows within limits. After a failed trial, restore the previous configuration. Use the observed trade-off to choose a different combination.
