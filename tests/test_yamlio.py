import pytest
import yaml

from racpolicy.errors import ConfigError
from racpolicy.yamlio import dump_yaml, read_mapping, write_yaml


def put(tmp_path, content, name="f.yaml"):
    path = tmp_path / name
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return path


def test_reads_a_mapping(tmp_path):
    path = put(tmp_path, "a: 1\nb:\n  - x\n  - y\n")
    assert read_mapping(path, 1000) == {"a": 1, "b": ["x", "y"]}


def test_utf8_bom_and_crlf_load_normally(tmp_path):
    path = put(tmp_path, b"\xef\xbb\xbfa: 1\r\nb: two\r\n")
    assert read_mapping(path, 1000) == {"a": 1, "b": "two"}


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("", "empty"),
        ("# only a comment\n", "empty"),
        ("- a\n- b\n", "mapping"),
        ("a: 1\na: 2\n", "duplicate key"),
        ("x:\n  k: 1\n  k: 2\n", "duplicate key"),
        ("a: &x [1]\nb: *x\n", "aliases"),
        ("a: !!python/object/apply:os.system ['echo hi']\n", "invalid YAML"),
        ("a: [1\n", "invalid YAML"),
        ("<<: {x: 1}\n", "merge keys"),
        ("a: 2001-13-45\n", "invalid YAML"),
        ("a: !!int abc\n", "invalid YAML"),
        ("a: !!float abc\n", "invalid YAML"),
        ("a: !!timestamp nope\n", "invalid YAML"),
    ],
)
def test_rejects_unsafe_or_unusable_files(tmp_path, text, fragment):
    path = put(tmp_path, text)
    with pytest.raises(ConfigError) as error:
        read_mapping(path, 1000)
    message = str(error.value)
    assert str(path) in message
    assert fragment in message


def test_rejects_an_integer_with_too_many_digits(tmp_path):
    path = put(tmp_path, "a: " + "1" * 5000 + "\n")
    with pytest.raises(ConfigError) as error:
        read_mapping(path, 10_000)
    assert str(path) in str(error.value)
    assert "invalid YAML" in str(error.value)


def test_rejects_deep_nesting(tmp_path):
    path = put(tmp_path, "[" * 5000 + "]" * 5000)
    with pytest.raises(ConfigError, match="nested too deeply"):
        read_mapping(path, 100_000)


def test_rejects_a_file_over_the_cap_before_parsing(tmp_path):
    path = put(tmp_path, "a: [" * 100)
    with pytest.raises(ConfigError, match="larger than the 50 byte cap"):
        read_mapping(path, 50)


def test_rejects_invalid_utf8(tmp_path):
    path = put(tmp_path, b"a: \xff\xfe\n")
    with pytest.raises(ConfigError, match="not valid UTF-8"):
        read_mapping(path, 1000)


def test_missing_file_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="cannot read"):
        read_mapping(tmp_path / "nope.yaml", 1000)


def test_write_is_deterministic_and_round_trips(tmp_path):
    data = {
        "z": "last",
        "a": "line one\nline two\n\n  indented",
        "u": "ünï",
        "n": None,
        "e": {},
        "l": ["x", "y"],
    }
    path = tmp_path / "out" / "f.yaml"
    write_yaml(path, data, header="# generated\n")
    first = path.read_bytes()
    write_yaml(path, data, header="# generated\n")
    assert path.read_bytes() == first
    assert first.startswith(b"# generated\n")
    assert list(yaml.safe_load(first)) == list(data)
    assert read_mapping(path, 10_000) == data
    assert list(path.parent.glob("*.tmp")) == []


def test_a_failed_dump_leaves_the_existing_file_alone(tmp_path):
    path = put(tmp_path, "keep: me\n")
    with pytest.raises(yaml.YAMLError):
        write_yaml(path, {"bad": object()})
    assert path.read_text() == "keep: me\n"
    assert list(tmp_path.glob("*.tmp")) == []


def test_dump_keeps_key_order():
    assert dump_yaml({"b": 1, "a": 2}) == "b: 1\na: 2\n"
