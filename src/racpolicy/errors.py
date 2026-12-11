"""Errors the CLI turns into exit code 2."""


class PipelineError(Exception):
    """A problem the operator can fix. Carries one message per problem."""

    def __init__(self, *problems: str) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)


class ConfigError(PipelineError):
    """Invalid files, a bad --env, a name that does not resolve, a snapshot mismatch."""


class ApiError(PipelineError):
    """The Graph API refused or failed a request, including authentication."""
