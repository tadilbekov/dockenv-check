from __future__ import annotations

from pathlib import Path

import pytest

from dockenv.envfile import Blank, Comment, EnvEntry, parse_env_text, read_env_file


def parse(text: str):
    return parse_env_text(text, ".env")


def single(text: str) -> EnvEntry:
    env = parse(text)
    assert env.errors == []
    (entry,) = env.entries
    return entry


@pytest.mark.parametrize(
    ("text", "key", "value"),
    [
        ("KEY=value", "KEY", "value"),
        ("KEY = value", "KEY", "value"),
        ("KEY=", "KEY", ""),
        ("KEY==value", "KEY", "=value"),
        ("KEY=value # comment", "KEY", "value"),
        ("KEY=value\t# comment", "KEY", "value"),
        ("URL=http://example.com/#anchor", "URL", "http://example.com/#anchor"),
        ("KEY=#not-a-comment", "KEY", "#not-a-comment"),
        ("KEY='single # quoted'", "KEY", "single # quoted"),
        ('KEY="double # quoted"', "KEY", "double # quoted"),
        ("KEY='no \\n escapes'", "KEY", "no \\n escapes"),
        ('KEY="line\\nbreak"', "KEY", "line\nbreak"),
        ('KEY="say \\"hi\\""', "KEY", 'say "hi"'),
        ('KEY="back\\\\slash"', "KEY", "back\\slash"),
        ("dotted.key-name=1", "dotted.key-name", "1"),
        ("  INDENTED=yes", "INDENTED", "yes"),
    ],
)
def test_parses_values(text: str, key: str, value: str) -> None:
    entry = single(text)
    assert (entry.key, entry.value) == (key, value)


def test_export_prefix() -> None:
    entry = single("export API_URL=https://api.local")
    assert entry.exported
    assert entry.key == "API_URL"


def test_inline_comment_is_kept() -> None:
    entry = single('KEY="value"   # explained here')
    assert entry.inline_comment == "# explained here"


@pytest.mark.parametrize(
    "text", ["KEY= # optional", "KEY=  # OPTIONAL", "KEY=x # Optional, used for tracing"]
)
def test_optional_marker_is_case_insensitive(text: str) -> None:
    assert single(text).optional


@pytest.mark.parametrize("text", ["KEY=x # not optional", "KEY=x", "KEY=x #optionally"])
def test_optional_marker_must_lead_the_comment(text: str) -> None:
    assert not single(text).optional


def test_comments_blank_lines_and_line_numbers() -> None:
    env = parse("# header\n\nA=1\n  # indented comment\nB=2\n")
    assert env.errors == []
    assert [type(node) for node in env.nodes] == [Comment, Blank, EnvEntry, Comment, EnvEntry]
    assert [entry.line for entry in env.entries] == [3, 5]


def test_crlf_and_bom() -> None:
    env = parse("\ufeffA=1\r\nB=2\r\n")
    assert env.errors == []
    assert {key: entry.value for key, entry in env.as_dict().items()} == {"A": "1", "B": "2"}


def test_empty_file() -> None:
    env = parse("")
    assert env.nodes == []
    assert env.errors == []


def test_multiline_double_quoted_value_keeps_start_line() -> None:
    env = parse('A=1\nKEY="-----BEGIN-----\nabc\n-----END-----"\nB=2\n')
    assert env.errors == []
    key = env.as_dict()["KEY"]
    assert key.value == "-----BEGIN-----\nabc\n-----END-----"
    assert (key.line, key.end_line) == (2, 4)
    assert env.as_dict()["B"].line == 5


@pytest.mark.parametrize(
    ("text", "line", "message"),
    [
        ("A=1\nJUST_A_KEY\n", 2, "Missing '=' after key 'JUST_A_KEY'"),
        ("this is not valid\n", 1, "Expected a 'KEY=VALUE' assignment"),
        ("=value\n", 1, "Missing key before '='"),
        ("1KEY=value\n", 1, "Invalid key '1KEY'"),
        ("MY KEY=value\n", 1, "Invalid key 'MY KEY'"),
        ('A=1\nKEY="unterminated\nB=2\n', 2, "Unterminated double-quoted value for 'KEY'"),
        ("KEY='unterminated\n", 1, "Unterminated single-quoted value for 'KEY'"),
        ('KEY="value" trailing\n', 1, "Unexpected characters after the closing quote of 'KEY'"),
    ],
)
def test_syntax_errors(text: str, line: int, message: str) -> None:
    env = parse(text)
    (error,) = env.errors
    assert error.rule == "syntax-error"
    assert error.line == line
    assert error.path == ".env"
    assert message in error.message


def test_parsing_continues_after_a_syntax_error() -> None:
    env = parse('KEY="oops\nNEXT=1\n')
    assert [error.line for error in env.errors] == [1]
    assert "NEXT" in env.as_dict()


def test_duplicate_keys_report_each_repeat_with_first_line() -> None:
    env = parse("A=1\nB=2\nA=3\nA=4\n")
    assert [(e.rule, e.line, e.key) for e in env.errors] == [
        ("duplicate-key", 3, "A"),
        ("duplicate-key", 4, "A"),
    ]
    assert "first defined on line 1" in env.errors[0].message
    assert env.as_dict()["A"].value == "4"


def test_non_utf8_file_is_reported(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_bytes(b"KEY=\xff\xfe\n")
    env = read_env_file(path, ".env")
    (error,) = env.errors
    assert error.rule == "syntax-error"
    assert "not valid UTF-8" in error.message


def test_trailing_whitespace_in_unquoted_value_warns() -> None:
    env = parse("API_HOST=localhost   \nPORT=8080\t\n")
    assert [(e.rule, e.line, e.key) for e in env.errors] == [
        ("trailing-whitespace", 1, "API_HOST"),
        ("trailing-whitespace", 2, "PORT"),
    ]
    assert all(e.severity.name == "WARNING" for e in env.errors)
    assert env.as_dict()["API_HOST"].value == "localhost"


def test_trailing_whitespace_not_warned_when_intentional_or_absent() -> None:
    env = parse("A=\"value \"\nB='value '\nC=value  # comment\nD=\nE=value\n")
    assert env.errors == []
