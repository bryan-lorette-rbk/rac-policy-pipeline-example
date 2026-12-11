from racpolicy.errors import ApiError, ConfigError, PipelineError


def test_pipeline_error_keeps_each_problem():
    error = ConfigError("a is bad", "b is bad")
    assert error.problems == ["a is bad", "b is bad"]
    assert str(error) == "a is bad; b is bad"


def test_subclasses_are_pipeline_errors():
    assert isinstance(ConfigError("x"), PipelineError)
    assert isinstance(ApiError("x"), PipelineError)
