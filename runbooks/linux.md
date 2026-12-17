# Linux workload controls

## CPU quota and pressure
One fully busy CPU is 100 percent. A busy thread and idle cores suggest a serial bottleneck. A positive count of throttled scheduling periods means the cgroup used its quota. Set a quota slightly below the ceiling to leave sampling headroom. Weights influence relative CPU shares under contention. A lower quota may reduce throughput.

## Memory high
The Linux cgroup memory.high control is a reclaim threshold. The kernel can exceed it. Watch sampled memory.current and memory pressure after changes. A sustained working set above the threshold may need an application-level change. Avoid lowering the threshold further when memory stalls rise.

## I/O stalls and throughput
Pressure stall information measures time spent waiting. CPU, I/O and memory stalls are separate signals. Do not attribute system-wide pressure to one app without corroborating evidence. Check input read rate separately from storage bytes. Increase I/O weight only if supported and competing I/O is likely. A read rate alone does not prove useful output.
