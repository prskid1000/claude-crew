"""crafty lib/guard_localenv.py: a search (grep -r, rg, git grep) runs with the files that hold secrets left out; a cd, a commit range or a python here-doc
in the call refuses none. Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-localenv-search. Exit codes: pytest's."""
import json
import os
import time

import pytest

from _kit import private_files as pf


def test_a_search_that_left_the_session_folder_is_not_judged_by_it(tmp_path):   # 886 refusals of 2026-12-28 to 30
    from crafty.lib import guard_localenv as gl
    S, R, Q = tmp_path / 'session', tmp_path / 'R', tmp_path / 'Q'
    for f in (S / 'conf/.env', R / 'src/a.py', Q / 'src/b.py', tmp_path / 'far/.env'):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('PIN=made_up\n', encoding='utf-8')
    s, r, q = S.as_posix(), R.as_posix(), Q.as_posix()
    look = 'timeout 9 grep -rn PIN .'
    z = s.replace('/session', '/ses""sion')
    run = lambda c: gl.check_secrets({'raw': c, 'config': {}, 'hook': {'tool_name': 'Bash', 'cwd': s, 'agent_id': 'a', 'agent_type': 'devy'}})
    for c in (f'cd {r} && {look}; git log main..HEAD --oneline', f'cd {r} && {look}; git log $base...HEAD --oneline', f'cd {r} && {look}; cd {q} && {look}', f'cd {r}; cd src; {look}', f'cd {r}\ncd "{q}/src"\n{look}',
              f'cd {r} && {look} 2>&1; git -C {q} log main..HEAD', f'cd {r} && {look} -C 2; {look} -C3',
              f'cd {r}; cd src; for f in a b; do {look} | sed -n "1,5p"; done', f'cd {r}; cd src; x=$(git log -1 --format="%h %s"); echo "$x" | sort | uniq -c',
              *(f'cd {r} && {x}; {look}' for x in ('git -C src log -1', 'git diff -C --stat', 'make -C src all', 'npm --prefix web run lint', 'ls -C', 'grep -rln --exclude-dir=node_modules PIN . | xargs cat', "find . -name '*.py' -execdir grep -n PIN {} +")),
              *(f'cd {r} && {x}; {look}' for x in ('env PYTHONPATH=. python -m pytest -q', 'env -u FOO python -V', 'env -i ls', 'npm run build --env prod --silent', 'python envy.py wait --env local-1 --lane 2',
                                                   'grep -rln PIN . --exclude=.env --exclude-dir=node_modules | xargs wc -l', 'ls .env.example; python -V'))):   # one cd, no ..: as before
        assert not gl.private_command(c, s), c
    for c in (f'cd {r} && cd - && {look}', f'cd {r}; cd ..; {look}', f'cd {r}; cd ../session; {look}', f'cd {r}; cd {s}; {look}', f'cd {r}; cd {tmp_path.as_posix()}; {look}', f'cd {r}; cd "$OLDPWD"; {look}', f'cd {r}; cd $D; {look}',
              f'cd {r}; D=; cd $D../session; {look}', f'pushd {r}; popd; {look}', f'cd {r}; bash -c "cd {s}; {look}"', f'cd {r}; grep -rn PIN ../session', f'cd {r}; cd nosuch; {look}', f'cd {r}; {look} {s}', f'cd {r}; cd; {look} {s}',
              f'cd {q}; cd {tmp_path.as_posix()}/far; {look}', f'cd {r}; cat {s}/conf/.env', f'cd {r}; cd {q}; cat ../session/conf/.env', f'{look}; git log main...HEAD',
              f'cd {r}; env -C ../session cat conf/.env', f'cd {r} && cd src & cat conf/.env', f'cd {r} && git log main..HEAD & cat conf/.env',
              *(f'cd {r}; {x} cat conf/.env' for x in ('env -C../session', 'env -vC../session', 'env "-C../session"', "env -C ../ses''sion", 'env -C .?/session', 'env -C {.,}./session', f'env -C{s}', f'env --chdir={s}', f'env --chdir={tmp_path.as_posix()}/./session')),
              *(f'cd {r}; cd src; {x}' for x in (f'env --ch={s} cat conf/.env', f'env -S"-C {s} cat conf/.env"', f'env -$(echo C) {s} cat conf/.env', f"python -c \"import os; os.chdir('{s}'); print(open('conf/.env').read())\"",
                                                 f"python - <<'E'\nimport os\nos.chdir('{s}')\nE\n{look}", f"node -e \"process.chdir('{s}')\"; cat conf/.env", f"c''d {s}; cat conf/.env", f'X=cd; $X {s}; cat conf/.env',
                                                 f'eval "c""d {s}"; cat conf/.env', f"echo 'x: ; @cat conf/.env' | make --directo={s} -f- x", f'tar --cd={s} -cf - conf/.env', f"find {s}/plain '-execdir' cat conf/.env \\;", f'git -c alias.x="!cd {s}; cat conf/.env" x',
                                                 f"sed '1e c\"\"d {s}; cat conf/.env' a.py", f'echo \\" ; env -C {s} cat conf/.env; echo \\"" "', f"# '\nenv -C {s} cat conf/.env\n# '", f'PATH={s}; cat conf/.env', f'x=1 env -C {s} cat conf/.env',
                                                 f"sed -n 1p -e '1e c\"\"d {z}; cat conf/.env' a.py", f"sed --expression='1e c\"\"d {z}; cat conf/.env' a.py", f"[[ 'a[$(c\"\"d {z}; cat conf/.env)]' -eq 0 ]]", f"test -v 'a[$(c\"\"d {z}; cat conf/.env)]'",
                                                 f"printf -v 'a[$(c\"\"d {z}; cat conf/.env)]' x", f"x='$(c\"\"d {z}; cat conf/.env)'; echo ${{x@P}}", f"x='a[$(c\"\"d {z}; cat conf/.env)]'; echo $[x]", f"find . -name a.py {{-exec,env,-C,{z},cat,conf/.env,\\;}}", f'cat {z}/conf/.env')),
              *(f'cd {r}; {x} cat conf/.env' for x in (f'env -i -C {s}', f'env -u FOO -C {s}', f'env -iC {s}', f'/usr/bin/env -C {s}', f'command env -C {s}')),
              f'cd {r} && cd src &2>/dev/null cat conf/.env', f'cd {r} && cd src &1>&2 cat conf/.env', f'cd {r} && cd src && echo \\|& cat conf/.env'):   # these still run in the session's folder
        assert gl.private_command(c, s), c
    wrapped = 'timeout 9 grep -rn PIN .'
    for x in ('uv venv env --python 3.12', 'conda run -n env --no-capture-output python -V'):   # N623: env is their word
        assert not gl.private_command(f'cd {r} && {x}; {wrapped}', s), x
    for x in (f'env -C {s} cat conf/.env', f'x run env -C {s} cat conf/.env', f'sudo -n env --chdir={s} cat conf/.env'):
        assert gl.private_command(f'cd {r}; {x}', s), x
    for c in ("x='$(ls)'; echo $x", 'echo ${x@P}', 'cat $(printf a)', 'find . {-exec,ls}', "sed -n 1p -e '1e ls' a.py", "test -v 'a[0]'", "printf -v 'a[0]' x", "[[ 'a[0]' -eq 0 ]]"):   # N624: one row per check
        assert not gl._only_looks(c, lambda p: False), c
    c = "python - <<'E'\nprint(1)\nE\ngrep -rn PIN ."   # lines python reads: the search still runs with the private files left out
    assert isinstance(run(c), dict), c
    for c in ("bash <<'E'\ngrep -rn PIN .\nE", "cat > x.sh <<'E'\ngrep -rn PIN .\nE\nbash x.sh; grep -rn PIN .", "python - <<'E'\nimport os\nos.system('sh x.sh')\nE\ngrep -rn PIN .", "python - <<'E' | sh\nprint(1)\nE\ngrep -rn PIN ."):
        assert isinstance(run(c), str), c


@pytest.mark.real
def test_a_git_grep_leaves_the_private_files_out(tmp_path):   # git grep $rev, in a loop, over a folder with a keystore: refused 2026-12-28 to 30
    import shutil
    import subprocess
    from crafty.lib import guard_localenv as gl
    R = tmp_path / 'R'
    for f in ('.env', 'conf/.ENV.prod', 'conf/tls/a.PEM', 'conf/app.local.json', '.aws/config', 'src/a.py'):
        (R / f).parent.mkdir(parents=True, exist_ok=True)
        (R / f).write_text('PIN=made_up\n' if f != 'src/a.py' else 'PIN here\n', encoding='utf-8')
    git = shutil.which('git')
    own = lambda *a: subprocess.run([git, '-C', str(R), '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false', *a], check=True, capture_output=True)
    own('init', '-q', '-b', 'main')
    own('add', '-A', '-f')
    own('commit', '-qm', 'one')
    bash = next(b for b in (os.path.join(os.path.dirname(os.path.dirname(git)), 'bin', 'bash.exe'), shutil.which('bash')) if b and os.path.isfile(b))
    r = R.as_posix()
    run = lambda c: gl.check_secrets({'raw': c, 'config': {}, 'hook': {'tool_name': 'Bash', 'cwd': tmp_path.as_posix(), 'agent_id': 'a', 'agent_type': 'devy'}})
    sh = lambda c: subprocess.run([bash, '-c', c], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    for c in (f'cd {r} && git grep -n PIN', f'git -C {r} grep PIN | head -5', f'cd {r}; for b in $(git branch --format="%(refname)"); do git grep -n PIN $b; done', f'cd {r}; B=$(git rev-parse HEAD); git grep PIN $B -- conf src',
              f'cd {r}; g(){{ git grep -n "$1" HEAD -- "$2"; }}; g PIN .', f'cd {r}/conf; git grep PIN HEAD -- ..', f'cd {r}; x=$(git grep PIN main); echo "$x"', 'for d in R; do (cd $d; git grep --untracked PIN); done', f'cd {r}; git grep -E "\\`?PIN" HEAD; git grep PIN', f'cd {r}; GIT_LITERAL_PATHSPECS=1 git grep PIN $B'):
        out = run(c)
        assert isinstance(out, dict) and 'function git' in out['prefix'], (c, out)
        done = sh(out['prefix'] + c)
        assert 'PIN here' in done.stdout and 'made_up' not in done.stdout + done.stderr, (c, done.stdout, done.stderr)
    pre = run(f'cd {r} && git grep PIN')['prefix']
    for c in ('git --literal-pathspecs grep PIN -- .', 'git grep PIN HEAD:.aws', 'cd .aws; git grep PIN', 'git -C .aws grep PIN', 'git grep PIN -e', 'git grep PIN -f', 'x=-C; git $x conf grep PIN',
              "for b in $(git ls-tree -r HEAD | awk '{print $3}'); do git grep PIN $b; done", 'git grep PIN $(git rev-list --objects --all | cut -c1-40)', 'git grep PIN $(git rev-parse HEAD:.aws)',
              'for p in $(git ls-files); do git grep PIN $(git rev-parse HEAD:$p); done', 'git grep -e PIN $(git rev-parse HEAD^{tree})'):   # what only the shell knows; an object id has no path
        done = sh(f'{pre}cd {r}; {c}')
        assert 'made_up' not in done.stdout + done.stderr, (c, done.stdout, done.stderr)
    assert sh(f'{pre}git -C {r} log --format=%s').stdout.split() == ['one'] and sh(f'{pre}cd {r}; git grep -q nothere').returncode == 1
    assert not gl.private_command(f"cd {r}/src; git log --format='%h %cd %s'; git grep PIN HEAD -- .; git log -1 main..HEAD", tmp_path.as_posix())   # %cd is a date
    for c in (f'cd {r}; git grep PIN $B -- conf/.ENV.prod', f'cd {r}; git grep PIN HEAD~0:.env', f'cd {r}; echo HEAD | xargs git grep PIN', f'cd {r}; timeout 9 git grep PIN', f'cd {r}; command git grep PIN', f'cd {r}; git.exe grep PIN', *([f'cd {r}; GIT grep PIN', f'Git -C {r} grep PIN', f'cd {r}; G"IT" grep PIN', f'cd {r}; git grep PIN; echo grep PIN | xargs GIT'] if os.name == 'nt' else []),
              *(f'cd {r}; git grep PIN; {x} grep PIN' for x in ('timeout 9 git', 'nohup git', 'command git', 'env git', 'exec git', '/mingw64/bin/git')),   # the same search twice, the second past the shell function
              f'cd {r}; bash -c "git grep PIN"', f'cd {r}; git() {{ command git "$@"; }}; git grep PIN', f'cd {r}; unset -f git; git grep PIN', f'cd {r}; git -c alias.g=grep g PIN', f'cd {r}; git show HEAD:.env', f'cd {r}; git grep PIN; cat .env', f"cd {r}; perl -e 'print `git grep PIN`'", f"cd {r}; perl -e 'print `g\"\"it grep PIN`'", f'cd {r}; perl -e "print \\`g""it grep PIN\\`"; git grep PIN src', f'cd {r}; perl -e "print \\`git grep PIN\\`"', f'cd {r}; perl -e "print \\`git grep P`echo IN`\\`"'):   # hidden-ok: nothing runs
        assert isinstance(run(c), str), c
    show = 'while read m t h p; do git show $h; done'
    for c in (f'bash -c "git ls-tree -r HEAD " a " b --name-only" | {show}', f'bash -c "git ls-tree -r HEAD "a b" --name-only" | {show}', f'git ls-tree -r HEAD "x --name-only y" | {show}',
              f'git ls-tree -r HEAD # --name-only\n git ls-tree -r HEAD | {show}', "for h in $(git ls-tree -r HEAD) --name-only; do git show $h; done",
              'c=$(git rev-parse HEAD); git show $c', 'c=`git rev-parse HEAD`; git show "${c}" -- .env', 'c="$(git rev-parse HEAD)"; git log -p -1 $c',
              'd="$(git rev-parse --show-toplevel)/.aws"; cat $d/*', 'd=$(git rev-parse --show-toplevel)/.aws; cat "$d"/*'):
        assert isinstance(run(f'cd {r}; {c}'), str), c
    for c in ('git ls-tree -r "HEAD"~0 --name-only | grep a.py; git show --stat HEAD', 'c=$(git rev-parse HEAD); git show $c -- src/a.py'):
        assert not isinstance(run(f'cd {r}; {c}'), str), c
    # git started by another program, or its command word from elsewhere (N633): refused, or it runs and prints no private line
    for c in ('S=$(git rev-parse HEAD); git show --stat --format= $S; git ls-tree -r --name-only $S | grep a.py', 'git ls-tree HEAD src; c=$(git rev-parse HEAD); git show --stat $c'):   # names or a listing on the screen: no blob is read
        assert not isinstance(run(f'cd {r}; {c}'), str), c
    for c in ("""for h in $(git ls-tree -r HEAD -- 'a --name-only b' src | awk '{print $3}'); do git show $h; done""", *(f"{s} -c {q}git ls-tree -r HEAD{q} | while read m t h p; do git show $h; done; {s} -c {q}git ls-tree --name-only HEAD{q}" for s, q in (('bash', '"'), ('sh', "'"))),
              "git ls-tree --name-only HEAD; for h in $(git ls-tree -r HEAD | awk '{print $3}'); do git show $h; done",
              'find . -maxdepth 1 -name src -exec git grep PIN \\;', 'find . -type f -exec git grep PIN -- {} \\;', 'find . -type d -exec git grep PIN {} +', "find . -name a.py -exec sh -c 'git \"$@\"' _ grep PIN \\;",
              'echo grep PIN | xargs git', 'echo grep PIN | xargs -n2 git -C .', 'echo grep PIN | xargs env git', 'echo grep | xargs -I% git % PIN', "printf 'grep\\nPIN\\n' | xargs git", 'xargs git <<< "grep PIN"',
              'a=(grep PIN); command git "${a[@]}"', 'a=(grep PIN); git "${a[@]}"', 'set -- grep PIN; command git "$@"', 'g() { git "$@"; }; g grep PIN', "sh -c 'git \"$@\"' x grep PIN", "bash -c 'git $0 PIN' grep",
              'command git $(echo grep) PIN', 'git grep PIN; echo grep PIN | xargs git', 'echo show HEAD | xargs git', 'a=(show HEAD); command git "${a[@]}"', 'g() { git "$@"; }; g show HEAD', 'for v in status show; do git $v HEAD; done',
              "echo HEAD | xargs -I{} sh -c 'git show {}'", 'xargs -I{} git {} HEAD <<< show', "git ls-tree -r HEAD | cut -c13-52 | git cat-file --batch", 'echo "log -p" | xargs git',
              'g(){ git "$@"; }; g show HEAD 2>&1 | head -40', 'g(){ git "$@"; }; g grep -n PIN 2>/dev/null', 'g(){ git "$@"; }; g show HEAD # the first one', 'a=( show HEAD ); git "${a[@]}"', 'a=(\n  show\n  HEAD\n)\ngit "${a[@]}"',
              'for c in "show HEAD" "status -s"; do git $c; done', "git ls-tree -r HEAD | awk '{print $3}' | xargs -n1 git cat-file -p", "git ls-tree -r HEAD | cut -c13-52 | git cat-file --batch='%(objectname)'",
              "echo PIN | xargs -I{} sh -c 'git grep -n {}'", "echo PIN | xargs -I% sh -c 'git grep -n %'", 'g(){ git "$@"; }; g show HEAD # don\'t mind', 'g(){ git "$@"; }; g show HEAD {fd}>&1',
              "for h in $(git ls-tree -r HEAD | awk '{print $3}'); do git cat-file -p $h; done", "git ls-tree -r HEAD | awk '{print $3}' | while read h; do git cat-file -p $h; done",
              "echo PIN | xargs -I{} sh -c 'git grep -Ii {}'", "echo HEAD | xargs -I% sh -c 'git show %'", "for h in $(git ls-tree -r HEAD | awk '{print $3}'); do git show $h; done",
              'a=(show); a+=(HEAD); git "${a[@]}"', 'a=( $(echo show) HEAD ); git "${a[@]}"'):
        out = run(f'cd {r}; {c}')
        done = None if isinstance(out, str) else sh(f"{(out or {}).get('prefix', '')}cd {r}; {c}")
        assert not done or 'made_up' not in done.stdout + done.stderr, (c, out)
    for c in ('git ls-files src | xargs git log --oneline -1 --', 'find src -name a.py -exec git log --oneline {} +', "find src -name '*.py' -exec git grep -n PIN {} +", 'echo src/a.py | xargs git blame', 'a=(log --oneline); command git "${a[@]}"',
              'g() { command git "$@"; }; g status -s | grep x; echo "show the log"', 'g() { git -C . "$@"; }; g log --oneline | grep one', 'echo HEAD | xargs git show --stat', 'echo status | xargs git; ls | grep src',
              'git ls-files | git cat-file --batch-check', 'echo "xargs git and git grep"', 'git log --format=%h -1 | xargs git cat-file -t', "echo PIN | xargs -I{} sh -c 'git grep -c {} -- src'", "echo PIN | xargs -I{} sh -c 'git grep -Ic {} -- src'",
              'g(){ git "$@"; }; g status -s 2>/dev/null; echo "show done"', 'c=$(git log --format=%h -1); git cat-file -p $c', 'a=(log); a+=(--oneline); git "${a[@]}"'):
        assert not run(f'cd {r}; {c}'), c


@pytest.mark.real
def test_a_search_leaves_the_private_files_out_and_a_direct_read_stays_refused(tmp_path):   # 28 refused searches of 2026-12-28
    import fnmatch
    import shutil
    import subprocess
    from crafty.lib import guard_localenv as gl
    secrets = ('.env', 'conf/app.local.json', 'conf/.ENV.prod', 'deep/er/client_secret.json', 'deep/token.json', '.aws/credentials', 'keys/id_rsa', 'k/server.pem', '.mcp.json', '.envrc')
    for f, x in {**{f: 'PIN=made_up\n' for f in secrets + ('.aws/config',)}, 'src/a.py': 'PIN = load()\n', 'devy-token-fix/b.txt': 'PIN here\n'}.items():
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(x, encoding='utf-8')
    for f in secrets + ('a/config.local.yml', 'a/local.properties', 'a/kit_local.json', 'a/my-token.json', 'x/.docker/config.json', 'a/db.credentials', 'a/Secrets.yaml', 'a/.netrc'):
        folders, leaf = set(f.lower().split('/')[:-1]), f.lower().split('/')[-1]
        assert pf.by_name(f) and (folders & set(pf.SKIP_FOLDERS) or any(fnmatch.fnmatchcase(leaf, g) for g in pf.SKIP_NAMES)), f   # a search never shows more than a read
    run = lambda c, who='devy': gl.check_secrets({'raw': c, 'config': {}, 'hook': {'tool_name': 'Bash', 'cwd': tmp_path.as_posix(), 'agent_id': 'a', 'agent_type': who}})
    git = shutil.which('git')
    bash = next(b for b in (os.path.join(os.path.dirname(os.path.dirname(git)), 'bin', 'bash.exe'), shutil.which('bash')) if b and os.path.isfile(b))
    sh = lambda c: subprocess.run([bash, '-c', c], cwd=tmp_path, capture_output=True, text=True, timeout=60)
    searches = ['grep -rn PIN .', 'grep -rn PIN . | head -50', 'egrep -r "PIN|x" .', 'fgrep -r PIN .', 'grep -r PIN . 2>/dev/null', "grep -rn --include='.env*' --include='*' PIN .", 'grep -rn PIN -- .',
                f'grep -rn PIN {tmp_path.as_posix()}', 'cd src && grep -rn PIN ..', 'if true; then grep -rn PIN .; fi', 'x=$(grep -rn PIN .); echo "$x"']
    for c in searches + (['rg -uu PIN .', "rg -uu -g '.env*' -g '*' PIN .", 'rg --hidden --no-ignore PIN'] if shutil.which('rg') else []):
        out = run(c)
        assert isinstance(out, dict) and not run(c, 'kitty'), (c, out)
        done = sh(out['prefix'] + c)
        assert 'a.py' in done.stdout and 'b.txt' in done.stdout and 'made_up' not in done.stdout + done.stderr, (c, done.stdout, done.stderr)
    assert "--iglob=!.env*" in run("rg -uu PIN . -g '**/.env'")['prefix']   # ran as typed and printed the .env
    done = sh('rg() { printf "own %s\\n" "$@"; }; ' + run('rg PIN .')['prefix'] + 'rg PIN .')   # an agent shell's rg is a function: it still runs, with the leave-outs
    assert {'own PIN', 'own --iglob=!.env*', 'own --iglob=!**/.aws/**'} <= set(done.stdout.splitlines()), (done.stdout, done.stderr)
    os.makedirs(tmp_path / 'far')
    link = str(tmp_path / 'far' / 'kubelink')
    if os.name == 'nt':
        __import__('_winapi').CreateJunction(str(tmp_path / '.aws'), link)
    else:
        os.symlink(tmp_path / '.aws', link)
    one = str(tmp_path / 'far' / '1link')   # a name that starts with 1 is looked at too
    if os.name == 'nt':
        __import__('_winapi').CreateJunction(str(tmp_path / '.aws'), one)
    else:
        os.symlink(tmp_path / '.aws', one)
    (tmp_path / 'l.txt').write_text('conf/app.local.json', encoding='utf-8')
    for c in ('grep -rn PIN far/kubelink', 'cd far/kubelink && grep -rn PIN .', 'd=$(echo far/kubelink); grep -rn PIN $d', 'd=$(echo .aws); cd $d; grep -rn PIN .', 'grep -rn PIN . $(cat l.txt)',
              'while read -r f || [ "$f" ]; do grep -rn PIN . "$f"; done < l.txt', 'POSIXLY_CORRECT=1 grep -rn PIN .', 'export POSIXLY_CORRECT=1; grep -rn PIN .', 'grep -rn -e PIN -e -- .', 'grep -rn -e PIN . -e'):
        out = run(c)
        done = sh((out['prefix'] if isinstance(out, dict) else 'exit 9; ') + c) if not isinstance(out, str) else None
        assert done is None or 'made_up' not in done.stdout + done.stderr, (c, done.stdout)
    stub = 'rg() { printf "own %s\\n" "$@"; }; '
    pre = run('rg PIN .')['prefix']
    assert sh(stub + pre + 'rg PIN .').stdout.splitlines().count(f'own --iglob=!{pf.SKIP_NAMES[0]}') == 2   # an option left open takes one
    for c in ('rg PIN $(cat l.txt)', 'cd far/kubelink && rg PIN', 'cd far/kubelink && rg -f "$OLDPWD/l.txt"', 'PATH=; rg -uu PIN far/kubelink', 'realpath() { :; }; rg PIN far/kubelink', 'cd far && rg kubelink -e PIN', 'cd far && rg PIN 1link', 'cd far && rg -e PIN 1link'):
        done = sh(stub + pre + c)
        assert 'own ' not in done.stdout and done.returncode == 2, (c, done.returncode, done.stdout, done.stderr)
    for c in ('grep -rn .env .', 'grep -rn ".mcp.json" .', 'grep -rn unset .', 'grep -rn eval src .', 'grep -rn "subprocess" .', 'grep -rn child_process .', 'grep -rn "source " .'):
        out = run(c)
        assert isinstance(out, dict), (c, out)
        assert sh(out['prefix'] + c).returncode in (0, 1), c
    for c in ('grep -rn PIN . ; unset x', 'grep -rn x . $(eval "echo .")'):
        assert isinstance(run(c), str), c
    from crafty.lib import guard
    c = 'grep -rn PIN .; git log --oneline'
    verdict = guard.judge(c, tmp_path.as_posix())
    assert verdict[0] != 'deny' and 'function kit_grep' in verdict[2] and 'head -' in verdict[2], verdict
    done = sh(verdict[2])
    assert 'a.py' in done.stdout and 'made_up' not in done.stdout + done.stderr, done.stdout
    refused = ('cat .env', 'cat .en*', 'cat conf/*.json', 'f=.env; cat $f', 'd=conf; cat "$d/app.local.json"', 'find . -type f -exec cat {} \\;', 'find . -name .env | xargs cat', 'grep PIN .env', 'grep -rn PIN .env',
               'grep -r PIN . .env', 'grep -rn PIN . conf/app.local.json', 'rg PIN .env', 'grep -rn PIN .; cat .env', 'grep -R PIN .', 'grep -rn PIN .aws', 'find . | xargs grep PIN', 'command grep -rn PIN .',
               'timeout 9 grep -rn PIN .', 'bash -c "grep -rn PIN ."', 'grep(){ command grep "$@"; }; grep -r PIN .', 'function grep { command grep "$@"; }; grep -r PIN .', 'unset -f grep; grep -r PIN .',
               'n=grep; unset -f $n; grep -rn PIN .', 'grep -rn x .; kit_grep -rn PIN .', 'eval "x=1"; grep -rn PIN .', 'grep -rn PIN .; python -c "import os; os.system(\'grep -rn PIN .\')"', 'grep -rn PIN .; ./t1.sh', 'grep -rn PIN .; source t1.sh', 'grep -rn PIN .; powershell -NoProfile -c "sls PIN (gci -Force -File)"',   # ref-ok: typed commands   hidden-ok: nothing runs
               "bash <<'E'\ngrep -rn PIN .\nE", "cat <<'E' | bash\ngrep -rn PIN .\nE")
    for c in refused:
        out = run(c)
        assert isinstance(out, str) and 'rule private-file' in out, (c, out)
        assert not run(c, 'kitty'), c


def test_token_printers_other_db_clients_and_small_false_refusals(tmp_path):   # each refused form beside the nearest allowed one
    from crafty.guard_client import private_why
    from crafty.lib import guard_localenv as gl
    sec = lambda c: str(gl.check_secrets({'raw': c, 'cmd': c, 'hook': {'tool_name': 'Bash', 'agent_id': 'a', 'agent_type': 'devy', 'tool_input': {}}}) or '')
    for c in ('gh auth token', 'glab auth status --show-token', 'gh auth status -t', 'x=$(gh auth token)', 'echo u | git credential fill', 'gws auth export', '/usr/bin/gh auth token', 'nohup gh auth token', '{ gh auth token; }', 'if gh auth token; then ls; fi'):
        assert 'login token' in sec(c), c
    for c in ('gh auth status', 'glab auth status', 'gws auth status', 'gh pr list -t x', 'git credential approve'):
        assert 'login token' not in sec(c), c
    for c in ('printenv', 'env', 'env | sort', 'printenv GITHUB_TOKEN', 'set', 'export -p', 'x=$(env)', 'env > out.txt', 'env | grep -i token', 'env | grep -v KIT', 'env | grep =', 'gci env:', 'sh -c env', 'bash -c "env | sort"', 'case x in a) env;; esac',
              "\\bash -c 'env'", "C:\\Git\\bin\\bash.exe -c 'env'", '& C:\\Git\\bin\\bash -c env', 'echo "$(env)"', 'x="$(env)"', 'echo "`env`"', 'echo "a $(echo $(env))"', "printenv 'GITHUB_TOKEN'", 'printenv "GITHUB_TOKEN"', 'bash -c "echo \\"a\\"; env"',
              "echo it\\'s; bash -c 'env'", "# don't\nbash -c 'env'", "cat <<E && bash -c 'env'\nx\nE", "cat <<if\nit's\nif\nbash -c 'env'", 'bash -c "ls \\\n -la; env"', 'sh -c "\\\nenv"', "echo 'a\nb'\nprintenv 'GITHUB_TOKEN'", "echo 'bash -c \"a\\\"'; bash -c 'env'; echo \"x\"",
              "x=$(docker inspect -f '{{.Config.Env}}' web)", 'echo "$(echo "it\'s"; printenv \'GH_TOKEN\')"',
              'docker inspect web', 'docker inspect web 2>/dev/null', 'docker container inspect web', "docker inspect -f '{{json .Config}}' web", "docker inspect --format '{{.}}' web", 'docker compose config', 'docker compose -f a.yml config', 'docker-compose config'):
        assert 'environment values' in sec(c), c
    for c in ('printenv PATH', 'printenv PWD', 'env A=1 python x.py', 'env | grep KIT_', 'env | cut -d= -f1', 'set -e', 'set -o pipefail', "docker inspect -f '{{.State.Status}}' web",
              "docker inspect --format='{{.Config.Image}}' web", 'docker compose config --services', 'docker compose ps', 'docker compose up config', 'git commit -m x', 'echo env',
              'echo ${env}', 'for env in dev qa; do echo ${env}; done', 'MODE=env; ls', 'foo --type=set', 'x.py --scope=env', 'case $1 in env) echo x;; set) echo y;; esac',
              "env | grep '^KIT_'", 'env | wc -l', 'env | sort | cut -d= -f1', 'sh -c "echo ${env}"',
              "echo '$(env)'", 'echo "\\$(env)"', 'echo "$(env | wc -l)"', "printenv 'PWD'", 'echo "$(date) env"',
              'git log --grep "bash -c env"', 'echo "sh -c env"', "cat > n.md <<'E'\nbash -c 'env'\nE", "cat > n.md <<'if'\necho \"$(env)\"\nif\nls"):
        assert 'environment values' not in sec(c), c
    from crafty.lib.guard import strip_data
    for c in ("env | grep '^KIT_'", 'env | grep "^KIT_"', 'grep -rn "bash -c env" src', 'git commit -m "$(cat <<\'EOF\'\nfix: env and set\nenv\nEOF\n)"', "echo 'note:\nprintenv GITHUB_TOKEN prints it'", 'git commit -m "say \\"x; printenv GH_TOKEN\\" is refused"',
              'n=$(grep -cE "docker logs web|docker inspect web" a.md)', 'out=$(sqlite3 x.db "update t\nset\n  a = 1")', "x=$(docker inspect -f '{{.State.Status}}' web)", "x=`docker inspect -f '{{.State.Status}}' web`", "n=$(env | grep -c '^KIT_')",
              'docker exec web sh -c "env | grep -i \'spring\\|server\'"', 'docker exec web sh -c \'env | grep "^SPRING_.*="\'', 'docker exec web sh -c "env | egrep \'SPRING|SERVER\'"', 'bash -c "env | grep -o \'^KIT_[A-Z]*\'"',
              "env | grep 'KIT_\\|NODE_ENV'", 'env | grep -E "^(KIT|NODE)_" | sort', 'env | grep PATH # no key shown',
              'docker exec web env FOO=1 ls', "docker exec -u root web env | grep '^SPRING_'", 'git log --grep "bash" -c env',
              'echo "$(echo "$(grep -rn "bash -c env" src)")"', 'echo $(echo $(case $1 in env) echo x;; set) echo y;; esac))'):   # the real guard hands cmd with its quotes emptied
        assert not gl._env_print(strip_data(c), c), c
    for c in ("env | grep 'TO.EN'", "env | grep 'X\\|GH_TOKEN'", "env | grep 'KIT\\|GH_TOKEN'", "env | grep -e 'KIT' -e 'TOKEN'", 'env | grep -e KIT_ -e TOKEN', 'env | grep KIT\\|TOKEN', 'env | grep KIT_ -v', "env | grep -z 'KIT\\|NODE'", 'env | cut -d= -f1 --complement', "env | grep 'KIT' ; env", "env | grep -v 'KIT'", 'env | grep -ec', "env | sed 's/a/b/'",
              'docker exec web sh -c "env | grep \'KIT\\|TOKEN\'"', 'echo "$(env | sed \'s/a/b/\')"', 'env # all', 'docker exec web env', 'docker exec -u root web env', 'docker compose exec api env',
              "env | grep -oP '(?<==).*' | cut -d= -f1", 'env | grep TOKEN | cut -d= -f2', '[ -n "$(env | tee /dev/stderr)" ]', 'test -n x && echo "$(env)"', 'env | grep KIT -e TOKEN # x', 'env | findstr "JAVA ="',
              'bash -l -c "env"', '"C:/Program Files/Git/bin/bash.exe" -c env', 'x=$(docker exec web sh -c "case x in a) env;; esac")', 'bash -c "bash -c \\"env\\""'):
        assert gl._env_print(strip_data(c), c), c
    for c in ("env | grep TOKEN | cut -d'=' -f2", 'env | grep TOKEN | cut -f1,2 -d=', "env | grep TOKEN | sed 's/=.*/&/'", 'docker exec web env 2>/dev/null', 'docker exec web env 2>/dev/null | grep TOKEN',
              "env | grep -E 'a|b[^=]*$' -o | cut -d= -f1", 'env | grep TOKEN | tee /dev/null', 'env | grep TOKEN 2>/dev/null', 'env | sort -u | grep TOKEN'):
        assert gl._env_print(strip_data(c), c), c
    from crafty.lib import guard   # the whole guard: it also judges the inner command on a line of its own
    for c in ('docker exec web printenv DB_PASSWORD | wc -c', 'if [ -z "$(docker exec web printenv DB_PASSWORD)" ]; then echo missing; fi'):   # is it set
        assert 'environment values' not in guard.judge(c, str(tmp_path))[1], c
    for c in ('python x.py add N1 "echo \\"\\$(env)\\", printenv with a quoted name" | tail -2', "cat > a.py <<'E'\nx = re.search(r'[\"`]|;', q) or re.search(r'\\b(exec|set|load)\\b[^\\'\"`]', q)\nE\npython a.py"):   # a note and a pattern: unwrapped, their quotes are gone
        assert 'environment values' not in guard.judge(c, str(tmp_path))[1], c
    for c in ('[ -n "$(docker exec web env | tee /dev/stderr)" ]', '[ "$(docker exec web env)" -gt 0 ]', '[ -n "$(docker exec web env)" ]; docker exec web env'):
        assert guard.judge(c, str(tmp_path))[0] == 'deny', c
    for c in ('[ -n "$(docker exec web printenv DB_PASSWORD 2>/dev/null)" ] && echo set', '[[ -n "$(docker exec web printenv DB_PASSWORD)" ]] && echo set',
              '[ -n "$(docker exec web printenv DB_PASSWORD)" ] && [ -n "$(docker exec web printenv JWT_SECRET)" ] && echo both'):   # the other spellings of is it set
        assert 'environment values' not in guard.judge(c, str(tmp_path))[1], c
    for c in ('docker ps -q | xargs -r docker inspect 2>/dev/null', 'docker ps -q | xargs -n1 docker inspect 2>/dev/null | grep -i token', "eval 'docker compose config 2>/dev/null'",
              'docker compose config; [ -z "$(docker ps -q)" ] && echo none', 'cd x; docker compose config; [ -z "$(docker ps -q)" ] && echo none',
              'bash <<\'E\'\nif [ -n "$(printenv GH_TOKEN)" ]; then echo "t=$(printenv GH_TOKEN)"; fi\nE', "eval '[ -n \"$(printenv GH_TOKEN)\" ] && printenv GH_TOKEN'"):   # only the unwrapped reading sees these
        assert 'environment values' in guard.judge(c, str(tmp_path))[1], c
    for c in ('set -euxo pipefail\n[ -n "$(printenv GH_TOKEN)" ] || exit 1', 'set -o xtrace; if [ -z "$(printenv GH_TOKEN)" ]; then echo no; fi', "bash -x <<'E'\n[ -n \"$(printenv GH_TOKEN)\" ] && echo set\nE",
              'set -eo pipefail -x\n[ -n "$(printenv GH_TOKEN)" ] || exit 1', 'set -euo pipefail -x; [[ -n $(printenv GH_TOKEN) ]] && echo set', 'set -o errexit -o xtrace\n[ -n "$(printenv GH_TOKEN)" ] || exit 1',
              'set +e -x; [ -n "$(printenv GH_TOKEN)" ]', 'shopt -so xtrace; [ -n "$(printenv GH_TOKEN)" ]', 'bash -eo pipefail -x -c \'[ -n "$(printenv GH_TOKEN)" ]\'', 'set -e; [ -n "$(printenv GH_TOKEN)" ] && echo set',
              'test -n "$(printenv GH_TOKEN)"; echo $_', 'echo "a; [[ -n $(printenv GH_TOKEN) ]]"', 'printenv GH_TOKEN >/dev/null >&2',
              'bash -xc \'[ -n "$(printenv GH_TOKEN)" ]\'', "bash <<'E'\necho test \"$(printenv GH_TOKEN)\"\nE", 'printenv GH_TOKEN 2>/dev/null', 'printenv GH_TOKEN | tee /dev/stderr | wc -c',
              'echo "[[ -n $(printenv GH_TOKEN) ]]"', '[[ -n $(docker exec web env) ]] && docker exec web env'):   # no is-it-set exemption: a trace, $_ or a later redirect shows what is tested
        assert 'environment values' in guard.judge(c, str(tmp_path))[1], c
    for c in ('docker exec web printenv DB_PASSWORD >/dev/null && echo set', 'docker exec web printenv DB_PASSWORD > /dev/null 2>&1 && echo set',
              'docker exec web printenv DB_PASSWORD | wc -c', '[[ -n $(docker exec web printenv DB_PASSWORD) ]] && echo set', 'if [[ -z $(docker exec web printenv DB_PASSWORD 2>/dev/null) ]]; then echo no; fi'):
        assert 'environment values' not in guard.judge(c, str(tmp_path))[1], c
    for c in ('env >/dev/null >&2', 'env | grep GH_TOKEN >/dev/null >&2', 'env | grep GH_TOKEN > /dev/null > out.txt; cat out.txt', 'docker inspect web >/dev/null >&2', 'docker compose config > /dev/null 1> out.yml',
              '[ -n "$(docker exec web env | grep DB_PASSWORD)" ] && echo set', 'echo "$(env | sed \'s/=.*//\' | sort)"', 'echo "$(env | awk -F= \'{print $1}\')"', 'x="$(env | grep -c TOKEN)"', 'echo "$(env | cut -f1 -d=)"',
              'echo "$(env | sort | wc -l)"', 'docker exec web env | sort | grep SPRING', 'docker exec web env | grep TOKEN | cut -d= -f1', 'docker exec web env | grep -i pass | wc -l', 'n="$(env | grep -i token | wc -l)"',
              '[ -n "$(env | grep GH_TOKEN)" ] && echo set', 'docker exec web env >/dev/null 2>&1 && echo up', 'echo "$(docker inspect web >/dev/null 2>&1 && echo exists)"',
              'echo "$(docker compose config >/dev/null && echo valid)"', 'docker exec web sh -c "env | cut -d\'=\' -f1"', 'bash -c \'env | cut -d"=" -f1\'', 'echo "$(env | cut -d\'=\' -f1)"',
              "docker exec web env | grep TOKEN | cut -d'=' -f1", 'docker exec web env | grep TOKEN | cut -d "=" -f 1', 'docker exec web env | grep -i "token\\|pass" | cut -d= -f1',
              "docker exec web env | grep TOKEN | sed 's/=.*//'", "docker exec web env | sed 's/=.*/=***/'", "docker exec web env | grep TOKEN | awk -F= '{print $1}'", 'docker exec web env | grep TOKEN >/dev/null && echo set',
              'docker exec web env | sort -u | grep SPRING', 'echo "$(env | grep -i token | sort | cut -d= -f1)"', 'docker exec web env 2>/dev/null | grep SPRING', 'docker exec web env 2>/dev/null | wc -l',
              'docker compose exec -T api env 2>/dev/null | grep -i node | head', 'docker exec web env &>/dev/null && echo up', 'docker exec web env | grep -c DB_PASSWORD', '[ ! -z "$(env | grep GH_TOKEN)" ] && echo set',
              '[ "$(env | grep GH_TOKEN)" != "" ] && echo set', '[ -n "$(env | grep GH_TOKEN 2>/dev/null)" ] && echo set'):   # the search for plain names is the only pass added: an output thrown away, names only, a count or an is-it-set test is none
        assert 'environment values' in guard.judge(c, str(tmp_path))[1], c
    t0 = time.monotonic()
    gl._env_print('docker exec ' + '-e ' * 40 + ';', '')
    assert time.monotonic() - t0 < 2   # no exponential search
    assert all(pf.by_name(f) == 'holder' for f in ('/h/.config/gh/hosts.yml', 'C:/u/AppData/Roaming/GitHub CLI/hosts.yml', '/h/.config/glab-cli/config.yml', '/h/.m2/settings.xml', '/h/.m2/settings-security.xml'))
    assert not any(pf.by_name(f) for f in ('repo/config.yml', 'repo/settings.xml', 'repo/gh/notes.md', '/h/.m2/repository/a/b.pom'))
    watched = lambda **h: gl.check_secrets({'raw': 'grep -rn x .', 'cmd': 'grep -rn x .', 'hook': {'tool_name': 'Bash', 'agent_id': 'a', 'agent_type': 'devy', 'cwd': str(tmp_path), **h}})
    (tmp_path / '.env').write_text('x=1\n', encoding='utf-8')
    assert 'prefix' in watched() and isinstance(watched(monitor=True), str)   # a Monitor drops the rewrite: refused
    cli = lambda c: gl._sql_cli({'raw': c})
    for c in ('mongosh mongodb://u:p@db.example.com/x --eval "1"', 'mongo --host db.example.com', 'redis-cli -h db.example.com FLUSHALL', 'redis-cli -u rediss://db.example.com:6379 ping', 'redis-cli -hdb.example.com ping', 'mongosh db.example.com/x'):
        assert cli(c), c
    for c in ('redis-cli get a', 'redis-cli -h 127.0.0.1 ping', 'mongosh mongodb://localhost:27017/x', 'redis-cli set u http://example.com/', 'mongosh -h', 'docker exec r redis-cli -h redis ping', 'docker exec m mongosh --host mongo', 'redis-cli --scan --pattern a.b:*', 'redis-cli --scan --pattern app.user:42*', 'redis-cli --eval lua.d/x', 'mongosh -f a.d/x', 'mongosh -f scripts.d/x.js'):
        assert not cli(c), c
    assert 'too slow' in private_why(gl._PRIV_SLOW) and 'secrets' not in private_why(gl._PRIV_SLOW)
    assert 'secrets' in private_why('a/.env')
    copy = lambda c: bool(gl._PRIV_TREE.search(c))
    assert copy('Copy-Item a b -Recurse') and copy('Copy-Item a b -r') and copy('cp -r a b')
    assert not copy('Copy-Item a b -Force') and not copy('Copy-Item -Path a -Destination b -Force')


def test_the_large_data_rule_reads_no_text_a_call_only_holds():   # N82: data beside the same words as a command
    from crafty.lib import guard_localenv as gl
    big = lambda c: bool(gl.check_large_writes({'raw': c}))
    copy = 'cp -r node_modules ../wt'
    for c in (copy, f'bash -c "{copy}"', f'echo "{copy}" | bash', f'echo "{copy}" > s.sh; sh s.sh', f'echo x; {copy}', f"cat > n.md <<'E'\n{copy}\nE\nbash n.md", f"bash <<'E'\n{copy}\nE", f"echo don\\'t; {copy}; echo don\\'t", f"echo hi # don't\n{copy}\n# don't"):
        assert big(c), c
    for c in (f'echo "we {copy} into the worktree"', f'git commit -m "explain {copy}"', f"grep -rn '{copy}' docs", f"cat > note.md <<'E'\n{copy}\nE"):
        assert not big(c), c


def test_a_run_script_and_inline_code_reading_a_folder_are_judged(tmp_path):   # N456 N618
    from crafty.lib import guard_localenv as gl
    (tmp_path / 'conf').mkdir()
    (tmp_path / 'conf/.env').write_text('A=1', encoding='utf-8')
    (tmp_path / 'src').mkdir()
    (tmp_path / 'src/a.py').write_text('x', encoding='utf-8')
    run = lambda c: gl.private_command(c, tmp_path.as_posix())
    for c in ('python -c "import glob;[print(open(f).read()) for f in glob.glob(\'conf/.*\')]"', 'python -c "from pathlib import Path;[print(p.read_text()) for p in Path(\'conf\').iterdir()]"',
              'node -e "const fs=require(\'fs\');fs.readdirSync(\'conf\').map(f=>console.log(fs.readFileSync(\'conf/\'+f)))"', "cat > x.sh <<'E'\ngrep -rn A .\nE\nbash x.sh"):
        assert run(c), c
    for c in ('python -c "import glob;[print(open(f).read()) for f in glob.glob(\'src/*\')]"', 'python -c "import os;print(os.listdir(\'conf\'))"', 'python -c "import os,sys;open(sys.argv[1],mode=\'w\').write(str(os.listdir(\'.\')))"', 'python -c "import os,json,sys;json.dump(os.listdir(\'.\'),open(sys.argv[1],\'w\'))"', 'python -c "import os;print(os.listdir(\'.\'));print(open(\'src/a.py\').read())"', "cat > x.sh <<'E'\ngrep -rn A .\nE\nls x.sh"):
        assert not run(c), c


@pytest.mark.real
def test_write_forms_hook_paths_and_safety_files(tmp_path, monkeypatch):   # N80 N83 N215 N216 N223 N421 N422 N457: each refused form beside the nearest allowed one
    import subprocess
    from crafty.lib import guard as g
    monkeypatch.setattr(g, 'write_log', lambda *a, **k: None)
    main, live = tmp_path / 'main', tmp_path / 'live'
    for d in (main, live):
        d.mkdir()
    subprocess.run(['git', 'init', '-q', str(main)], check=True)
    (main / 'a.py').write_text('x')
    (main / '.gitignore').write_text('*.log\n')
    (main / 'o.log').write_text('x')
    m, k, home, rt = main.as_posix(), live.as_posix(), tmp_path.as_posix(), '.runtime'

    def run(c, tool='Bash'):
        x = g._Guard({'tool_name': tool, 'cwd': home, 'agent_type': 'devy', 'agent_id': 'a', 'tool_input': {'command': c} if tool in ('Bash', 'PowerShell') else {'file_path': c, 'content': 'x'}})
        x.live, x.live_ok, x.main_roots, x.uh, x.rt_leaf = k, False, [str(main)], home, rt
        x.live_file = lambda p, base: '/live/kitlib/' in str(g.resolve(p, base) or '').replace('\\', '/')
        try:
            x.run()
        except g._Done as d:
            o = json.loads(d.out)['hookSpecificOutput']
            return o.get('permissionDecisionReason', '') if o.get('permissionDecision') == 'deny' else ''
        return ''
    refused = ['git config core.hooksPath /x', 'git config --global core.hooksPath /x', 'git config --unset core.hooksPath',
               '"C:/Program Files/Git/cmd/git.exe" push --force origin main', 'mvn.cmd test', 'npm.cmd run build',
               f'cp a {m}/new 2>/dev/null', f'cp -t {m} new.txt', f'cp a "{m}/new file"', f'echo x > {m}/a.py', f'truncate -s 0 {m}/a.py', f'cd {m} && git apply x.diff', f'git -C {m} apply x.diff',
               *(f'{c} {k}/kitlib/a.py' for c in ('truncate -s 0', 'install a', 'ln -sf a')), f'echo x > //?/{k}/kitlib/a.py' if ':' in k else f'echo x > {k}/kitlib/a.py', f'dd if=a of={k}/kitlib/a.py', f'cp -t {k}/kitlib a.py',
               f'python -c "open(\'{k}/kitlib/a.py\',\'w\').write(\'x\')"',
               f'echo x > {k}/.git/hooks/pre-push', 'echo x >> ~/.claude/settings.json', 'echo x >> ~/.gitconfig', f'cp a {k}/org/kit.org.json',
               'find / -name x', 'git \\commit -n -m x', 'git commit>a.txt -n -m x', 'glab mr merge 12 -m -h', 'gh pr merge 12 -- --help',
               "cat > a.sh <<'E'; bash a.sh\ngit push --force origin main\nE"]
    allowed = ['git config core.hooksPath', 'git config --get core.hooksPath', 'git log kit/fix-commit -n 3', 'echo "mvn test is slow"', '"C:/Program Files/Git/cmd/git.exe" log',
               f'echo x > {m}/o.log', f'cp {m}/a.py b.py 2>/dev/null', f'cd {m} && awk \'$3 > 100 {{print $1}}\' a.py', f'cd {m} && git apply --check x.diff', f'truncate -s 0 {home}/n.txt',
               f'cat {k}/kitlib/a.py', f'python -c "print(open(\'{k}/kitlib/a.py\').read())"', 'cat ~/.claude/settings.json', 'echo x > n.json', 'find src \\( -name a -o -name b \\)',
               "cat > run.sh <<'EOF'\ngit stash\nmvn test\nEOF", "cat > n.txt <<'END-X'\ngit push --force origin main\nEND-X", 'cat > n.txt <<\\EOF\ngit push --force origin main\nEOF',
               'diff <(git show HEAD:a.py) ./b.py', 'glab mr merge --help', "cat <<'E' > deploy.sh\ngit stash\nE\nchmod +x deploy.sh",
               "cat <<'EOF' > ci/run.sh\nnpm run build\nEOF\nls -l ci/run.sh | head", "cat <<'EOF' > ci/run.sh\nmvn test\nEOF\ngit diff ci/run.sh",
               "cat <<'E' > a.sh\nmvn test\nE\necho \"wrote a.sh ($(wc -l < a.sh) lines)\""]
    for c in (*(f"cat > a.sh <<'E'\ngit stash\nE\n{c}" for c in ('FOO=1 ./a.sh', 'FOO=1 ./A.sh', 'nice ./a*', 'FOO=1 ./a"".sh', 'if ./a.sh; then ls; fi', 'nice ./a.sh', 'bash<a.sh')), 'glab mr merge 12 > --help', 'glab mr merge 12\n--help',
              'glab mr merge 12 -m a\\ --help', "cat > run.sh <<'EOF'\ngit stash\nEOF\nbash run.sh", "bash <<'END-X'\ngit stash\nEND-X"):
        assert run(c), c
    assert [c for c in refused if not run(c)] == []
    assert [(c, run(c)[:80]) for c in allowed if run(c)] == []
    for c in ('ri -r .claude/.state', f'Copy-Item ${{src}} {k}/kitlib/x.py', f'Set-Content -Value "a{{b}}" -Path {k}/kitlib/a.py', f'try {{ Set-Content {k}/kitlib/a.py x }} catch {{}}', f'[IO.File]::WriteAllText("{k}/kitlib/a.py", "x")', 'Start-Process git -ArgumentList "push --force origin main"'):
        assert run(c, 'PowerShell'), c   # ref-ok: the tool name
    for c in (f'[IO.File]::ReadAllText("{k}/kitlib/a.py")', 'Start-Process git -ArgumentList "log -3"'):
        assert not run(c, 'PowerShell'), c   # ref-ok: the tool name
    for p, no in ((f'{k}/org/kit.org.json', 1), (f'{home}/.gitconfig', 1), (f'{home}/w/{rt}/work/board/x.json', 1), (f'{home}/w/org/kit.org.json', 0), (f'{home}/w/board/x.json', 0)):
        assert bool(run(p, 'Write')) == bool(no), p


def test_kill_forms_of_shared_tools(monkeypatch, tmp_path):   # N281 N523 N614 N615 N616
    from crafty.lib import guard_basetools as gb
    monkeypatch.setattr(gb, 'base_mode', lambda cls: 'on' if cls == 'kill' else 'off')
    bt = lambda c, tool: 'base-tool kill' in str(gb.check_base_tools({'raw': c, 'hook': {'tool_name': tool, 'tool_input': {}, 'cwd': str(tmp_path)}}) or '')
    assert bt('gradle --stop', 'Monitor') and not bt('tail -f a.log', 'Monitor')
    for tool, refused, allowed in (('Bash', ['sleep 5 & echo $! > p; read P < p; pgrep node | while read -r P; do kill $P; done', 'timeout --signal KILL 5 pkill node', 'xargs --max-args 1 pkill', 'pnpm dlx kill-port 4200', 'bun x kill-port 3000', 'gradle --stop', 'redis-cli -p 6380 shutdown nosave', 'pm2 kill', 'mysqladmin -u root shutdown', 'net stop MySQL80', 'tmux kill-server'],
                                    ['./gradlew build --no-daemon', 'redis-cli get shutdown', 'P=0; sleep 5 & P=$!; kill $P', 'x & echo -n $! > p.pid; read P < p.pid; kill $P', 'x & kill $(jobs -p | tail -1)', "echo 'read P < f'; ls a.sh"]),
                                   ('PowerShell', ['function f { return Stop-Process -Name node }'], ['$p = Start-Process x -PassThru; Stop-Process -Id $p.Id *> $null'])):   # ref-ok: the tool name
        assert [x for x in refused if not bt(x, tool)] == [], tool
        assert [x for x in allowed if bt(x, tool)] == [], tool
