"""Heap caps for the JVM (Maven, Gradle) and Node builds the gate starts (port of crafty/lib/build_heap.py): the learned
peak x 1.25 (no history: gate.startHeapGB.<maven|gradle|node>), at least gate.heapMinGB; an inherited -Xmx / --max-old-space-size
is replaced. Built-in GB defaults are sized for 64 GB of RAM: a smaller machine scales them down (RAM rounded up to 8 GB).
Usage: import from crafty.lib.gate (no CLI). Exit codes: none (library).
Sections: L13-30 scale · L33-62 heap · L65-88 env
"""
import math, os, os.path as osp, re

from _kit import params



# ---- scale: RAM scale and per-kind starting GB
_SCALE = []


def ram_scale():
    """Get-GateRamScale: min(1, RAM rounded up to 8 GB / 64)."""
    if not _SCALE:
        from _kit import gate
        total = float((gate.sys_mem() or {}).get('TotalGB') or 64)   # unreadable: no scaling
        _SCALE.append(min(1.0, math.ceil(total / 8) * 8 / 64))
    return _SCALE[0]


def kind_gb(kind):
    """Get-GateKindGB: a kind's starting GB until learned: the registry default scaled to this RAM (a pin or learned value as is)."""
    from _kit import params
    kk = f'gate.kindGB.{kind}'
    return float(params.param(kk, max(0.5, float((params.spec(kk) or {}).get('default') or 0) * ram_scale())))


# ---- heap: cap, floor and need from the learned peaks
def top_peak(peaks, same=()):
    """Highest of the last 5 peaks and of this command's own last 5; in each, one far above all others is a fluke until it repeats."""
    def steady(xs):
        last = sorted(xs[-5:]) or [0.0]
        return last[-2] if len(last) > 2 and last[-1] > 4 * last[-2] else last[-1]
    return max(steady(peaks), steady(list(same)))


def gate_heap(kind, peaks, need_gb, need, same=()):
    """Get-GateHeap -> {tool, heap, floor, need} | None (no JVM / Node build)."""
    from _kit.config import setting, vocab
    tool = ('gradle' if kind in ('android-build', 'android-test', 'gradle') else 'maven' if kind.startswith('maven')
            else 'node' if kind in ('ng-test', 'web-build', 'js-test', 'tsc-lint', 'typecheck', 'rn-bundle', 'e2e') else None)
    if kind == 'cypress' and not os.environ.get('ELECTRON_EXTRA_LAUNCH_ARGS'):   # Electron reads no browser policy
        os.environ['ELECTRON_EXTRA_LAUNCH_ARGS'] = ' '.join((vocab() or {}).get('chromeQuietArgs') or [])
    if not tool:
        return None
    if not os.environ.get('GRADLE_OPTS'):
        os.environ['GRADLE_OPTS'] = f"-Dorg.gradle.workers.max={int(params.num('gate.gradleWorkers'))}"
    min_gb, sc = params.num('gate.heapMinGB'), ram_scale()
    start = float(setting(f'gate.startHeapGB.{tool}', max(1.0, {'gradle': 12, 'maven': 8, 'node': 4}[tool] * sc)))
    peaks = [float(p) for p in peaks or []]
    peak_max = top_peak(peaks, same)
    heap = int(math.ceil(peak_max * 1.25)) if len(peaks) >= 2 else start   # G1 free-ratios let the learned peak fall
    heap = min(max(start, 8 * sc), max(min_gb, heap))
    if need_gb <= 0 and len(peaks) < 2:
        need = max(need, heap + 0.5)   # no history: the heap can fill up
    floor = min(heap, max(min_gb, int(math.ceil(peak_max * 1.1)))) if len(peaks) >= 2 else min_gb   # smaller thrashes in GC
    return {'tool': tool, 'heap': heap, 'floor': floor, 'need': need}


# ---- env: temp folder and heap flags for the started command
def set_gate_temp(cmd, d):
    """Set-GateTemp: the build's temp per checkout in <runtime>/tmp/build/<parent>-<folder>; gradle keeps the OS temp."""
    if d and not re.search(r'\bgradlew?\b', cmd):
        from _kit import paths
        full = osp.abspath(d)
        t = osp.join(paths.kit_path('tmp', create=True), 'build', paths.slug(f'{osp.basename(osp.dirname(full))}-{osp.basename(full)}'))
        os.makedirs(t, exist_ok=True)
        os.environ['TMP'] = os.environ['TEMP'] = os.environ['TMPDIR'] = t   # arch-ok: kit temp


def set_gate_heap(tool, gb, cmd):
    """Set-GateHeap: the env a cap of gb needs; returns the command (Gradle: a -D overriding org.gradle.jvmargs)."""
    gb = int(gb)
    g1 = '-XX:+UseG1GC -XX:MinHeapFreeRatio=10 -XX:MaxHeapFreeRatio=30 -XX:G1PeriodicGCInterval=30000'
    if tool == 'maven':
        old = re.sub(r'\s+', ' ', re.sub(r'-Xm[xs]\S+|-XX:\+Use\w+GC|-XX:MaxMetaspaceSize=\S+', '', os.environ.get('MAVEN_OPTS', ''))).strip()
        os.environ['MAVEN_OPTS'] = f'{old} -Xmx{gb}g -XX:MaxMetaspaceSize=512m {g1}'.strip()
    if tool == 'node':
        old = re.sub(r'\s+', ' ', re.sub(r'--max-old-space-size=\d+', '', os.environ.get('NODE_OPTIONS', ''))).strip()
        os.environ['NODE_OPTIONS'] = f'{old} --max-old-space-size={gb * 1024}'.strip()
    if tool == 'gradle' and 'org.gradle.jvmargs' not in cmd:
        cmd = re.sub(r'(gradlew(\.bat)?|\bgradle)(?=\s|$)', lambda m: f'{m.group(1)} "-Dorg.gradle.jvmargs=-Xmx{gb}g -XX:MaxMetaspaceSize=1g {g1} -Dfile.encoding=UTF-8"', cmd, count=1)
    return cmd
