"""Unit tests for @path mention resolution and ACP resource_link generation."""
from __future__ import annotations

import importlib.util
import mimetypes
from pathlib import Path

from agentbox.cli_agents import at_mentions, runner


def test_plain_and_quoted_mentions_and_trailing_punctuation(tmp_path):
    a_py = tmp_path / 'a.py'
    a_py.write_bytes(b'x = 1\n')
    (tmp_path / 'src').mkdir()
    app_py = tmp_path / 'src' / 'app.py'
    app_py.write_bytes(b'pass\n')
    (tmp_path / 'My Docs').mkdir()
    doc_md = tmp_path / 'My Docs' / 'b c.md'
    doc_md.write_bytes(b'# Hi\n')
    notes = tmp_path / 'notes.txt'
    notes.write_bytes(b'note\n')

    prompt = 'Check @a.py, (@src/app.py); @"My Docs/b c.md"! And @notes.txt: done. Ignore email user@a.py.'
    assert at_mentions.resolve_at_mentions(prompt, tmp_path) == [
        a_py.resolve(),
        app_py.resolve(),
        doc_md.resolve(),
        notes.resolve(),
    ]


def test_outside_project_paths_ignored(tmp_path):
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'sub').mkdir()
    inside = project / 'ok.py'
    inside.write_bytes(b'1\n')
    outside = tmp_path / 'x.txt'
    outside.write_bytes(b'secret\n')

    outside_abs = str(outside.resolve())
    outside_posix = outside.resolve().as_posix()
    prompt = (
        f'@../x.txt @sub/../../x.txt @{outside_abs} @"{outside_abs}" '
        f'@{outside_posix} @/etc/passwd @\\\\evil\\share\\file.txt @//evil/share/file.txt @ok.py'
    )
    assert at_mentions.resolve_at_mentions(prompt, project) == [inside.resolve()]
    links = at_mentions.resource_links(prompt, project)
    assert [link['uri'] for link in links] == [inside.resolve().as_uri()]


def test_missing_files_and_directories_ignored(tmp_path):
    (tmp_path / 'sub').mkdir()
    ok = tmp_path / 'ok.py'
    ok.write_bytes(b'pass\n')

    assert at_mentions.resolve_at_mentions('@missing.py @sub @. @ok.py', tmp_path) == [ok.resolve()]


def test_dedupe_and_max_files(tmp_path):
    files = []
    for i in range(25):
        p = tmp_path / f'f{i}.py'
        p.write_bytes(b'x\n')
        files.append(p)

    dup_prompt = '@f0.py @./f0.py @"f0.py" @f1.py @f2.py'
    assert at_mentions.resolve_at_mentions(dup_prompt, tmp_path) == [
        files[0].resolve(),
        files[1].resolve(),
        files[2].resolve(),
    ]
    assert at_mentions.resolve_at_mentions(dup_prompt, tmp_path, max_files=2) == [
        files[0].resolve(),
        files[1].resolve(),
    ]
    links = at_mentions.resource_links(dup_prompt, tmp_path, max_files=2)
    assert [link['name'] for link in links] == ['f0.py', 'f1.py']

    many_prompt = ' '.join(f'@f{i}.py' for i in range(25))
    assert len(at_mentions.resolve_at_mentions(many_prompt, tmp_path)) == at_mentions.AT_MENTION_MAX_FILES == 20
    assert len(at_mentions.resource_links(many_prompt, tmp_path)) == 20


def test_resource_links_uri_encoding_mime_types_and_size(tmp_path):
    a_py = tmp_path / 'a.py'
    a_py.write_bytes(b'print(1)\n')
    (tmp_path / 'My Docs').mkdir()
    doc_md = tmp_path / 'My Docs' / 'b c.md'
    doc_md.write_bytes(b'# Hi\n')
    empty = tmp_path / 'empty.txt'
    empty.write_bytes(b'')
    unknown = tmp_path / 'blob.zzboxfoxunknown'
    unknown.write_bytes(b'abc')

    links = at_mentions.resource_links(
        'see @a.py @"My Docs/b c.md" @empty.txt @blob.zzboxfoxunknown',
        tmp_path,
    )
    assert len(links) == 4

    assert links[0]['type'] == 'resource_link'
    assert links[0]['uri'] == a_py.resolve().as_uri()
    assert links[0]['name'] == 'a.py'
    assert links[0]['size'] == 9
    expected_py_mime = mimetypes.guess_type('a.py')[0]
    assert expected_py_mime is not None
    assert links[0]['mimeType'] == expected_py_mime

    assert links[1]['type'] == 'resource_link'
    assert links[1]['uri'] == doc_md.resolve().as_uri()
    assert 'My%20Docs/b%20c.md' in links[1]['uri']
    assert ' ' not in links[1]['uri']
    assert links[1]['name'] == 'b c.md'
    assert links[1]['size'] == 5
    assert links[1]['mimeType'] == (mimetypes.guess_type('b c.md')[0] or 'text/markdown')

    assert links[2]['name'] == 'empty.txt'
    assert links[2]['size'] == 0

    assert links[3]['name'] == 'blob.zzboxfoxunknown'
    assert links[3]['size'] == 3
    assert 'mimeType' not in links[3]


def test_resource_links_skips_slash_turns(tmp_path):
    a_py = tmp_path / 'a.py'
    a_py.write_bytes(b'x = 1\n')

    assert at_mentions.resource_links('/compact @a.py', tmp_path) == []
    assert at_mentions.resource_links('  /review @a.py', tmp_path) == []


def test_at_mentions_loads_standalone_without_package(tmp_path):
    a_py = tmp_path / 'a.py'
    a_py.write_bytes(b'x = 1\n')
    spec = importlib.util.spec_from_file_location('at_mentions_standalone', Path(at_mentions.__file__))
    assert spec is not None and spec.loader is not None
    standalone = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(standalone)

    links = standalone.resource_links('read @a.py', tmp_path)
    assert len(links) == 1
    assert links[0]['uri'] == a_py.resolve().as_uri()

    blocks = standalone.prompt_resource_blocks('read @a.py', tmp_path)
    assert len(blocks) == 1
    assert blocks[0]['type'] == 'resource'
    assert blocks[0]['resource']['uri'] == a_py.resolve().as_uri()
    assert blocks[0]['resource']['text'] == 'x = 1\n'


def test_prompt_resource_blocks_embeds_small_text_files(tmp_path):
    a_py = tmp_path / 'a.py'
    a_py.write_bytes('# đã\nx = 1\n'.encode('utf-8'))
    (tmp_path / 'My Docs').mkdir()
    doc_md = tmp_path / 'My Docs' / 'b c.md'
    doc_md.write_bytes(b'# Title\nBody\n')
    unknown = tmp_path / 'notes.zzboxfoxunknown'
    unknown.write_bytes(b'plain\n')
    empty = tmp_path / 'empty.txt'
    empty.write_bytes(b'')

    blocks = at_mentions.prompt_resource_blocks(
        'see @a.py @"My Docs/b c.md" @notes.zzboxfoxunknown @empty.txt',
        tmp_path,
    )
    assert len(blocks) == 4

    assert blocks[0] == {
        'type': 'resource',
        'resource': {
            'uri': a_py.resolve().as_uri(),
            'mimeType': mimetypes.guess_type('a.py')[0] or 'text/plain',
            'text': '# đã\nx = 1\n',
        },
    }
    assert blocks[1] == {
        'type': 'resource',
        'resource': {
            'uri': doc_md.resolve().as_uri(),
            'mimeType': mimetypes.guess_type('b c.md')[0] or 'text/markdown',
            'text': '# Title\nBody\n',
        },
    }
    assert 'My%20Docs/b%20c.md' in blocks[1]['resource']['uri']
    assert blocks[2] == {
        'type': 'resource',
        'resource': {
            'uri': unknown.resolve().as_uri(),
            'mimeType': 'text/plain',
            'text': 'plain\n',
        },
    }
    assert blocks[3] == {
        'type': 'resource',
        'resource': {
            'uri': empty.resolve().as_uri(),
            'mimeType': mimetypes.guess_type('empty.txt')[0] or 'text/plain',
            'text': '',
        },
    }

    assert at_mentions.prompt_resource_blocks('/compact @a.py', tmp_path) == []
    assert at_mentions.prompt_resource_blocks('  /review @a.py', tmp_path) == []


def test_prompt_resource_blocks_falls_back_for_over_limit_and_binary_files(tmp_path):
    exact = tmp_path / 'exact.txt'
    exact.write_bytes(b'a' * 10)
    big = tmp_path / 'big.txt'
    big.write_bytes(b'b' * 11)
    nul = tmp_path / 'nul.bin'
    nul.write_bytes(b'abc\x00def')
    bad_utf8 = tmp_path / 'bad.txt'
    bad_utf8.write_bytes(b'\xff\xfe\xfd')
    after = tmp_path / 'after.py'
    after.write_bytes(b'x = 123\n')

    blocks = at_mentions.prompt_resource_blocks(
        '@exact.txt @big.txt @nul.bin @bad.txt @after.py',
        tmp_path,
        max_embed_bytes=10,
        max_total_embed_bytes=20,
    )
    assert [b['type'] for b in blocks] == [
        'resource',
        'resource_link',
        'resource_link',
        'resource_link',
        'resource',
    ]
    assert blocks[0]['resource']['text'] == 'a' * 10
    assert blocks[1]['name'] == 'big.txt' and blocks[1]['size'] == 11
    assert blocks[2]['name'] == 'nul.bin' and blocks[2]['size'] == 7
    assert blocks[3]['name'] == 'bad.txt' and blocks[3]['size'] == 3
    assert blocks[4]['resource']['text'] == 'x = 123\n'


def test_prompt_resource_blocks_total_cap_switches_later_files_to_links(tmp_path):
    f1 = tmp_path / 'f1.txt'
    f1.write_bytes(b'1' * 60)
    f2 = tmp_path / 'f2.txt'
    f2.write_bytes(b'2' * 60)
    f3 = tmp_path / 'f3.txt'
    f3.write_bytes(b'3' * 60)

    blocks = at_mentions.prompt_resource_blocks(
        '@f1.txt @f2.txt @f3.txt',
        tmp_path,
        max_embed_bytes=100,
        max_total_embed_bytes=120,
    )
    assert [b['type'] for b in blocks] == ['resource', 'resource', 'resource_link']
    assert blocks[0]['resource']['text'] == '1' * 60
    assert blocks[1]['resource']['text'] == '2' * 60
    assert blocks[2]['uri'] == f3.resolve().as_uri()
    assert blocks[2]['name'] == 'f3.txt'
    assert blocks[2]['size'] == 60


def test_prompt_resource_blocks_embed_false_returns_links_only(tmp_path):
    a_py = tmp_path / 'a.py'
    a_py.write_bytes(b'x = 1\n')
    doc_md = tmp_path / 'doc.md'
    doc_md.write_bytes(b'# Hi\n')

    blocks = at_mentions.prompt_resource_blocks('@a.py @doc.md', tmp_path, embed=False)
    assert blocks == at_mentions.resource_links('@a.py @doc.md', tmp_path)
    assert [b['type'] for b in blocks] == ['resource_link', 'resource_link']


def test_runner_reexports_at_mention_helpers(tmp_path):
    a_py = tmp_path / 'a.py'
    a_py.write_bytes(b'x = 1\n')

    assert runner.AT_MENTION_MAX_FILES == at_mentions.AT_MENTION_MAX_FILES
    assert runner._AT_MENTION_RE is at_mentions._AT_MENTION_RE
    assert runner._resolve_project_file is at_mentions._resolve_project_file
    assert runner.resolve_at_mentions is at_mentions.resolve_at_mentions
    assert runner.format_codex_at_mentions('see @a.py', tmp_path) == f'\n\nReferenced files:\n- {a_py.resolve()}'
    assert runner.append_codex_at_mentions('see @a.py', tmp_path) == f'see @a.py\n\nReferenced files:\n- {a_py.resolve()}'
