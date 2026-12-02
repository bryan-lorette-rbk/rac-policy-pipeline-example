import logging

import pytest

from racpolicy.output import (
    announce_token,
    emit,
    neutralize,
    pin_loggers,
    register_secret,
    scrub,
)

SECRET = "s3cr3t-value-abcdef"
TOKEN = "tok.en-value_123456"


def test_scrub_replaces_registered_secrets():
    register_secret(SECRET)
    assert scrub(f"failed with {SECRET} in it") == "failed with *** in it"


def test_scrub_replaces_bearer_tokens_even_when_unregistered():
    assert scrub("Authorization: Bearer abcDEF123456.xyz") == "Authorization: Bearer ***"
    assert scrub("the bearer of bad news") == "the bearer of bad news"


def test_blank_secrets_are_ignored():
    register_secret("")
    register_secret("   ")
    register_secret(None)
    assert scrub("nothing to hide") == "nothing to hide"


def test_the_url_encoded_form_is_scrubbed_too():
    register_secret("a b/c|d")
    assert scrub("body: client_secret=a%20b%2Fc%7Cd") == "body: client_secret=***"


def test_the_longest_secret_is_replaced_first():
    register_secret("abcd1234")
    register_secret("abcd1234-extended")
    assert scrub("x abcd1234-extended y") == "x *** y"


def test_emit_scrubs_stdout_and_stderr(capsys):
    register_secret(SECRET)
    emit(f"out {SECRET}")
    emit(f"err {SECRET}", err=True)
    captured = capsys.readouterr()
    assert captured.out == "out ***\n"
    assert captured.err == "err ***\n"


def test_lines_that_look_like_workflow_commands_are_neutralized(capsys):
    emit("::error::injected\nfine\n  ::add-mask::hello\nmid ::stays")
    expected = ": :error::injected\nfine\n  : :add-mask::hello\nmid ::stays\n"
    assert capsys.readouterr().out == expected


def test_add_mask_is_printed_only_under_github_actions(monkeypatch, capsys):
    announce_token(TOKEN)
    assert capsys.readouterr().out == ""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    announce_token(TOKEN)
    assert capsys.readouterr().out == f"::add-mask::{TOKEN}\n"


def test_announce_token_registers_it_for_scrubbing():
    announce_token(TOKEN)
    assert scrub(f"token={TOKEN}") == "token=***"


def test_pin_loggers_sets_warning():
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.DEBUG)
    pin_loggers()
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING


@pytest.mark.parametrize("sep", ["\r", "\r\n", "\x0b", "\x0c", "\x85", "\u2028", "\u2029"])
def test_every_line_break_starts_a_new_line_for_neutralize(sep):
    assert neutralize("x" + sep + "::error::boom") == "x" + sep + ": :error::boom"


def test_neutralize_keeps_text_without_commands_unchanged():
    text = "plain line\nmid ::stays here\n  indented text\n"
    assert neutralize(text) == text


def test_a_padded_secret_is_scrubbed_in_its_stripped_form():
    register_secret("  s3cr3t-padded-value  \n")
    assert scrub("value s3cr3t-padded-value end") == "value *** end"
