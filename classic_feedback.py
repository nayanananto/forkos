"""Feedback baseline using the same cold harness and warm job stream as ForkOS."""
import asyncio, json, os, sys, time
from pathlib import Path
from forkos.adaptive import Adaptive, Phase, EncodingProposal, MCPConnection, TaskLog, signature, domains
from forkos.adaptive_stream import Stream, experience
from forkos.adaptive_audit import audit, misses


def choose(rows, goal):
    base = rows[0]['config']
    seen = {signature(r['config']) for r in rows}
    last = next((r for r in reversed(rows) if r['config'] != base), rows[0])
    cfg = last['config'].copy()
    cap = goal['max_cpu']
    if cfg['cpu'] and 'cpu' in last['failed']:
        cap = max(30, min(cap, cfg['cpu'] - 2))
    cfg.update(cpu=cap, threads=max(1, min(6, last['sample']['cores'] * cap // 100)))
    levels = ['medium', 'fast', 'faster', 'veryfast', 'superfast', 'ultrafast']
    if 'fps' in last['failed']:
        cfg['preset'] = levels[min(len(levels)-1, levels.index(cfg['preset'])+1)]
    if 'memory' in last['failed']:
        cfg['threads'] = max(1, cfg['threads'] // 2)
    # Use output monotonicity as an approximation, then verify on real frames.
    values = domains(goal)['crf']
    for r in rows:
        if r['config']['preset'] != cfg['preset']:
            continue
        m, x = r['sample'], r['config']['crf']
        if m['bytes'] > goal['max_bytes']:
            values = [v for v in values if v > x]
        if m['bytes'] < goal['min_bytes'] or m['ssim'] < goal['min_ssim']:
            values = [v for v in values if v < x]
    values = [v for v in values if signature(dict(cfg, crf=v)) not in seen]
    if not values:
        raise ValueError('Empty interval')
    if cfg['crf'] not in values:
        cfg['crf'] = values[(len(values)-1)//2]
    return cfg


class Policy:
    async def infer(self, *a, **kw):
        raise RuntimeError('Inference forbidden')

    async def plan(self, allow_browse):
        self.state['calls'] += 1
        cfg = self.cache.get(self.key())
        if cfg and cfg not in [r['config'] for r in self.observed]:
            source = 'verified_memory'
        else:
            cfg, source = choose(self.observed, self.state['goal']), 'bisection'
        if signature(cfg) in self.rejected:
            raise ValueError("Proposal already timed out")
        self.provenance = source
        self.log_event('proposal', source=source, config=cfg)
        return EncodingProposal(**cfg, reason=source)


class Cold(Policy, Adaptive):
    pass


class Warm(Policy, Stream):
    pass


async def trial(folder, cls, *args):
    folder.mkdir()
    db = folder/'session.sqlite3'
    async with MCPConnection.open(db, guest_local=True) as conn:
        if cls is Cold:
            (folder/'schedule.json').write_text(json.dumps([p.model_dump() for p in args[0]]))
            h = Cold(conn, TaskLog(db), 'bisection', args[0], folder)
        else:
            h = Warm(conn, TaskLog(db), folder, *args, 'adaptive')
        await h.start()
        await h.task
        s = h.state
        s['elapsed'] = round(time.monotonic()-h.t0, 2)
        (folder/'agent.json').write_text(json.dumps(s))
        assert s['status'] in ('completed','needs_review') and s['inferences']==0
        assert len(s['segments']) == sum(p.checks for p in h.schedule)
        assert all(r['failed']==misses(r['sample'],r['goal']) for r in s['segments'])
        print('RESULT', folder, s['summary'], s['elapsed'], s['windows'], flush=True)


async def main(root):
    root.mkdir()
    for name in ('switch','transfer'):
        phases = [Phase.model_validate(x) for x in json.loads(Path('benchmarks',name+'.json').read_text())]
        await trial(root/name, Cold, phases)
        print(audit(root/name))
    for name in ('switch','transfer'):
        await trial(root/(name+'-stream'), Warm, *experience(root/name))


if __name__ == '__main__':
    os.environ.pop('OPENAI_API_KEY', None)
    asyncio.run(main(Path(sys.argv[1])))
