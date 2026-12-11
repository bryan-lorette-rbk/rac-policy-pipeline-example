from collections import UserDict

import pytest

from tests.integration_gate import REQUIRED, enabled


def full_env(**overrides):
    env = {
        "RAC_INTEGRATION": "1",
        "RAC_DEV_TENANT": "dev.example.invalid",
        "RAC_DEV_CLIENT_ID": "client-id",
        "RAC_DEV_CLIENT_SECRET": "client-secret",
    }
    env.update(overrides)
    return {key: value for key, value in env.items() if value is not None}


def test_valid_env_is_enabled():
    assert enabled(full_env()) is True


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes", "01", " 1"])
def test_integration_flag_must_be_exactly_one(value):
    assert enabled(full_env(RAC_INTEGRATION=value)) is False


@pytest.mark.parametrize("name", REQUIRED)
@pytest.mark.parametrize("value", [None, "", "   "])
def test_each_required_variable_must_hold_a_value(name, value):
    assert enabled(full_env(**{name: value})) is False


def test_unrelated_variables_do_not_matter():
    assert enabled(full_env(PATH="/usr/bin", HOME="/home/x")) is True


def test_any_mapping_works():
    assert enabled(UserDict(full_env())) is True
    assert enabled({}) is False
