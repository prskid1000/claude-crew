"""pokey ui on a leased Android phone (uiautomator + adb; ANDROID_SERIAL) (lib/ui_android.py; the laneApk deploy kind: lib/deployed.py).
Usage: pokey.lib.ui calls run(action, [arg, arg2, arg3, arg4], emit). Exit codes: run's return (0 ok · 1 NOT FOUND / TIMEOUT / failed · 2 usage).
Sections: L15-173 device · L176-256 mic"""
import glob, os, re, shlex, sys, tempfile, time
import os.path as osp
import xml.etree.ElementTree as ET

from _kit.config import setting, split_list
from _kit.params import param
from _kit.paths import kit_path
from _kit.proc import run_exe
from pokey.lib.ui import UiExit, find, mark, tapped, warn


# ---- device: adb, nodes, screenshot
def adb_path():
    """Get-AndroidSdk platform-tools/adb: ANDROID_HOME / ANDROID_SDK_ROOT / OS default."""
    sdk = os.environ.get('ANDROID_HOME') or os.environ.get('ANDROID_SDK_ROOT') or (
        osp.join(os.environ.get('LOCALAPPDATA', ''), 'Android', 'Sdk') if os.name == 'nt' else
        osp.expanduser('~/Library/Android/sdk' if sys.platform == 'darwin' else '~/Android/Sdk'))
    return osp.join(sdk, 'platform-tools', 'adb.exe' if os.name == 'nt' else 'adb')


def adb(*args, timeout=120, stdin=None):
    return run_exe(adb_path(), [str(x) for x in args], timeout=timeout, stdin=stdin)


def act(*args):
    """One phone action: adb shell <args>, raising when adb or the phone's command fails (am start: exit 0 with an Error line)."""
    if args[:2] == ('input', 'text'):   # a password: on the shell's input, never on a command line
        r = adb('shell', stdin=f"input text {args[2]}\nexit $?\n")
    else:
        r = adb('shell', *args)
    bad = re.search(r'(?m)^(Error|Exception|java\.\S+Exception)\b.*', f'{r.out}\n{r.err}')
    if r.code or bad:
        raise RuntimeError(f"phone {tag()}: {args[0]} {args[1]} failed: {bad.group(0) if bad else (r.err or r.out).strip()[-200:] or f'exit {r.code}'}")


def tag():
    return re.sub(r'[^\w.-]', '_', os.environ.get('ANDROID_SERIAL') or 'default')   # a file name: 192.168.1.3:40001 has a colon


def nodes():
    """The screen's nodes; a failed dump never returns the old screen; a busy screen gets 3 tries."""
    xl = osp.join(kit_path('android-tmp', create=True), f'ui_{tag()}.xml')
    for t in range(1, 4):
        adb('shell', 'rm', '-f', '/sdcard/ui.xml')
        if osp.exists(xl):
            os.remove(xl)
        adb('shell', 'uiautomator', 'dump', '/sdcard/ui.xml')
        adb('pull', '/sdcard/ui.xml', xl)
        if osp.exists(xl) or t == 3:
            break
        time.sleep(float(param('phone.uiDumpRetryMs')) / 1000)
    if not osp.exists(xl):
        raise RuntimeError('uiautomator dump failed 3 times (no fresh ui.xml): screen busy or device offline')
    out = []
    for n in ET.parse(xl).getroot().iter('node'):
        m = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', n.get('bounds') or '')
        if m:
            lft, up, rt, bt = map(int, m.groups())
            out.append({'text': n.get('text') or n.get('content-desc') or '', 'rid': n.get('resource-id') or '', 'cls': n.get('class') or '',
                        'x': int((lft + rt) / 2), 'y': int((up + bt) / 2), 'l': lft, 't': up, 'w': rt - lft, 'h': bt - up})
    return out


def shot(name, d=''):
    """Capture an Android screencap PNG into <d>/<name>.png via adb."""
    d = d or osp.join(kit_path('shots'), tag())
    os.makedirs(d, exist_ok=True)
    f = osp.join(d, f'{name}.png')
    if osp.exists(f):
        os.remove(f)
    adb('shell', 'screencap', '-p', '/sdcard/qa_shot.png')
    adb('pull', '/sdcard/qa_shot.png', f)
    if not osp.exists(f) or osp.getsize(f) == 0:
        raise RuntimeError(f'screenshot failed (device {tag()} offline?): nothing saved to {f}')
    return f


# ---- actions
def run(action, a, emit):
    """Execute an Android UI action (dump, find, tap, type, back, swipe, sleep, shot, mic) and emit status lines."""
    arg, arg2, arg3, arg4 = a
    failed = False

    def tap(n, w):
        nonlocal failed
        if not n:
            failed = True
            return emit(f'NOT FOUND: {w}')
        act('input', 'tap', n['x'], n['y'])
        emit(tapped(n, w))
    if action == 'dump':
        for n in nodes():
            ed = 'EditText' in n['cls']
            if n['text'] or n['rid'] or ed:
                emit(f"{n['text']} @({n['x']},{n['y']})" + (' [edit]' if ed else '') + (f" #{n['rid']}" if n['rid'] else ''))
    elif action == 'tap':
        tap(find(nodes(), arg), arg)
    elif action == 'tapid':
        tap(find(nodes(), f'#{arg}'), f'#{arg}')
    elif action == 'tapxy':
        act('input', 'tap', arg, arg2)
        emit(f'tapped {arg},{arg2}')
    elif action == 'type':
        act('input', 'text', shlex.quote(arg.replace(' ', '%s')))
        emit('typed')
    elif action == 'clear':   # the focused field; arg = deletes
        act('input', 'keyevent', 'KEYCODE_MOVE_END')
        act('input', 'keyevent', *['KEYCODE_DEL'] * (int(arg) if arg else 50))
        emit('cleared')
    elif action == 'key':
        act('input', 'keyevent', arg)
        emit(f'key {arg}')
    elif action == 'swipe':
        act('input', 'swipe', arg, arg2, arg3, arg4, 400)
        emit('swiped')
    elif action == 'openurl':
        act('am', 'start', '-a', 'android.intent.action.VIEW', '-d', shlex.quote(arg))   # the & of a query ends a command there
        emit(f'opened {arg}')
    elif action == 'shot':
        emit(f'saved {shot(arg, arg2)}')
    elif action == 'shotmark':   # arg name, arg2 text or #id ('|' between), arg3 label, arg4 dir
        al, rects = nodes(), []
        for want in re.split(r'\s*\|\s*', arg2):
            n = find(al, want)
            if n:
                rects.append(f"{n['l'] - 6},{n['t'] - 6},{n['w'] + 12},{n['h'] + 12},{arg3 or n['text']}")
            else:
                warn(f'NOT FOUND: {want} (screenshot taken without a mark for it)')
        emit(mark(shot(arg, arg4), rects))
    elif action == 'wait':
        end = time.time() + (int(arg2) if arg2 else 30)
        while time.time() < end:
            try:
                hit = [n for n in nodes() if arg.lower() in n['text'].lower()]
            except Exception:   # a failed dump is one more try
                hit = []
            if hit:
                emit(f"found '{arg}'")
                return 0
            time.sleep(2)   # param-ok: settle pause
        emit(f"TIMEOUT waiting for '{arg}'")
        return 1
    elif action == 'photo':   # shutter: arg = id suffix, else common ids; arg2 = confirm text
        time.sleep(3)   # param-ok: settle pause
        al = nodes()
        ids = [arg] if arg else (split_list(setting('qa.shutterIds', None)) or ['take-image-button', 'shutter', 'capture', 'take_photo', 'camera_button', 'btnCapture'])
        st = setting('qa.shutterText', '^(Take photo|Capture|Shutter|Take picture)$')
        hits = [x for x in (find(al, f'#{i}') for i in ids) if x] + [x for x in al if re.search(st, x['text'], re.I)]
        if not hits:
            emit('NOT FOUND: no shutter (pass its resource-id: pokey.py ui photo <id>; pokey.py ui dump shows ids)')
            return 1
        act('input', 'tap', hits[0]['x'], hits[0]['y'])
        time.sleep(4)   # param-ok: settle pause
        rx = f'^{re.escape(arg2)}$' if arg2 else setting('qa.confirmText', '^(OK|Done|Use photo|Save|Confirm|✓|Use)$')
        ok = next((x for x in nodes() if re.search(rx, x['text'], re.I)), None)
        if ok:
            act('input', 'tap', ok['x'], ok['y'])
            time.sleep(2)   # param-ok: settle pause
            emit(f"photo taken and accepted ('{ok['text']}')")
        else:
            emit('photo taken (no confirm step seen)')
    elif action == 'log':
        for x in adb('logcat', '-d', '-t', 300, '-s', arg or '*:E').out.splitlines():
            emit(x)
    elif action == 'mic':
        return mic(arg, arg2, emit)
    else:
        emit(f'unknown action {action} (pokey.py ui dump|tap|tapid|tapxy|type|clear|key|swipe|openurl|shot|shotmark|wait|log|photo|mic)')
        return 2
    return 1 if failed else 0   # NOT FOUND: the caller must not read it as done


# ---- mic: a 16-bit PCM WAV or a phrase (Windows SAPI) into the emulator's mic (gRPC injectAudio via node http2); start the app's listening first
MIC_JS = r"""import http2 from 'node:http2'; import fs from 'node:fs';
const [port, file, secs] = process.argv.slice(1), w = fs.readFileSync(file); let o = 12, rate = 16000, ch = 1, pcm;
while (o < w.length) { const id = w.toString('ascii', o, o + 4), n = w.readUInt32LE(o + 4);
  if (id === 'fmt ') { ch = w.readUInt16LE(o + 10); rate = w.readUInt32LE(o + 12); if (w.readUInt16LE(o + 22) !== 16) { console.log('mic: need a 16-bit PCM wav'); process.exit(2) } }
  if (id === 'data') pcm = w.subarray(o + 8, o + 8 + n); o += 8 + n + (n & 1) }
if (!pcm || !pcm.length) { console.log('mic: no audio data in the wav'); process.exit(2) }
const v = n => { const b = []; do { let x = n % 128; n = Math.floor(n / 128); b.push(n ? x | 128 : x) } while (n); return Buffer.from(b) };
const ld = (t, b) => Buffer.concat([Buffer.from([t]), v(b.length), b]);
const fmt = Buffer.concat([Buffer.from([8]), v(rate), Buffer.from([16, ch === 2 ? 1 : 0, 24, 1, 32, 1])]), step = Math.round(rate * ch / 10) * 2, pad = Buffer.alloc(step * 5);
const s = http2.connect(`http://127.0.0.1:${port}`), done = (c, m) => { console.log(m); s.destroy(); process.exit(c) };
setTimeout(() => done(1, `mic: no answer in ${secs} s after the audio`), secs * 1000 + pcm.length / rate / ch / 2 * 1000 + 1500);
s.on('error', e => done(1, `mic: ${e.message}`));
const h = { ':method': 'POST', ':path': '/android.emulation.control.EmulatorController/injectAudio', 'content-type': 'application/grpc', te: 'trailers' };
if (process.env.KIT_GRPC_TOKEN) h.authorization = `Bearer ${process.env.KIT_GRPC_TOKEN}`;
const r = s.request(h); let st = null, msg = '';
const tr = x => { if (x['grpc-status'] != null) { st = x['grpc-status']; msg = decodeURIComponent(x['grpc-message'] || '') } };
r.on('response', tr); r.on('trailers', tr); r.on('data', () => {}); r.on('error', e => done(1, `mic: ${e.message}`));
r.on('end', () => done(st === '0' ? 0 : 1, st === '0' ? `mic: ${(pcm.length / rate / ch / 2).toFixed(1)} s delivered` : `mic: grpc-status ${st} ${msg}`));
const all = Buffer.concat([pad, pcm, pad, pad]);
const t0 = Date.now();   // real-time mode, paced 100 ms packets
(async () => { for (let i = 0, k = 0; i < all.length; i += step, k++) {
  await new Promise(ok => setTimeout(ok, Math.max(0, t0 + (k - 2) * 100 - Date.now())));
  const pk = Buffer.concat([ld(10, fmt), Buffer.from([16]), v(Date.now() * 1000), ld(26, all.subarray(i, i + step))]), f = Buffer.alloc(5); f.writeUInt32BE(pk.length, 1);
  r.write(Buffer.concat([f, pk])) } r.end() })();
"""


def mic(arg, arg2, emit):
    """Stream a WAV file or Windows SAPI synthesized phrase into the leased Android emulator microphone."""
    m = re.match(r'^emulator-(\d+)$', os.environ.get('ANDROID_SERIAL', ''))
    if not m:
        emit('mic: set ANDROID_SERIAL to your leased emulator')
        return 2
    port, wav = m.group(1), arg
    if not arg or (not osp.exists(arg) and os.name != 'nt'):
        emit('usage: pokey.py ui mic <16-bit PCM wav | phrase (Windows)> [timeout s]')
        return 2
    if not osp.exists(wav):   # a phrase: Windows SAPI to a 16 kHz 16-bit mono wav
        import win32com.client
        wav = osp.join(kit_path('android-tmp', create=True), f'mic_{tag()}.wav')
        fs, fmt = win32com.client.Dispatch('SAPI.SpFileStream'), win32com.client.Dispatch('SAPI.SpAudioFormat')
        fmt.Type = 18   # SAFT16kHz16BitMono
        fs.Format = fmt
        fs.Open(wav, 3)
        vo = win32com.client.Dispatch('SAPI.SpVoice')
        vo.AudioOutputStream = fs
        vo.Speak(arg)
        fs.Close()
    import psutil
    roots = (tempfile.gettempdir(), os.environ.get('XDG_RUNTIME_DIR'), osp.expanduser('~/Library/Caches/TemporaryItems'))   # arch-ok: the emulator's pid files, read only
    inis = [f for d in roots if d for f in glob.glob(osp.join(d, 'avd', 'running', 'pid_*.ini'))]
    inis = sorted((f for f in inis if re.sub(r'^pid_', '', osp.splitext(osp.basename(f))[0]).isdigit()
                   and psutil.pid_exists(int(osp.splitext(osp.basename(f))[0][4:]))), key=osp.getmtime, reverse=True)   # a crashed emulator leaves its file
    kv = None
    for f in inis:
        with open(f, encoding='utf-8', errors='replace') as fh:
            h = dict(ln.rstrip('\r\n').split('=', 1) for ln in fh if '=' in ln)
        if h.get('port.serial') == port and h.get('grpc.port'):
            kv = h
            break
    if not kv:
        emit(f'mic: no gRPC endpoint for emulator-{port} (booted by an older phoney.py or with -no-audio): phoney.py avd reset -Lanes <lane> -Level recreate')
        return 1
    rec = False   # audio injected while nothing records crashes the emulator: wait up to 10 s (poll-ok: 10 local adb probes)
    for _ in range(10):
        rec = bool(re.search(r'active\? true', adb('shell', 'dumpsys', 'audio').out))
        if rec:
            break
        time.sleep(1)
    if not rec:
        emit("mic: the phone is not recording: start the app's listening first (nothing sent)")
        return 1
    secs = arg2 or '60'
    r = run_exe('node', ['--input-type=module', '-e', MIC_JS, kv['grpc.port'], wav, secs], timeout=int(secs) + 600,
                env={**os.environ, 'KIT_GRPC_TOKEN': kv.get('grpc.token', '')})
    for x in r.out.splitlines():
        emit(x)
    if r.code:
        raise UiExit(r.code)
    return 0
