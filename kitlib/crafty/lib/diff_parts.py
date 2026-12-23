"""crafty diff: a branch's or commit's diff in parts that each fit one tool result, split at file, then hunk, then line borders.
Usage: crafty.py diff -Repo <checkout> -Head <sha> [-Base <branch | sha>] [-Path <file>] [-Part <n>]
No -Part: the files and what each part holds. No -Base: the commit's own diff. Exit codes: 0 ok · 1 no such ref · 2 usage."""
import re

from _kit import cli, params, private_files, proc

LINE_MAX = 2000   # param-ok: a longer line (minified, data) is cut with its length named


def short_heads(text):
    """Each file's header without what its `diff --git` line already says: blob ids, the --- / +++ paths, the similarity."""
    def cut(m):
        return re.sub(r'(?m)^(?:index [0-9a-f.]+(?: 100644)?\r?|(?:similarity index |--- |\+\+\+ ).*)\n', '', m[0])   # another mode (a link, an executable) stays
    return re.sub(r'(?m)^diff --git .*\n(?:(?!@@|diff --git ).*\n)*', cut, text)


def split_parts(text, cap):
    """[[(file, first diff line, last, lines)]]: whole files packed up to cap characters; a longer file in slices that end before a
    hunk where one starts in the slice's second half."""
    parts, size = [], cap + 1
    for f in re.split(r'(?m)^(?=diff --git )', text):
        if not f.strip():
            continue
        lines = [x if len(x) <= LINE_MAX else f'{x[:LINE_MAX]} [line cut: {len(x)} characters]' for x in f.rstrip('\n').split('\n')]
        m = re.match(r'diff --git (?:"?a/.*?"? )"?b/(.*?)"?$', lines[0])
        name, i = m[1] if m else lines[0], 0
        while i < len(lines):
            j = n = 0
            while i + j < len(lines) and (not j or n + len(lines[i + j]) + 1 <= cap):
                n += len(lines[i + j]) + 1
                j += 1
            if i + j < len(lines):
                j = next((k for k in range(j, j // 2, -1) if lines[i + k].startswith('@@')), j)
                n = sum(len(x) + 1 for x in lines[i:i + j])
            if size + n > cap or i:
                parts.append([])
                size = 0
            parts[-1].append((name, i + 1, i + j, lines[i:i + j]))
            size, i = size + n, i + j
    return parts


def diff(*, repo='', head='', base='', path='', part: int = 0):
    """Print a review diff's part list, or one part of it."""
    if not repo or not head:
        print('usage: crafty.py diff -Repo <checkout> -Head <sha> [-Base <branch | sha>] [-Path <file>] [-Part <n>]')
        return 2
    cmd = ['diff', f'{base}...{head}'] if base else ['show', '--format=', '--diff-merges=first-parent', head]
    r = proc.git(repo, '-c', 'core.quotepath=off', '-c', 'diff.noprefix=false', '-c', 'diff.mnemonicPrefix=false', *cmd, '--no-color', '--no-ext-diff', '-M', *(['--', path] if path else []))
    if r.code:
        cli.fail('Diff', (r.err or r.out or 'git failed').strip()[:300])

    def held(names):   # a *.local.* file: its text on either side decides
        old = (proc.git(repo, 'merge-base', base, head).out or '').strip() or base if base else f'{head}~1'
        olds = [proc.git(repo, 'show', f'{rev}:{n}') for n in names for rev in (head, old)]
        return any(private_files.text_secret(x.out or '', private_files.leaf_of(n)) for x, n in zip(olds, [n for n in names for _ in (0, 1)]) if not x.code)
    # ~3 characters a token: under the result size supervise flags, and under the ~30k characters where Bash cuts a result
    parts = split_parts(short_heads(private_files.mask_diff(r.out or '', held)), min(28000, int(params.num('usage.context.bigResultTokens') or 8000) * 3))   # param-ok: the Bash tool's limit
    if not parts:
        print('no changes')
        return 0
    if part:
        if not 1 <= part <= len(parts):
            print(f'usage: -Part 1..{len(parts)}')
            return 2
        for name, a, b, lines in parts[part - 1]:
            if a > 1:
                print(f'--- {name}, its diff from line {a}')
            print('\n'.join(lines))
        print(f'(part {part} of {len(parts)})')
        return 0
    print(f"{len({f[0] for p in parts for f in p})} file(s) in {len(parts)} part(s); read each with -Part <n>")
    for n, p in enumerate(parts, 1):
        print(f'{n}: ' + ', '.join(f"{name} +{sum(x[:1] == '+' for x in ls)} -{sum(x[:1] == '-' for x in ls)}"
                                   + (f' (from line {a})' if a > 1 else '') for name, a, _, ls in p))
    return 0
