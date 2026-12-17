# FFmpeg CPU encoding

## FFmpeg libx264 throughput and CPU quota
Encoding FPS measures frames processed per second. A quota below the demand of an expensive preset can reduce speed. If FPS misses or a CPU cap would consume most of the speed margin, test a cheaper x264 preset. In order from most to least CPU work among the options, try medium, fast, faster, veryfast, superfast or ultrafast. A large shortfall justifies skipping several steps. Check actual SSIM and bytes after every change.

## Threads, memory and SSIM quality
Encoder threads can raise throughput but compete with decoding and use extra buffers. A busy clip has two other CPU workers outside the scope. Compare like loads. CRF controls the quality and size trade-off. Lower CRF usually increases quality and output bytes. Leave CRF unchanged when SSIM passes unless there is a measured reason to change it. CPU percentages for this workload use all Linux logical CPUs as the denominator.
