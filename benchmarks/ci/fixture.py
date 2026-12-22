"""Generate only synthetic inputs and check actual FFmpeg/cgroup support."""
import json
from pathlib import Path
import subprocess
from forkos.encode_worker import FF, HOME, BASE, trial
from forkos.adaptive import Phase


def stage():
    source = HOME / 'source.mp4'
    if source.exists():
        raise FileExistsError(source)
    # A 60-second block has 10s of motion followed by an inexpensive hold.
    blocks = []
    for index, width in enumerate([640, 768, 832, 960, 1024]):
        path = HOME / f"block-{index}.mp4"
        subprocess.run(FF + ['-loglevel','error','-f','lavfi','-i',
            f'testsrc2=s={width}x{width*9//16}:r=25:d=10',
            '-vf','scale=960:540,tpad=stop_mode=clone:stop_duration=50',
            '-threads','3','-c:v','libx264','-crf','18','-preset','ultrafast',
            '-g','250',str(path)], check=True)
        blocks.append("file " + path.name)
    (HOME/'blocks').write_text("\n".join(blocks) + "\n")
    subprocess.run(FF + ['-loglevel','error','-f','concat','-i',str(HOME/'blocks'),
                         '-c','copy',str(source)], check=True)


if __name__ == '__main__':
    stage()
    samples = []
    for i in [0, 3]:
        for preset, crf in [('medium',23),('fast',20),('veryfast',22)]:
            row = trial(i,dict(BASE, preset=preset, threads=2, crf=crf, cpu=55),10)
            print('calibration',row,flush=True)
            samples.append(row)
    Path('results/calibration.json').write_text(json.dumps(samples))
    pilot = Phase(index=0,checks=2,min_bytes=1,max_bytes=20000000,min_fps=18,
                  min_ssim=.95,max_cpu=50)
    Path('results/pilot.json').write_text(json.dumps([pilot.model_dump()]))
