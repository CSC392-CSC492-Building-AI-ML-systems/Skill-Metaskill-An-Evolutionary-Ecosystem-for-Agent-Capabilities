"""What a run did, as robustness compares it (metaskill/evaluate/trace.py, MET-74)."""

import json
import os

import pytest

from metaskill.evaluate import trace
from metaskill.evaluate.trace import (
    DELETED, DIGEST, JSON, TEXT, ProducedFile, produced_files, tool_sequence)


@pytest.fixture
def fixtures(tmp_path):
    source = tmp_path / "source"
    (source / "data").mkdir(parents=True)
    (source / "data" / "rows.csv").write_text("a\n1\n", encoding="utf-8")
    (source / "config.json").write_text('{"x": 1}', encoding="utf-8")
    return [source / "data", source / "config.json"]


def copy_of(fixtures, tmp_path):
    """The run's folder as the sandbox lays it out: each fixture under its own name."""
    import shutil

    work = tmp_path / "work"
    work.mkdir()
    for f in fixtures:
        (shutil.copytree if f.is_dir() else shutil.copy2)(f, work / f.name)
    return work


# --- Produced files ------------------------------------------------------------------


def test_untouched_fixtures_are_not_produced(fixtures, tmp_path):
    assert produced_files(copy_of(fixtures, tmp_path), fixtures) == {}


def test_new_changed_and_deleted_files_in_folders_are_produced(fixtures, tmp_path):
    work = copy_of(fixtures, tmp_path)
    (work / "data" / "rows.csv").write_text("a\n2\n", encoding="utf-8")
    (work / "config.json").unlink()
    (work / "out").mkdir()
    (work / "out" / "readout.json").write_text('{\n  "b": [1, 2],\n  "a": "x"\n}',
                                                encoding="utf-8")
    assert produced_files(work, fixtures) == {
        "config.json": ProducedFile(DELETED, ""),
        "data/rows.csv": ProducedFile(TEXT, "a\n2"),
        "out/readout.json": ProducedFile(JSON, '{"a":"x","b":[1,2]}'),
    }


def test_formatting_is_not_a_difference_but_content_is(tmp_path):
    def made(name, content):
        work = tmp_path / f"w{len(list(tmp_path.iterdir()))}"
        work.mkdir()
        (work / name).write_text(content, encoding="utf-8")
        return produced_files(work, [])[name]

    assert made("r.json", '{"a": 1, "b": 2}') == made("r.json", '{"b":2,\n"a":1}\n')
    assert made("r.json", '{"a": 0.0163}') != made("r.json", '{"a": 0.016341}')
    assert made("s.py", "x = 1\n\n   y = 2  \r\n") == made("s.py", "x = 1\ny = 2")
    assert made("bad.json", "{not json") == ProducedFile(TEXT, "{not json")


def test_binary_large_and_cache_files(tmp_path, monkeypatch):
    work = tmp_path / "work"
    (work / "__pycache__").mkdir(parents=True)
    (work / "__pycache__" / "m.cpython-312.pyc").write_bytes(b"\x00stamp")
    (work / "stray.pyc").write_bytes(b"\x00stamp")
    (work / "chart.png").write_bytes(b"\x89PNG\xff\xfe")
    (work / "big.txt").write_text("x" * 50, encoding="utf-8")
    monkeypatch.setattr(trace, "MAX_FILE_BYTES", 10)
    found = produced_files(work, [])
    assert set(found) == {"chart.png", "big.txt"}  # caches are not the run's work
    assert found["chart.png"].kind == DIGEST and found["big.txt"].kind == DIGEST
    # A digest still compares exactly: the same bytes agree.
    assert produced_files(work, [])["big.txt"] == found["big.txt"]


def test_the_kept_total_and_file_count_are_capped_in_path_order(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    for i in range(5):
        (work / f"f{i}.txt").write_text("12345", encoding="utf-8")
    monkeypatch.setattr(trace, "MAX_KEPT_BYTES", 12)
    found = produced_files(work, [])
    assert [found[f"f{i}.txt"].kind for i in range(5)] == [TEXT, TEXT, DIGEST, DIGEST, DIGEST]
    monkeypatch.setattr(trace, "MAX_FILES", 3)
    assert list(produced_files(work, [])) == ["f0.txt", "f1.txt", "f2.txt"]


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_links_are_left_out_on_both_sides(tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("secret", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    (work / "link.txt").symlink_to(outside)
    (work / "linked-dir").symlink_to(tmp_path)
    assert produced_files(work, []) == {}


# --- Tool calls ----------------------------------------------------------------------


def test_tool_calls_keep_names_programs_and_files_not_contents():
    # MET-74, version 3: each call is its tool's name, the programs its command runs and
    # the files it names, relative to the run's folder. What it wrote is left out, so
    # nothing a call carried is kept.
    secret = "sk-not-a-real-key"
    one = tool_sequence([("terminal", '{"command": "cd /work &&  python  run.py"}'),
                         ("write_file", f'{{"path": "/work/out.json", "content": "{secret}"}}')],
                        root="/work")
    assert one == ["terminal", "run:python", "path:run.py", "write_file", "path:out.json"]
    assert secret not in "".join(one)
    # Arguments that are not a JSON object give the name alone.
    assert tool_sequence([("terminal", "not json"), ("write_file", "{}")]) == [
        "terminal", "write_file"]
    assert tool_sequence([("write_file", "{}"), ("terminal", "{}")]) == ["write_file", "terminal"]


@pytest.mark.parametrize("command, expected", [
    # Quoted code and heredoc bodies are how the run wrote its script: left out.
    ("""python3 -c 'import json; print(open("x.json"))'""", ["run:python"]),
    ("python3 - 1 2 <<'EOF'\nimport math\nprint(math.sqrt(2))\nEOF\ncat out.txt",
     ["run:python", "run:cat", "path:out.txt"]),
    # Pipes, chains, assignments, wrappers and redirections.
    ("FOO=1 sudo head -n 5 data.csv | sort > /work/sorted.csv 2>/dev/null",
     ["run:head", "path:data.csv", "run:sort", "path:sorted.csv"]),
    ("ls -la; /usr/bin/python3.12 ./run.py && cat run.py",
     ["run:ls", "run:python", "path:run.py", "run:cat"]),  # each feature once per call
    ("cd /work", []),
    # A quoted file name is the same file as an unquoted one; other quoted text is not.
    ("""python3 'analyze.py' "experiment.csv" 'my file.csv' "a;b.csv\"""",
     ["run:python", "path:analyze.py", "path:experiment.csv"]),
    ("""cat '/work/out.json' && echo 'done'""", ["run:cat", "path:out.json", "run:echo"]),
    # A here-string has no body: the lines after it are still read.
    ('python3 calc.py <<< "hello"\ncat out.json\nrm tmp.csv',
     ["run:python", "path:calc.py", "run:cat", "path:out.json", "run:rm", "path:tmp.csv"]),
    ("cat <<-'END' > notes.txt\nhidden.csv\nEND\nls",
     ["run:cat", "path:notes.txt", "run:ls"]),
    # Dotted names without a known extension are not files; option values are.
    ("echo scipy.stats done", ["run:echo"]),
    ("python3 run.py --out=result.json -o plot.png --level=3",
     ["run:python", "path:run.py", "path:result.json", "path:plot.png"]),
    ("cp data/raw data/backup", ["run:cp", "path:data/raw", "path:data/backup"]),
    # A wrapper's own options, and their values, are not the program.
    ("sudo -u root cat a.json", ["run:cat", "path:a.json"]),
    ("env -i FOO=1 python3 run.py", ["run:python", "path:run.py"]),
    ("sudo -- nohup time -p python3 run.py", ["run:python", "path:run.py"]),
    ("timeout -s KILL 60 nice -n 5 python3 run.py", ["run:python", "path:run.py"]),
    # Redirections with an `&` are not command separators.
    ("python3 run.py 2>&1 | tee log.txt",
     ["run:python", "path:run.py", "run:tee", "path:log.txt"]),
    ("python3 run.py &> out.txt >&2", ["run:python", "path:run.py", "path:out.txt"]),
    # A `<<` inside quotes is not a heredoc, and an escaped quote opens no string.
    ('echo "a << b"\ncat x.csv\nb', ["run:echo", "run:cat", "path:x.csv", "run:b"]),
    (r"echo it\'s; cat a.csv", ["run:echo", "run:cat", "path:a.csv"]),
    # Shell keywords, loop headers, arithmetic and leading redirections are not programs.
    ("for f in *.csv; do python3 run.py $f; done", ["run:python", "path:run.py"]),
    ("while read l; do echo $((1 + 2)); done < in.txt",
     ["run:read", "run:echo", "path:in.txt"]),
    ("{ cat a.csv; } > c.txt", ["run:cat", "path:a.csv", "path:c.txt"]),
    # `[` and `[[` are `test`; `&&` inside `[[ ]]` does not split the command.
    ("[ -f a.csv ] && cat a.csv", ["run:test", "path:a.csv", "run:cat"]),
    ("[[ -f a.csv && -f b.csv ]]", ["run:test", "path:a.csv", "path:b.csv"]),
    # A continued line is one command; a heredoc body ending in `\` still ends.
    ("python3 run.py \\\n  --out result.json \\\n  --in data.csv",
     ["run:python", "path:run.py", "path:result.json", "path:data.csv"]),
    ("cat <<EOF > a.txt\nline \\\nEOF\nls", ["run:cat", "path:a.txt", "run:ls"]),
    # A folder with or without its trailing slash is one folder.
    ("ls /work/ data/", ["run:ls", "path:.", "path:data"]),
    # xargs runs the next program.
    ("ls *.csv | xargs -I {} cp {} backup/", ["run:ls", "run:cp", "path:backup"]),
])
def test_commands_give_their_programs_and_files(command, expected):
    sequence = tool_sequence([("terminal", json.dumps({"command": command}))], root="/work")
    assert sequence == ["terminal", *expected]


@pytest.mark.parametrize("one, other", [
    ("./run.sh", "bash run.sh"),
    ("./run.py --out=a.json", "python3 run.py --out=a.json"),
    ("python3 -m pytest tests/test_a.py", "pytest tests/test_a.py"),
    ("[ -f a.csv ]", "test -f a.csv"),
])
def test_the_same_program_spelt_two_ways_gives_the_same_features(one, other):
    def features(command):
        return tool_sequence([("terminal", json.dumps({"command": command}))], root="/work")
    assert features(one) == features(other)


def test_a_path_argument_with_a_trailing_slash_is_the_same_folder():
    def features(path):
        return tool_sequence([("read_file", json.dumps({"path": path}))], root="/work")
    assert features("/work/sub/") == features("/work/sub") == ["read_file", "path:sub"]
    assert features("/work/") == ["read_file", "path:."]


def test_paths_outside_the_folder_are_kept_as_given_and_features_are_capped():
    assert tool_sequence([("read_file", '{"path": "/tmp/skill/SKILL.md"}')], root="/work") == [
        "read_file", "path:/tmp/skill/SKILL.md"]
    assert tool_sequence([("read_file", '{"path": "/workspace/a.py"}')], root="/work") == [
        "read_file", "path:/workspace/a.py"]  # another folder, not inside /work
    many = " ".join(f"f{i}.txt" for i in range(50))
    sequence = tool_sequence([("terminal", json.dumps({"command": f"cat {many}"}))])
    assert len(sequence) == 1 + trace.MAX_FEATURES_PER_CALL


def test_long_sessions_are_bounded():
    assert len(tool_sequence([("t", "{}")] * (trace.MAX_TOOL_CALLS + 5))) == trace.MAX_TOOL_CALLS
